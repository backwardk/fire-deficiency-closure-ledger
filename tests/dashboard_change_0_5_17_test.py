from __future__ import annotations

"""0.5.17：厂建阶段变化总览接口回归。"""

import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-dashboard-0517-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["NO_BROWSER"] = "1"
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import integration_test as api  # noqa: E402


def main() -> None:
    app.init_db()
    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.AppHandler)
    api.BASE = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # 固定业务事件时间，避免“近三个月”自然月周桶随实际测试日期漂移。
        app.now_iso = lambda: "2026-07-31T09:00:00+08:00"
        api.request("/api/setup", method="POST", payload={"username": "admin", "display_name": "管理员", "password": "Admin123456"}, expected=201)
        admin_cookie, admin_csrf = api.session_login("admin", "Admin123456")
        api.request("/api/admin/users", method="POST", payload={"username": "reviewer", "display_name": "复查工程师", "password": "Testing12345", "role": "engineer"}, cookie=admin_cookie, csrf=admin_csrf, expected=201)
        reviewer_cookie, reviewer_csrf = api.session_login("reviewer", "Testing12345")

        base = {"building": "FAB1", "floor": "1F", "position": "消防泵房", "defect_level": "B"}
        closed, _ = api.request("/api/defects", method="POST", payload={
            **base, "inspection_date": "2026-06-08", "system_name": "消防报警", "contractor_name": "甲包商",
            "description": "手报按钮标识缺失", "measure": "已补充手报按钮标识", "raw_status": "已完成",
        }, cookie=admin_cookie, csrf=admin_csrf, expected=201)
        open_item, _ = api.request("/api/defects", method="POST", payload={
            **base, "inspection_date": "2026-06-15", "system_name": "消防水", "contractor_name": "乙包商",
            "description": "喷淋末端试水装置标识缺失",
        }, cookie=admin_cookie, csrf=admin_csrf, expected=201)
        api.request(f"/api/defects/{closed['id']}/transitions", method="POST", payload={"action": "prepare_review"}, cookie=admin_cookie, csrf=admin_csrf)
        api.request(f"/api/defects/{closed['id']}/transitions", method="POST", payload={"action": "approve", "note": ""}, cookie=reviewer_cookie, csrf=reviewer_csrf)

        stats, _ = api.request("/api/stats?trend_window=8w", cookie=admin_cookie)
        trend = stats["trend"]
        assert trend["items"], trend
        assert all({"created", "closed", "backlog", "net_change", "backlog_change_rate"}.issubset(item) for item in trend["items"])
        assert any(item["closed"] >= 1 for item in trend["items"]), trend
        assert any(item["backlog"] >= 1 for item in trend["items"]), trend
        assert {item["label"] for item in stats["contractor_distribution"]} >= {"甲包商", "乙包商"}
        assert {item["label"] for item in stats["system_distribution"]} >= {"消防报警", "消防水"}
        assert stats["keywords"] and all("缺失" not in item["label"] for item in stats["keywords"])
        # 范围和横轴独立：三个月按周可显示完整周序列，按月仍只显示三个月。
        weekly_axis, _ = api.request("/api/stats?trend_window=3m&trend_granularity=week", cookie=admin_cookie)
        assert weekly_axis["trend"]["granularity"] == "week"
        assert weekly_axis["trend"]["requested_granularity"] == "week"
        assert len(weekly_axis["trend"]["items"]) >= 12
        monthly_axis, _ = api.request("/api/stats?trend_window=3m&trend_granularity=month", cookie=admin_cookie)
        assert monthly_axis["trend"]["granularity"] == "month"
        assert monthly_axis["trend"]["requested_granularity"] == "month"
        assert len(monthly_axis["trend"]["items"]) == 3
        # 自定义范围必须同时作用于统计、趋势、建议和 PPT 的同一后端口径。
        custom, _ = api.request(
            "/api/stats?dashboard_scope=custom&date_from=2026-06-08&date_to=2026-06-08&trend_window=8w",
            cookie=admin_cookie,
        )
        assert custom["scope"]["key"] == "custom"
        assert custom["total"] == 1
        assert custom["scope"]["date_from"] == "2026-06-08"
        assert custom["scope"]["date_to"] == "2026-06-08"
        api.request("/api/stats?dashboard_scope=custom", cookie=admin_cookie, expected=400)
        api.request(
            "/api/stats?dashboard_scope=custom&date_from=2026-06-16&date_to=2026-06-15",
            cookie=admin_cookie,
            expected=400,
        )
        assert int(open_item["id"]) != int(closed["id"])
        print("DASHBOARD_CHANGE_0_5_17_OK")
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(TEST_ROOT, ignore_errors=True)


if __name__ == "__main__":
    main()
