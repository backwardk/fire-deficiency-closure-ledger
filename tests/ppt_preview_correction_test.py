from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-ppt-correction-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["NO_BROWSER"] = "1"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from pptx import Presentation  # noqa: E402
from pptx.util import Inches  # noqa: E402

import app  # noqa: E402
import integration_test as api_test  # noqa: E402


def build_ppt(path: Path) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "消防缺失汇总"
    headers = ["时间", "位置", "责任", "包商", "对接人", "问题描述", "建议", "状态"]
    values = ["2026/07/20", "FAB3 1F", "基建消防", "安泰消防", "周工", "原问题描述", "原建议", "整改中"]
    table = slide.shapes.add_table(2, len(headers), Inches(0.2), Inches(1.3), Inches(9.6), Inches(1.3)).table
    for column, value in enumerate(headers):
        table.cell(0, column).text = value
    for column, value in enumerate(values):
        table.cell(1, column).text = value
    prs.save(path)


def main() -> None:
    app.init_db()
    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.AppHandler)
    api_test.BASE = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api_test.request(
            "/api/setup", method="POST",
            payload={"username": "admin", "display_name": "测试管理员", "password": "Admin123456"},
            expected=201,
        )
        cookie, csrf = api_test.session_login("admin", "Admin123456")
        path = TEST_ROOT / "PPT逐条修改测试.pptx"
        build_ppt(path)
        preview, _ = api_test.request(
            "/api/imports/preview", method="POST",
            multipart=(path.name, path.read_bytes(), "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
            cookie=cookie, csrf=csrf,
        )
        assert preview["total_rows"] == 1, preview
        assert preview["preview_rows"][0]["recognition"]["fields"]["description"]["value"] == "原问题描述", preview
        row = preview["preview_rows"][0]
        key = row["record_key"]
        corrected_values = dict(row["values"])
        corrected_values.update({
            "serial_no": "PPT-001",
            "inspection_date": "2026-07-21",
            "inspector": "蒋工",
            "building": "FAB5",
            "floor": "3F",
            "position": "消防泵房",
            "system_name": "消防水",
            "description": "人工修正后的PPT问题",
            "defect_level": "A",
            "responsible_unit": "运营消防",
            "contractor_name": "修正包商",
            "liaison_name": "修正对接人",
            "rectifier_name": "修正整改人",
            "responsible_user_name": "",
            "suggestion": "人工修正建议",
            "due_date": "2026-07-30",
            "measure": "人工补充措施",
            "completion_time": "2026-07-25",
            "raw_status": "整改完成",
        })
        saved, _ = api_test.request(
            f"/api/imports/{preview['preview_token']}/corrections",
            method="PUT",
            payload={
                "preview_revision": preview["preview_revision"],
                "included_sheets": preview["included_sheets"],
                "decisions": {},
                "corrections": {key: corrected_values},
                "photo_assignments": {},
                "save_ppt_layout_profile": True,
            },
            cookie=cookie, csrf=csrf,
        )
        assert saved["unresolved_count"] == 0, saved
        assert saved["saved_ppt_layout_profiles"] == 1, saved
        assert saved["corrected_rows"][0]["values"]["description"] == "人工修正后的PPT问题"
        second_preview, _ = api_test.request(
            "/api/imports/preview", method="POST",
            multipart=(path.name, path.read_bytes(), "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
            cookie=cookie, csrf=csrf,
        )
        assert second_preview["ppt_profile_match_count"] == 1, second_preview
        assert second_preview["preview_rows"][0]["recognition"]["profile_matched"] is True, second_preview
        packages, _ = api_test.request("/api/package-types", cookie=cookie)
        committed, _ = api_test.request(
            "/api/imports/commit", method="POST",
            payload={
                "preview_token": preview["preview_token"],
                "preview_revision": saved["preview_revision"],
                "included_sheets": preview["included_sheets"],
                "package_type_id": packages["items"][0]["id"],
                "duplicate_decisions": {},
            },
            cookie=cookie, csrf=csrf,
        )
        assert committed["inserted"] == 1, committed
        items, _ = api_test.request("/api/defects?page=1&page_size=20", cookie=cookie)
        item = next(entry for entry in items["items"] if entry["description"] == "人工修正后的PPT问题")
        for field in ("serial_no", "inspection_date", "inspector", "building", "floor", "position", "system_name", "defect_level", "responsible_unit", "contractor_name", "liaison_name", "rectifier_name", "suggestion", "due_date", "measure", "completion_time", "raw_status"):
            assert str(item[field] or "") == str(corrected_values[field] or ""), (field, item[field], corrected_values[field])
        print("PPT_PREVIEW_CORRECTION_OK")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        shutil.rmtree(TEST_ROOT, ignore_errors=True)


if __name__ == "__main__":
    main()