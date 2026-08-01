from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import sys
import uuid
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image as ExcelImage
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
QA_ROOT = ROOT / ".exe_qa" / "contractor-roundtrip-test"
if QA_ROOT.exists():
    shutil.rmtree(QA_ROOT)
QA_ROOT.mkdir(parents=True)
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(QA_ROOT / "data")
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
from missing_summary.contractor_roundtrip import rectification_completeness  # noqa: E402


HEADERS = [
    "序号", "日期", "巡检人", "栋号", "楼层", "轴位/位置描述", "系统", "问题描述",
    "缺失等级", "缺失照片", "整改照片", "改善措施", "整改完成时间", "完成状态",
]
BASE_ROWS = [
    [1, "2026-07-01", "Orion Jiang", "FAB1", "1F", "东侧走道", "消防报警", "手报安装高度不符合要求", "A", "", "", "", "", ""],
    [2, "2026-07-01", "Orion Jiang", "FAB1", "2F", "西侧机房", "消防水", "消火栓箱标识缺失", "B", "", "", "", "", ""],
]


def build_workbook(path: Path, rows: list[list[object]], image_anchor: str | None = None) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "缺失汇总"
    sheet.merge_cells("A1:N1")
    sheet["A1"] = "测试包商消防缺失汇总"
    for column, header in enumerate(HEADERS, start=1):
        sheet.cell(2, column, header)
    for row_index, values in enumerate(rows, start=3):
        for column, value in enumerate(values, start=1):
            sheet.cell(row_index, column, value)
    if image_anchor:
        image_path = path.with_suffix(".png")
        Image.new("RGB", (120, 90), "#6f42c1").save(image_path)
        sheet.add_image(ExcelImage(str(image_path)), image_anchor)
    workbook.save(path)


def make_stage(path: Path, mode: str, user_id: int, baseline_batch_id: int | None = None) -> tuple[str, list[dict]]:
    sheets, records, _ = app.parse_source_file(path)
    preview_images = []
    preview_id = 0
    for record in records:
        record["record_key"] = app.import_record_key(record["sheet"], record["row"])
        for image_ref in record.get("images", []):
            preview_id += 1
            preview_images.append({
                "id": preview_id,
                "identity": app.import_image_identity(record["sheet"], record["row"], image_ref["image_index"]),
                "sheet": record["sheet"],
                "row": record["row"],
                "image_index": image_ref["image_index"],
                "photo_type": image_ref.get("photo_type"),
                "source_ref": image_ref.get("source_ref"),
                "ambiguous": bool(image_ref.get("ambiguous")),
                "record_key": record["record_key"],
                "invalid_record": False,
                "valid": True,
            })
    token = uuid.uuid4().hex
    app.write_staged(token, {
        "path": str(path),
        "file_name": path.name,
        "file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "import_mode": mode,
        "contractor_name": "测试包商",
        "baseline_batch_id": baseline_batch_id,
        "previewed_by_user_id": user_id,
        "preview_revision": 1,
        "preview_images": preview_images,
        "invalid_records": [],
        "ambiguous_image_ids": [],
        "photo_assignments": {},
        "correction_included_sheets": [sheet["sheet"] for sheet in sheets],
        "effective_mapping": {sheet["sheet"]: sheet.get("mapping") or {} for sheet in sheets},
        "mapping_override_applied": False,
    })
    return token, records


def commit_file(path: Path, mode: str, user: dict, baseline_batch_id: int | None = None, decisions: dict | None = None) -> dict:
    token, records = make_stage(path, mode, user["id"], baseline_batch_id)
    payload = {
        "preview_token": token,
        "preview_revision": 1,
        "import_mode": mode,
        "included_sheets": ["缺失汇总"],
        "roundtrip_decisions": decisions or {},
    }
    return app.commit_import(payload, user)


def main() -> None:
    app.init_db()
    with app.db() as conn:
        conn.execute(
            "INSERT INTO users(username,display_name,password_hash,role,active,created_at,updated_at) VALUES (?,?,?,?,1,?,?)",
            ("engineer", "测试工程师", "test", "engineer", app.now_iso(), app.now_iso()),
        )
        user_id = int(conn.execute("SELECT id FROM users WHERE username='engineer'").fetchone()[0])
    user = {"id": user_id, "role": "engineer", "username": "engineer", "display_name": "测试工程师"}

    text_only = rectification_completeness({
        "rectification_photo": "已完成，见照片",
        "measure": "已调整",
        "completion_time": "2026-07-10",
        "raw_status": "已完成",
    }, 0)
    assert text_only["completeness"] == "ready_review"
    assert text_only["evidence_type"] == "text"
    assert text_only["can_submit_review"] is True
    assert text_only["photo_text_only"] is True
    assert text_only["exception_closure_candidate"] is False
    negative_text = rectification_completeness({"measure": "整改中，等待材料", "raw_status": "未完成"}, 0)
    assert negative_text["completeness"] == "incomplete"
    assert negative_text["can_submit_review"] is False
    exception_text = rectification_completeness({
        "rectification_photo": "无需整改，原记录属于资料错误",
        "measure": "",
        "completion_time": "",
        "raw_status": "",
    }, 0)
    assert exception_text["exception_closure_candidate"] is True
    assert exception_text["suggested_reason_category"] == "资料错误"
    assert exception_text["completeness"] == "incomplete"

    baseline_path = QA_ROOT / "测试包商-下发基线.xlsx"
    build_workbook(baseline_path, BASE_ROWS)
    baseline_result = commit_file(baseline_path, "baseline", user)
    assert baseline_result["inserted"] == 2
    baseline_id = baseline_result["batch_id"]

    returned_rows = [list(row) for row in BASE_ROWS]
    returned_rows[0][10:] = ["现场整改图", "调整手报安装高度并固定", "2026-07-10", "已完成"]
    returned_rows[1][10:] = ["无需整改，资料错误", "补充标识", "2026-07-11", "已完成"]
    returned_rows.append([3, "2026-07-02", "其他部门", "FAB2", "1F", "施工区", "土建", "墙面破损", "C", "", "", "已修补", "2026-07-12", "已完成"])
    return_path = QA_ROOT / "测试包商-整改回传.xlsx"
    build_workbook(return_path, returned_rows, "K3")
    _, parsed_return = make_stage(return_path, "return", user_id, baseline_id)
    baseline_candidates, global_candidates = app.load_roundtrip_candidates(baseline_id)
    matches = [app.match_return_record(record, baseline_candidates, global_candidates) for record in parsed_return]
    decisions = {}
    for record, match in zip(parsed_return, matches):
        key = app.import_record_key(record["sheet"], record["row"])
        decisions[key] = {"action": "update", "defect_id": match["matched_defect_id"]} if match["matched_defect_id"] else {"action": "ignore"}
    result = commit_file(return_path, "return", user, baseline_id, decisions)
    assert result["applied"] == 2 and result["ignored"] == 1
    assert result["ready_review"] == 2 and result["incomplete"] == 1

    with app.db() as conn:
        rows = conn.execute("SELECT * FROM defects WHERE batch_id=? ORDER BY source_row", (baseline_id,)).fetchall()
        assert len(rows) == 2
        first, second = rows
        assert first["normalized_status"] == "待复查"
        assert first["submitted_by_user_id"] is None
        assert first["measure"] == "调整手报安装高度并固定"
        assert conn.execute("SELECT COUNT(*) FROM attachments WHERE defect_id=? AND photo_type='整改照片'", (first["id"],)).fetchone()[0] == 1
        assert second["normalized_status"] == "整改中"
        assert second["rectification_photo"] == "无需整改，资料错误"
        assert conn.execute("SELECT COUNT(*) FROM attachments WHERE defect_id=?", (second["id"],)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM defects").fetchone()[0] == 2
        return_items = conn.execute("SELECT completeness,decision FROM contractor_return_items WHERE return_batch_id=? ORDER BY source_row", (result["batch_id"],)).fetchall()
        assert [row["completeness"] for row in return_items] == ["ready_review", "incomplete", "ready_review"]
        event = conn.execute("SELECT event_type,metadata_json FROM defect_events WHERE defect_id=? ORDER BY id DESC LIMIT 1", (first["id"],)).fetchone()
        assert event["event_type"] == "包商回传提交复查" and 'contractor_return' in event["metadata_json"]

    blank_return = QA_ROOT / "测试包商-空白再次回传.xlsx"
    build_workbook(blank_return, BASE_ROWS)
    from openpyxl import load_workbook
    blank_book = load_workbook(blank_return)
    blank_book.active["A1"] = "测试包商空白再次回传"
    blank_book.save(blank_return)
    blank_result = commit_file(blank_return, "return", user, baseline_id)
    assert blank_result["unrectified"] == 2
    with app.db() as conn:
        first = conn.execute("SELECT * FROM defects WHERE batch_id=? ORDER BY source_row LIMIT 1", (baseline_id,)).fetchone()
        assert first["normalized_status"] == "待复查"
        assert first["measure"] == "调整手报安装高度并固定"
        assert conn.execute("SELECT COUNT(*) FROM attachments WHERE defect_id=? AND photo_type='整改照片'", (first["id"],)).fetchone()[0] == 1

    failure_rows = [list(BASE_ROWS[0])]
    failure_rows[0][10:] = ["整改图", "失败事务不得写入", "2026-07-13", "已完成"]
    failure_return = QA_ROOT / "测试包商-失败回滚.xlsx"
    build_workbook(failure_return, failure_rows, "K3")
    with app.db() as conn:
        counts_before = (
            conn.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM defect_events").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0],
        )
    original_save_image = app.save_image_bytes
    app.save_image_bytes = lambda image, output: False
    try:
        try:
            commit_file(failure_return, "return", user, baseline_id)
            raise AssertionError("图片保存失败时回传未回滚")
        except ValueError as exc:
            assert "整批回传已回滚" in str(exc)
    finally:
        app.save_image_bytes = original_save_image
    with app.db() as conn:
        counts_after = (
            conn.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM defect_events").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0],
        )
        assert counts_after == counts_before
        assert conn.execute("SELECT COUNT(*) FROM defects WHERE measure='失败事务不得写入'").fetchone()[0] == 0
    # 相同文件可以登记既有批次为下发基线，但不得制造第二份缺失。
    app.DB_PATH.unlink(missing_ok=True)
    app.init_db()
    with app.db() as conn:
        conn.execute(
            "INSERT INTO users(username,display_name,password_hash,role,active,created_at,updated_at) VALUES (?,?,?,?,1,?,?)",
            ("engineer", "测试工程师", "test", "engineer", app.now_iso(), app.now_iso()),
        )
        user["id"] = int(conn.execute("SELECT id FROM users WHERE username='engineer'").fetchone()[0])
    initial = commit_file(baseline_path, "initial", user)
    promoted = commit_file(baseline_path, "baseline", user)
    assert promoted["batch_id"] == initial["batch_id"] and promoted["baseline_linked"] == 2
    with app.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM defects").fetchone()[0] == 2
        assert conn.execute("SELECT import_mode FROM import_batches WHERE id=?", (initial["batch_id"],)).fetchone()[0] == "baseline"

    print("CONTRACTOR_ROUNDTRIP_0_5_15_OK")


if __name__ == "__main__":
    main()