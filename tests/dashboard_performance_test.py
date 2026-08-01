from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-dashboard-perf-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["NO_BROWSER"] = "1"
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import integration_test as api_test  # noqa: E402


def main() -> None:
    app.init_db()
    now = app.now_iso()
    with app.db() as conn:
        package_id = conn.execute("SELECT id FROM package_types ORDER BY id LIMIT 1").fetchone()[0]
        batch_id = conn.execute(
            """
            INSERT INTO import_batches(file_name, stored_file_path, package_type_id, total_rows, success_rows, issue_rows)
            VALUES ('总览性能测试', '', ?, 10000, 10000, 0)
            """,
            (package_id,),
        ).lastrowid
        rows = [
            (
                batch_id, package_id, "总览性能测试", "Sheet1", index + 2,
                str(index + 1), f"2026-{(index % 6) + 1:02d}-{(index % 27) + 1:02d}",
                "性能测试", f"FAB{index % 8 + 1}", f"{index % 5 + 1}F",
                f"{index % 100}轴", ["火灾报警", "消火栓", "气体灭火", "防排烟"][index % 4],
                f"厂建阶段性能测试缺失 {index}", ["A", "B", "C"][index % 3],
                "待复查" if index % 7 == 0 else "新增",
                f"dashboard-fp-{index}", f"2026-07-{(index % 15) + 1:02d}",
                now,
            )
            for index in range(10_000)
        ]
        conn.executemany(
            """
            INSERT INTO defects(
                batch_id, package_type_id, source_file, source_sheet, source_row,
                serial_no, inspection_date, inspector, building, floor, position,
                system_name, description, defect_level, normalized_status,
                record_fingerprint, due_date, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.AppHandler)
    api_test.BASE = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api_test.request(
            "/api/setup",
            method="POST",
            payload={"username": "admin", "display_name": "性能测试", "password": "Admin123456"},
            expected=201,
        )
        cookie, _ = api_test.session_login("admin", "Admin123456")
        timings: list[float] = []
        for window in ("auto", "8w", "3m", "6m", "auto"):
            started = time.perf_counter()
            stats, _ = api_test.request(f"/api/stats?trend_window={window}", cookie=cookie)
            timings.append(time.perf_counter() - started)
            assert stats["total"] == 10_000
            assert len(stats["priority_items"]) <= 10
        p95 = sorted(timings)[-1]
        assert p95 < 2.0, f"厂建阶段总览10k数据响应超时：{p95:.3f}s"
        print(f"DASHBOARD_10K_OK max={p95:.3f}s")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        shutil.rmtree(TEST_ROOT, ignore_errors=True)


if __name__ == "__main__":
    main()