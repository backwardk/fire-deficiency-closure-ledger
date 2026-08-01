from __future__ import annotations

# 0.6.2：总览“全部/本周”范围与短周期智能分析回归。
import json
import os
import sys
import tempfile
import threading
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-dashboard-scope-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["NO_BROWSER"] = "1"
sys.path.insert(0, str(ROOT))

import app  # noqa: E402


def record(item_id: int, inspection_date: str, *, level: str = "B", contractor: str = "模拟包商") -> dict:
    return {
        "id": item_id,
        "inspection_date": inspection_date,
        "created_at": inspection_date + "T09:00:00+08:00",
        "due_date": "2026-07-20",
        "normalized_status": "整改中",
        "defect_level": level,
        "contractor_name": contractor,
        "system_name": "消防报警",
        "description": "支吊架缺失",
    }




def api_call(base: str, path: str, *, method: str = "GET", payload: dict | None = None, cookie: str = "", csrf: str = "") -> tuple[dict, dict[str, str]]:
    headers: dict[str, str] = {}
    if cookie:
        headers["Cookie"] = cookie
    if csrf:
        headers["X-CSRF-Token"] = csrf
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8")), dict(response.headers.items())


def assert_stats_scope() -> None:
    """验证前端参数最终由统计接口执行，不只是前端显示切换。"""
    app.init_db()
    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.AppHandler)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api_call(base, "/api/setup", method="POST", payload={"username": "admin", "display_name": "测试管理员", "password": "Admin123456"})
        login, headers = api_call(base, "/api/auth/login", method="POST", payload={"username": "admin", "password": "Admin123456"})
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        csrf = login["csrf_token"]
        for index, inspection_date in enumerate(("2026-06-01", "2026-07-28"), 1):
            api_call(base, "/api/defects", method="POST", payload={
                "serial_no": str(index), "inspection_date": inspection_date, "inspector": "范围测试",
                "package_type_id": "1", "building": "FAB2", "floor": "1F", "position": "测试轴",
                "system_name": "消防报警", "defect_level": "B", "description": f"范围测试缺失{index}",
                "measure": "", "responsible_user_id": "", "responsible_unit": "", "due_date": "", "completion_time": "",
            }, cookie=cookie, csrf=csrf)
        all_stats, _ = api_call(base, "/api/stats?dashboard_scope=all", cookie=cookie)
        weekly_stats, _ = api_call(base, "/api/stats?dashboard_scope=week", cookie=cookie)
        assert all_stats["total"] == 2
        assert weekly_stats["total"] == 1
        assert weekly_stats["scope"]["key"] == "week"
        assert weekly_stats["scope"]["label"].startswith("本周（")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def main() -> None:
    filters, all_scope = app.apply_dashboard_scope({"date_from": "2026-01-01"}, "all", today=date(2026, 7, 28))
    assert filters["date_from"] == "2026-01-01"
    assert all_scope["key"] == "all"

    weekly, weekly_scope = app.apply_dashboard_scope({"date_from": "2026-01-01"}, "week", today=date(2026, 7, 28))
    assert weekly["date_from"] == "2026-07-27"
    assert weekly["date_to"] == "2026-07-28"
    assert weekly_scope["overrides_manual_date"] is True

    rows = [
        record(1, "2026-07-27", level="A", contractor="包商甲"),
        record(2, "2026-07-28", contractor="包商甲"),
        record(3, "2026-07-28", contractor="包商甲"),
        record(4, "2026-07-28", contractor="包商乙"),
    ]
    trend = {"items": [{"label": "2026-W31", "backlog": 4, "created": 4, "closed": 0}]}
    insights = app.build_local_insights(rows, trend, today=date(2026, 7, 28), scope="week")
    assert any(item["rule_id"] == "weekly_contractor_open_concentrated" for item in insights)
    assert any(item["rule_id"] == "a_overdue_open" for item in insights)
    assert_stats_scope()
    print("DASHBOARD_SCOPE_0_6_2_OK")


if __name__ == "__main__":
    main()
