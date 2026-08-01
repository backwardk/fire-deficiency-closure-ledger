"""0.6.14 管理员样表、规范缺失词与旧数据兼容回归。"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
root = Path(tempfile.mkdtemp(prefix="missing-summary-0614-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(root / "data")
os.environ["MISSING_SUMMARY_AUTO_ADMIN"] = "0"

import app  # noqa: E402


def main() -> None:
    app.init_db()
    with app.db() as conn:
        theme_id = conn.execute(
            "INSERT INTO defect_themes(name,keywords_json,active,sort_order,created_at,updated_at) VALUES (?,?,?,?,?,?)",
            ("固定与支吊架", "[\"支吊架\"]", 1, 0, app.now_iso(), app.now_iso()),
        ).lastrowid
        term_id = conn.execute(
            "INSERT INTO defect_terms(theme_id,name,aliases_json,active,sort_order,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
            (theme_id, "U型卡", "[\"U形卡\"]", 1, 0, app.now_iso(), app.now_iso()),
        ).lastrowid
        batch_id = conn.execute("INSERT INTO import_batches(file_name,stored_file_path,total_rows,success_rows,issue_rows) VALUES ('样本','',1,1,0)").lastrowid
        defect_id = conn.execute(
            "INSERT INTO defects(batch_id,source_file,source_sheet,source_row,description,building,system_name,normalized_status,record_state,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (batch_id, "样本.xlsx", "Sheet1", 2, "喷淋支管U型卡缺失", "FAB2", "喷淋系统", "新增", "active", app.now_iso(), app.now_iso()),
        ).lastrowid
    terms = app.get_defect_terms()
    suggestion = app.suggest_defect_term({"description": "喷淋支管U型卡缺失", "building": "FAB2", "system_name": "喷淋系统"}, terms)
    assert suggestion["id"] == term_id and suggestion["source"] == "rule_suggestion"
    assert app.suggest_defect_term({"description": "喷淋系统异常", "system_name": "喷淋系统"}, terms)["id"] is None
    with app.db() as conn:
        conn.execute("UPDATE defects SET defect_term_id=?,term_source='manual',term_confirmed_at=? WHERE id=?", (term_id, app.now_iso(), defect_id))
        sql, params = app.build_query({"term_id": str(term_id)}, include_order=False)
        ids = {row[0] for row in conn.execute("SELECT d.id " + sql, params).fetchall()}
        assert defect_id in ids
    sheets = [{"sheet": "Sheet1", "headers": ["序号", "问题描述"], "mapping": {"serial_no": 1, "description": 2}}]
    template = {"name": "消防标准表", "version": 1, "definition": {"sheets": [{"sheet": "Sheet1", "header_signature": app.sheet_header_signature(sheets[0]["headers"]), "mapping": sheets[0]["mapping"]}]}}
    mapping, message = app.template_mapping_for_sheets(template, sheets)
    assert mapping["Sheet1"]["description"] == 2 and not message
    mismatch, message = app.template_mapping_for_sheets(template, [{"sheet": "Sheet1", "headers": ["问题描述", "序号"]}])
    assert not mismatch and "不一致" in message
    export = app.make_export({}, ["theme", "package", "status"])
    assert export.is_file() and export.stat().st_size > 0
    print("import_template_terms_0_6_14_test: PASS")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(root, ignore_errors=True)
