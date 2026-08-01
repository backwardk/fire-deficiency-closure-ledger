from __future__ import annotations

"""0.5.15 整改证据闭环接口回归：文字证据、批量送复查、双人复查与审计。"""

import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-evidence-"))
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
        api.request("/api/setup", method="POST", payload={"username": "admin", "display_name": "管理员", "password": "Admin123456"}, expected=201)
        admin_cookie, admin_csrf = api.session_login("admin", "Admin123456")
        for username, display_name in (("engineer", "整改工程师"), ("reviewer", "复查工程师")):
            api.request("/api/admin/users", method="POST", payload={"username": username, "display_name": display_name, "password": "Testing12345", "role": "engineer"}, cookie=admin_cookie, csrf=admin_csrf, expected=201)
        engineer_cookie, engineer_csrf = api.session_login("engineer", "Testing12345")
        reviewer_cookie, reviewer_csrf = api.session_login("reviewer", "Testing12345")
        created, _ = api.request("/api/defects", method="POST", payload={
            "description": "文字整改证据测试", "measure": "现场复核后已重新固定并完成标识更新", "raw_status": "已完成",
            "building": "FAB1", "floor": "1F", "position": "东侧", "system_name": "消防报警", "defect_level": "B",
        }, cookie=admin_cookie, csrf=admin_csrf, expected=201)
        defect_id = int(created["id"])
        candidates, _ = api.request("/api/reviews/evidence-candidates", cookie=engineer_cookie)
        candidate = next(item for item in candidates["items"] if int(item["id"]) == defect_id)
        assert candidate["rectification_evidence"]["evidence_type"] == "text"
        assert candidate["rectification_evidence"]["can_submit_review"] is True
        submitted, _ = api.request("/api/reviews/evidence-candidates/submit", method="POST", payload={"ids": [defect_id]}, cookie=engineer_cookie, csrf=engineer_csrf)
        assert submitted["submitted"] == 1
        # 0.6.5：单机版由同一工程师完成资料录入和现场复查时，允许人工通过并结案；
        # 审核人、账号、时间和关闭方式仍由服务端写入事件与审计。
        closed, _ = api.request(f"/api/defects/{defect_id}/transitions", method="POST", payload={"action": "approve", "note": "现场已核对整改说明"}, cookie=engineer_cookie, csrf=engineer_csrf)
        assert closed["item"]["normalized_status"] == "已关闭"
        assert closed["item"]["reviewer_user_id"] is not None
        detail, _ = api.request(f"/api/defects/{defect_id}", cookie=engineer_cookie)
        assert any(item["event_type"] == "历史资料送复查" for item in detail["events"])
        assert any(item["event_type"] == "approve" and item["metadata"].get("closure_method") == "复查通过" for item in detail["events"])
        print("REVIEW_EVIDENCE_API_0_6_5_OK")
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(TEST_ROOT, ignore_errors=True)


if __name__ == "__main__":
    main()
