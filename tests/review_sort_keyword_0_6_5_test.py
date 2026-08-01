from __future__ import annotations

# 0.6.5：单机复查闭环、排序白名单与工程构件关键词回归。
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="missing-summary-review-sort-") as temp_name:
        temp = Path(temp_name)
        os.environ["MISSING_SUMMARY_DATA_DIR"] = str(temp / "data")
        os.environ["LOCALAPPDATA"] = str(temp / "local")
        os.environ["NO_BROWSER"] = "1"
        import app
        import integration_test as api

        app.ensure_dirs()
        app.init_db()
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.AppHandler)
        api.BASE = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            api.request("/api/setup", method="POST", payload={"username": "admin", "display_name": "测试管理员", "password": "Admin123456"}, expected=201)
            cookie, csrf = api.session_login("admin", "Admin123456")
            created_ids = []
            for level, due, description in [
                ("B", "2026-08-03", "U 型卡固定松动"),
                ("A", "2026-08-01", "U型卡缺少防松处理"),
                ("C", "2026-08-02", "支吊架标识缺失"),
            ]:
                item, _ = api.request("/api/defects", method="POST", payload={
                    "description": description, "measure": "已现场核对并完成整改", "building": "FAB2", "floor": "1F",
                    "position": "测试点位", "system_name": "喷淋系统", "defect_level": level, "due_date": due,
                }, cookie=cookie, csrf=csrf, expected=201)
                created_ids.append(int(item["id"]))
            # 同一工程师送复查后可人工复查通过；不自动关闭，必须显式调用 approve。
            api.request(f"/api/defects/{created_ids[0]}/transitions", method="POST", payload={"action": "prepare_review", "note": ""}, cookie=cookie, csrf=csrf)
            closed, _ = api.request(f"/api/defects/{created_ids[0]}/transitions", method="POST", payload={"action": "approve", "note": "已比对前后整改资料"}, cookie=cookie, csrf=csrf)
            assert closed["item"]["normalized_status"] == "已关闭"
            detail, _ = api.request(f"/api/defects/{created_ids[0]}", cookie=cookie)
            event = next(entry for entry in detail["events"] if entry["event_type"] == "approve")
            assert event["metadata"]["closure_method"] == "复查通过"
            assert event["username"] == "admin"
            # 已关闭记录不允许通过直接接口重复强制关闭，必须先走管理员重新打开流程。
            api.request(
                f"/api/defects/{created_ids[0]}/transitions",
                method="POST",
                payload={"action": "force_close", "note": "不应重复销项"},
                cookie=cookie,
                csrf=csrf,
                expected=400,
            )

            ascending, _ = api.request("/api/defects?page=1&page_size=10&sort_by=level&sort_direction=asc", cookie=cookie)
            assert [item["defect_level"] for item in ascending["items"]] == ["A", "B", "C"]
            descending, _ = api.request("/api/defects?page=1&page_size=10&sort_by=inspection_date&sort_direction=desc", cookie=cookie)
            assert len(descending["items"]) == 3
            fallback, _ = api.request("/api/defects?page=1&page_size=10&sort_by=not_allowed&sort_direction=asc", cookie=cookie)
            assert [int(item["id"]) for item in fallback["items"]] == sorted(created_ids)

            keywords = app.dashboard_keywords([{"id": 101, "description": "U 型卡安装不牢"}, {"id": 102, "description": "U型卡缺少防松处理"}])
            labels = {item["label"] for item in keywords}
            assert "U型卡" in labels
            assert "型卡" not in labels
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    print("REVIEW_SORT_KEYWORD_0_6_5_OK")


if __name__ == "__main__":
    main()
