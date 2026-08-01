"""0.6.10 缺失主题词库、规则建议、筛选和导出回归。"""
from __future__ import annotations

import os
import shutil
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

root = Path(tempfile.mkdtemp(prefix="missing-summary-theme-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(root / "data")
os.environ["MISSING_SUMMARY_AUTO_ADMIN"] = "0"

import app  # noqa: E402


def main() -> None:
    app.init_db()
    themes = app.get_defect_themes()
    assert len(themes) >= 10
    suggestion = app.suggest_defect_theme({"description": "消防泵房内稳压泵未设置明显标识"}, themes)
    assert suggestion["name"] == "消防给水与泵房"
    assert suggestion["confidence"] == "high"
    assert app.suggest_defect_theme({"description": "现场存在问题"}, themes)["source"] == "unclassified"

    with app.db() as conn:
        batch_id = conn.execute(
            "INSERT INTO import_batches(file_name, stored_file_path, total_rows, success_rows, issue_rows) VALUES ('主题样本','',2,2,0)"
        ).lastrowid
        first_id = conn.execute(
            "INSERT INTO defects(batch_id,source_file,source_sheet,source_row,description,normalized_status,record_state,created_at,updated_at) VALUES (?,?,?,?,?,'新增','active',?,?)",
            (batch_id, "主题样本", "Sheet1", 2, "消防泵房内稳压泵未设置明显标识", app.now_iso(), app.now_iso()),
        ).lastrowid
        second_id = conn.execute(
            "INSERT INTO defects(batch_id,source_file,source_sheet,source_row,description,normalized_status,record_state,created_at,updated_at) VALUES (?,?,?,?,?,'新增','active',?,?)",
            (batch_id, "主题样本", "Sheet1", 3, "喷淋末端试水装置未安装", app.now_iso(), app.now_iso()),
        ).lastrowid
        sql, params = app.build_query({"theme_id": str(suggestion["id"])}, include_order=False)
        ids = {row[0] for row in conn.execute("SELECT d.id " + sql, params).fetchall()}
        assert first_id in ids and second_id not in ids
        # 历史记录不因规则建议被写入主题；只有人工确认才会写字段。
        before = conn.execute("SELECT defect_theme_id FROM defects WHERE id=?", (first_id,)).fetchone()[0]
        assert before is None
        conn.execute(
            "UPDATE defects SET defect_theme_id=?, theme_source='manual', theme_confirmed_at=?, theme_rule_version=? WHERE id=?",
            (suggestion["id"], app.now_iso(), app.THEME_RULE_VERSION, first_id),
        )
        after = conn.execute("SELECT defect_theme_id, theme_source FROM defects WHERE id=?", (first_id,)).fetchone()
        assert after[0] == suggestion["id"] and after[1] == "manual"

    export = app.make_export({}, ["theme", "package", "status"])
    assert export.is_file() and export.stat().st_size > 0
    print("theme_analysis_0_6_10_test: PASS")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(root, ignore_errors=True)
