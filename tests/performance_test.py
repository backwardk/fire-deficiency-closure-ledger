from __future__ import annotations

import os
import statistics
import sys
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    with tempfile.TemporaryDirectory(prefix=".perf-", dir=ROOT) as temp_dir:
        os.environ["MISSING_SUMMARY_DATA_DIR"] = temp_dir
        import app

        app.init_db()
        now = app.now_iso()
        with app.db() as conn:
            package_id = conn.execute("SELECT id FROM package_types ORDER BY id LIMIT 1").fetchone()[0]
            batch_id = conn.execute(
                """
                INSERT INTO import_batches(file_name, stored_file_path, package_type_id, total_rows, success_rows, issue_rows)
                VALUES ('性能测试', '', ?, 10000, 10000, 0)
                """,
                (package_id,),
            ).lastrowid
            rows = []
            for index in range(10_000):
                rows.append(
                    (
                        batch_id,
                        package_id,
                        "性能测试",
                        "Sheet1",
                        index + 2,
                        str(index + 1),
                        "2026-06-29",
                        "测试员",
                        f"FAB{index % 6 + 1}",
                        f"{index % 5 + 1}F",
                        f"{index % 100}轴",
                        ["消防水", "消防电", "气灭", "防排烟"][index % 4],
                        f"性能测试缺失 {index}",
                        ["A", "B", "C"][index % 3],
                        "新增" if index % 4 else "已关闭",
                        f"fp-{index}",
                        now,
                    )
                )
            conn.executemany(
                """
                INSERT INTO defects(
                    batch_id, package_type_id, source_file, source_sheet, source_row,
                    serial_no, inspection_date, inspector, building, floor, position,
                    system_name, description, defect_level, normalized_status,
                    record_fingerprint, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

        duplicate_clean = {
            "inspection_date": "2026-06-29",
            "building": "FAB1",
            "floor": "1F",
            "position": "10轴",
            "system_name": "消防水",
            "description": "性能测试缺失 10",
        }
        timings = []
        for _ in range(12):
            started = time.perf_counter()
            with app.db() as conn:
                conn.execute(
                    """
                    SELECT d.*, p.name AS package_type_name
                    FROM defects d LEFT JOIN package_types p ON p.id = d.package_type_id
                    WHERE d.normalized_status = ? AND d.building LIKE ?
                    ORDER BY d.id DESC LIMIT 50
                    """,
                    ("新增", "%FAB1%"),
                ).fetchall()
                conn.execute(
                    """
                    SELECT d.system_name, COUNT(*) AS count
                    FROM defects d
                    GROUP BY d.system_name
                    ORDER BY count DESC
                    """
                ).fetchall()
                conn.execute(
                    "SELECT normalized_status, COUNT(*) FROM defects GROUP BY normalized_status"
                ).fetchall()
                app.find_quick_duplicate_candidates(conn, duplicate_clean)
            timings.append(time.perf_counter() - started)

        p95 = sorted(timings)[int(len(timings) * 0.95) - 1]
        mean = statistics.mean(timings)
        assert p95 < 2.0, f"10k data query p95 too slow: {p95:.3f}s"
        print(f"10,000 条：平均 {mean:.3f}s，P95 {p95:.3f}s")


if __name__ == "__main__":
    main()
