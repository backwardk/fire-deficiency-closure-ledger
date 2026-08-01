from __future__ import annotations

"""0.6.16：台账便利性与安全删除回归。"""

import os
import shutil
import sys
import tempfile
import threading
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-usability-0616-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["NO_BROWSER"] = "1"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import app  # noqa: E402
import integration_test as api  # noqa: E402


def create_defect(cookie: str, csrf: str, *, inspection_date: str, description: str, building: str = "FAB1", floor: str = "1F", position: str = "走道A", system_name: str = "消防水", inspector: str = "测试巡检人") -> dict:
    result, _ = api.request(
        "/api/defects",
        method="POST",
        payload={
            "inspection_date": inspection_date,
            "inspector": inspector,
            "building": building,
            "floor": floor,
            "position": position,
            "system_name": system_name,
            "defect_level": "B",
            "description": description,
        },
        cookie=cookie,
        csrf=csrf,
        expected=201,
    )
    return result


def main() -> None:
    app.init_db()
    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.AppHandler)
    api.BASE = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api.request("/api/setup", method="POST", payload={"username": "admin", "display_name": "管理员", "password": "Admin123456"}, expected=201)
        cookie, csrf = api.session_login("admin", "Admin123456")

        first = create_defect(cookie, csrf, inspection_date="2026-07-21", description="消火栓箱门未关闭", building="fab1", inspector="巡检甲")
        duplicate = create_defect(cookie, csrf, inspection_date="2026-07-21", description="消火栓箱门未关闭", inspector="巡检甲")
        other = create_defect(cookie, csrf, inspection_date="2026-07-21", description="消火栓箱门未关闭", building="FAB2", position="走道B")
        reinspection = create_defect(cookie, csrf, inspection_date="2026-07-28", description="消火栓箱门未关闭", inspector="巡检乙")
        with app.db() as conn:
            stored_building = conn.execute("SELECT building FROM defects WHERE id=?", (first["id"],)).fetchone()[0]
        assert stored_building == "FAB1", stored_building

        check, _ = api.request(
            "/api/defects/duplicate-check",
            method="POST",
            payload={"ids": [first["id"], duplicate["id"], reinspection["id"]]},
            cookie=cookie,
            csrf=csrf,
        )
        pair_ids = {frozenset((int(item["left"]["id"]), int(item["right"]["id"]))) for item in check["pairs"]}
        assert frozenset((int(first["id"]), int(duplicate["id"]))) in pair_ids, check
        assert all(int(reinspection["id"]) not in pair for pair in pair_ids), check
        exact = next(item for item in check["pairs"] if {int(item["left"]["id"]), int(item["right"]["id"])} == {int(first["id"]), int(duplicate["id"])})
        assert exact["score"] >= 85 and "巡检时间一致" in exact["factors"] and "问题描述一致" in exact["factors"], exact
        assert int(other["id"]) != int(first["id"])

        preview, _ = api.request(
            "/api/defects/bulk-void-preview",
            method="POST",
            payload={"ids": [duplicate["id"]]},
            cookie=cookie,
            csrf=csrf,
        )
        assert preview["eligible"] == 1 and str(duplicate["id"]) in preview["expected_versions"], preview
        result, _ = api.request(
            "/api/defects/bulk-void",
            method="POST",
            payload={"ids": [duplicate["id"]], "expected_versions": preview["expected_versions"], "confirmation": "作废"},
            cookie=cookie,
            csrf=csrf,
        )
        assert result["voided"] == 1, result
        with app.db() as conn:
            record_state = conn.execute("SELECT record_state FROM defects WHERE id=?", (duplicate["id"],)).fetchone()[0]
            event = conn.execute("SELECT event_type FROM defect_events WHERE defect_id=? ORDER BY id DESC LIMIT 1", (duplicate["id"],)).fetchone()[0]
            audit_action = conn.execute("SELECT action FROM audit_logs WHERE entity_id=? ORDER BY id DESC LIMIT 1", (str(duplicate["id"]),)).fetchone()[0]
        assert record_state == "void" and event == "批量作废" and audit_action == "bulk_void"

        for week, description in [("2026-05-11", "报警阀标识缺失"), ("2026-06-08", "报警阀标识缺失"), ("2026-06-29", "报警阀标识缺失"), ("2026-07-20", "报警阀标识缺失")]:
            create_defect(cookie, csrf, inspection_date=week, description=description, position=f"位置{week}")
        for window, expected in [("2w", 2), ("4w", 4), ("12w", 12)]:
            stats, _ = api.request(f"/api/stats?trend_window={window}", cookie=cookie)
            assert stats["trend"]["requested_window"] == window
            assert stats["trend"]["granularity"] == "week"
            assert len(stats["trend"]["items"]) == expected, stats["trend"]
        all_months, _ = api.request("/api/stats?trend_window=all&trend_granularity=month", cookie=cookie)
        assert all_months["trend"]["resolved_window"] == "actual_months"
        assert len(all_months["trend"]["items"]) >= 3, all_months["trend"]

        summary = app.build_management_summary(
            [{"id": 1, "inspection_date": "2026-07-01", "normalized_status": "新增"}],
            {"items": []},
            [],
            today=date(2026, 7, 31),
        )
        assert summary["headline"] == "" and summary["recommendations"] == [], summary
        print("USABILITY_0_6_16_OK")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        shutil.rmtree(TEST_ROOT, ignore_errors=True)


if __name__ == "__main__":
    main()
