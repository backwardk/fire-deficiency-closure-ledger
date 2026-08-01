"""总览组合筛选专项回归。"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
RUN_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-filter-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(RUN_ROOT / "data")
os.environ["MISSING_SUMMARY_APP_DIR"] = str(RUN_ROOT / "app")
os.environ["NO_BROWSER"] = "1"

import app  # noqa: E402


conn = sqlite3.connect(":memory:")
conn.row_factory = sqlite3.Row
conn.executescript(
    """
    CREATE TABLE package_types(id INTEGER PRIMARY KEY, name TEXT);
    CREATE TABLE defects(
      id INTEGER PRIMARY KEY, record_state TEXT, package_type_id INTEGER,
      normalized_status TEXT, defect_level TEXT, responsible_user_id INTEGER,
      serial_no TEXT, inspection_date TEXT, inspector TEXT, building TEXT, floor TEXT,
      position TEXT, system_name TEXT, description TEXT, responsible_unit TEXT,
      contractor_name TEXT, liaison_name TEXT, rectifier_name TEXT, suggestion TEXT,
      measure TEXT, due_date TEXT, completion_time TEXT, raw_status TEXT, source_file TEXT
    );
    CREATE TABLE attachments(id INTEGER PRIMARY KEY, defect_id INTEGER, photo_type TEXT);
    INSERT INTO package_types VALUES(1, '消防'), (2, '气体灭火');
    """
)
rows = [
    (1, "active", 1, "新增", "A", 1, "01", "2026-07-01", "张三", "FAB1", "1F", "A区", "火灾报警", "探测器缺失", "运营", "甲包商", "甲对接", "甲整改", "整改建议", "已整改", "2026-07-10", "", "未整改", "甲.xlsx"),
    (2, "active", 2, "整改中", "B", 2, "02", "2026-07-02", "李四", "FAB2", "2F", "B区", "消防水", "喷淋头缺失", "基建", "乙包商", "乙对接", "乙整改", "补装", "", "2026-07-11", "", "整改中", "乙.xlsx"),
    (3, "active", 1, "待复查", "C", 1, "03", "2026-07-03", "王五", "FAB3", "3F", "C区", "电气", "桥架问题", "运营", "甲包商", "甲对接", "甲整改", "复查", "已整改", "2026-07-12", "2026-07-09", "待复查", "甲.xlsx"),
]
conn.executemany("INSERT INTO defects VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
conn.execute("INSERT INTO attachments(defect_id, photo_type) VALUES(1, 'rectification')")

query = {
    "package_type_id": ["1", "2"],
    "status": ["新增", "整改中"],
    "level": ["A", "B"],
    "building": ["FAB1,FAB2"],
    "system_name": ["火灾报警", "消防水"],
    "contractor_name": ["甲包商,乙包商"],
}
filters = app.parse_filters(query)
assert filters["package_type_id"] == [1, 2]
assert filters["status"] == ["新增", "整改中"]
assert filters["building"] == ["FAB1", "FAB2"]
sql, params = app.build_query(filters, include_order=False)
matched = conn.execute("SELECT d.id" + sql + " ORDER BY d.id", params).fetchall()
assert [row["id"] for row in matched] == [1, 2], matched

complete_sql, complete_params = app.build_query({"record_state": "active", "rectification_state": "complete"}, include_order=False)
complete = conn.execute("SELECT d.id" + complete_sql, complete_params).fetchall()
assert [row["id"] for row in complete] == [1], complete

print("DASHBOARD_MULTI_FILTER_OK")