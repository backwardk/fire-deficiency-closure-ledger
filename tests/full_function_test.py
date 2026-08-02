from __future__ import annotations

import base64
import io
import json
import os
import shutil
import sqlite3
import socket
import sys
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-v21-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["NO_BROWSER"] = "1"
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import integration_test as api_test  # noqa: E402


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def create_user(cookie: str, csrf: str, username: str, role: str = "engineer") -> int:
    result, _ = api_test.request(
        "/api/admin/users",
        method="POST",
        payload={
            "username": username,
            "display_name": username,
            "password": "Testing12345",
            "role": role,
        },
        cookie=cookie,
        csrf=csrf,
        expected=201,
    )
    return int(result["item"]["id"])


def create_package(cookie: str, csrf: str, name: str) -> int:
    result, _ = api_test.request(
        "/api/package-types",
        method="POST",
        payload={"name": name},
        cookie=cookie,
        csrf=csrf,
        expected=201,
    )
    return int(result["item"]["id"])


def create_defect(cookie: str, csrf: str, package_id: int, description: str) -> int:
    result, _ = api_test.request(
        "/api/defects",
        method="POST",
        payload={
            "serial_no": "",
            "inspection_date": "2026-06-30",
            "inspector": "自动化测试",
            "package_type_id": str(package_id),
            "building": "FAB2",
            "floor": "1F",
            "position": "测试位置",
            "system_name": "消防报警",
            "defect_level": "B",
            "description": description,
            "measure": "",
            "responsible_user_id": "",
            "responsible_unit": "",
            "due_date": "",
            "completion_time": "",
        },
        cookie=cookie,
        csrf=csrf,
        expected=201,
    )
    return int(result["id"])


def run_phase_tests() -> None:
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")

    unused_user_id = create_user(admin_cookie, admin_csrf, "unused_user")
    deleted_user, _ = api_test.request(
        f"/api/admin/users/{unused_user_id}",
        method="DELETE",
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert deleted_user["mode"] == "deleted"

    unused_package_id = create_package(admin_cookie, admin_csrf, "临时无引用包案")
    deleted_package, _ = api_test.request(
        f"/api/package-types/{unused_package_id}",
        method="DELETE",
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert deleted_package["mode"] == "deleted"

    package_id = create_package(admin_cookie, admin_csrf, "批量测试包案")
    open_defect_id = create_defect(admin_cookie, admin_csrf, package_id, "批量操作与图片权限测试")
    responsible_id = create_user(admin_cookie, admin_csrf, "bulk_owner")

    defects, _ = api_test.request("/api/defects?page=1&page_size=200", cookie=admin_cookie)
    closed_id = next(
        int(item["id"])
        for item in defects["items"]
        if item["normalized_status"] == "已关闭"
    )
    bulk_payload = {
        "ids": [open_defect_id, closed_id],
        "responsible_user_id": responsible_id,
        "responsible_unit": "批量责任单位",
        "due_date": "2026-07-15",
    }
    bulk_preview, _ = api_test.request(
        "/api/defects/bulk-preview",
        method="POST",
        payload=bulk_payload,
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert bulk_preview["selected"] == 2
    assert bulk_preview["eligible"] == 1
    assert bulk_preview["skipped_closed"] == 1
    assert bulk_preview["skipped_inactive"] == 0
    assert bulk_preview["unchanged"] == 0
    assert bulk_preview["conflicts"] == 0
    assert [field["label"] for field in bulk_preview["fields"]] == ["责任人", "责任单位", "计划完成日期"]
    bulk_payload["expected_versions"] = bulk_preview["expected_versions"]
    bulk_result, _ = api_test.request(
        "/api/defects/bulk-update",
        method="POST",
        payload=bulk_payload,
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert bulk_result["updated"] == 1
    assert bulk_result["skipped_closed"] == 1
    assert bulk_result["skipped_inactive"] == 0
    assert bulk_result["missing"] == 0
    assert bulk_result["unchanged"] == 0
    assert bulk_result["operation_id"]

    api_test.request(
        "/api/defects/bulk-preview",
        method="POST",
        payload={"ids": [open_defect_id], "responsible_unit": ""},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=400,
    )

    detail, _ = api_test.request(f"/api/defects/{open_defect_id}", cookie=admin_cookie)
    assert detail["item"]["responsible_user_id"] == responsible_id
    assert detail["item"]["responsible_unit"] == "批量责任单位"
    assert detail["item"]["due_date"] == "2026-07-15"
    assert any(event["event_type"] == "批量更新" for event in detail["events"])

    # 预览后如果记录被其他操作修改，旧预览不得覆盖新值。
    concurrency_payload = {"ids": [open_defect_id], "responsible_unit": "预览待提交单位"}
    concurrency_preview, _ = api_test.request(
        "/api/defects/bulk-preview",
        method="POST",
        payload=concurrency_payload,
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    api_test.request(
        "/api/defects/bulk-update",
        method="POST",
        payload={"ids": [open_defect_id], "responsible_unit": "其他窗口修改单位"},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    concurrency_payload["expected_versions"] = concurrency_preview["expected_versions"]
    api_test.request(
        "/api/defects/bulk-update",
        method="POST",
        payload=concurrency_payload,
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=409,
    )
    concurrent_detail, _ = api_test.request(f"/api/defects/{open_defect_id}", cookie=admin_cookie)
    assert concurrent_detail["item"]["responsible_unit"] == "其他窗口修改单位"

    deactivated_user, _ = api_test.request(
        f"/api/admin/users/{responsible_id}",
        method="DELETE",
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert deactivated_user["mode"] == "deactivated"
    assert deactivated_user["item"]["active"] == 0

    deactivated_package, _ = api_test.request(
        f"/api/package-types/{package_id}",
        method="DELETE",
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert deactivated_package["mode"] == "deactivated"
    assert deactivated_package["item"]["active"] == 0

    engineer_cookie, engineer_csrf = api_test.session_login("engineer", "Engineer123")
    uploaded, _ = api_test.request(
        f"/api/defects/{open_defect_id}/attachments",
        method="POST",
        multipart=("phase-photo.png", PNG, "image/png"),
        cookie=engineer_cookie,
        csrf=engineer_csrf,
        expected=201,
    )
    attachment_id = int(uploaded["ids"][0])
    detail, _ = api_test.request(f"/api/defects/{open_defect_id}", cookie=engineer_cookie)
    assert any(item["id"] == attachment_id for item in detail["attachments"])

    api_test.request(
        f"/api/attachments/{attachment_id}",
        method="DELETE",
        cookie=engineer_cookie,
        csrf=engineer_csrf,
    )
    detail, _ = api_test.request(f"/api/defects/{open_defect_id}", cookie=engineer_cookie)
    assert all(item["id"] != attachment_id for item in detail["attachments"])
    assert any(event["event_type"] == "删除照片" for event in detail["events"])

    audit, _ = api_test.request("/api/audit-logs?limit=500", cookie=admin_cookie)
    actions = {item["action"] for item in audit["items"]}
    assert {"bulk_update", "upload", "delete", "deactivate"}.issubset(actions)


def download(path: str, cookie: str) -> tuple[bytes, str]:
    request = urllib.request.Request(api_test.BASE + path, headers={"Cookie": cookie})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read(), response.headers.get("Content-Type", "")


def run_phase_3_5_tests() -> None:
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    users, _ = api_test.request("/api/admin/users", cookie=admin_cookie)
    engineer_id = next(int(item["id"]) for item in users["items"] if item["username"] == "engineer")
    quick_fields = {
        "package_type_id": "1",
        "building": "CUB1",
        "floor": "2F",
        "position": "A3轴消防箱旁",
        "system_name": "消火栓",
        "description": "快速录入测试：箱门标识缺失",
        "defect_level": "B",
        "responsible_unit": "消防维保组",
        "responsible_user_id": str(engineer_id),
        "due_date": "2026-07-20",
    }
    api_test.request(
        "/api/quick-entry",
        method="POST",
        multipart=("missing.png", PNG, "image/png"),
        multipart_field_name="photo",
        multipart_fields={**quick_fields, "description": ""},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=400,
    )
    created, _ = api_test.request(
        "/api/quick-entry",
        method="POST",
        multipart=("missing.png", PNG, "image/png"),
        multipart_field_name="photo",
        multipart_fields=quick_fields,
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=201,
    )
    assert created["status"] == "新增"
    assert created["has_photo"] is True
    detail, _ = api_test.request(f"/api/defects/{created['id']}", cookie=admin_cookie)
    item = detail["item"]
    assert item["source_file"] == "快速录入"
    assert item["normalized_status"] == "新增"
    assert item["building"] == "CUB1"
    assert item["responsible_user_id"] == engineer_id
    assert len(detail["attachments"]) == 1
    attachment = detail["attachments"][0]
    assert attachment["photo_type"] == "缺失照片"
    with app.db() as conn:
        stored = conn.execute("SELECT file_path, size_bytes FROM attachments WHERE id = ?", (attachment["id"],)).fetchone()
    assert not Path(stored["file_path"]).is_absolute()
    assert app.resolve_stored_path(stored["file_path"]).read_bytes() == PNG
    assert stored["size_bytes"] == len(PNG)

    tools, _ = api_test.request("/api/system-tools", cookie=admin_cookie)
    assert tools["version"] == app.APP_VERSION
    assert tools["author"] == "Orion Jiang"
    assert tools["ai_collaborator"] == "OpenAI GPT-5.6"
    assert tools["listen_address"].startswith("127.0.0.1:")
    assert tools["database_path"] == str(app.DB_PATH)
    assert tools["defect_count"] >= 5
    assert tools["photo_count"] >= 2

    backup, _ = api_test.request(
        "/api/backups",
        method="POST",
        payload={},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=201,
    )
    assert (app.BACKUP_DIR / backup["name"]).is_file()
    migration, _ = api_test.request(
        "/api/system-tools/migration-package",
        method="POST",
        payload={},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=201,
    )
    migration_path = app.BACKUP_DIR / migration["name"]
    pre_migration_backup_count = len(list(app.BACKUP_DIR.glob("pre-migration-*.zip")))
    assert migration_path.is_file()
    assert migration["name"].startswith("migration-")
    app.verify_backup(migration_path)

    opened: list[str] = []
    original_startfile = app.os.startfile
    app.os.startfile = lambda path: opened.append(str(path))
    try:
        api_test.request(
            "/api/system-tools/open-data-dir",
            method="POST",
            payload={},
            cookie=admin_cookie,
            csrf=admin_csrf,
        )
        api_test.request(
            "/api/system-tools/open-backup-dir",
            method="POST",
            payload={},
            cookie=admin_cookie,
            csrf=admin_csrf,
        )
    finally:
        app.os.startfile = original_startfile
    assert opened == [str(app.DATA_DIR), str(app.BACKUP_DIR)]

    reviewer_cookie, reviewer_csrf = api_test.session_login("reviewer", "Reviewer123")
    api_test.request(
        "/api/system-tools/open-data-dir",
        method="POST",
        payload={},
        cookie=reviewer_cookie,
        csrf=reviewer_csrf,
        expected=403,
    )

    excel, excel_type = download("/api/exports/excel", admin_cookie)
    photos, photo_type = download("/api/exports/photos", admin_cookie)
    assert excel[:4] == b"PK\x03\x04"
    assert "spreadsheetml" in excel_type
    assert photos[:4] == b"PK\x03\x04"
    assert photo_type == "application/zip"


def run_role_permission_tests() -> None:
    """验证管理员隔离、工程师合并角色和游客只读边界。"""
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    engineer_cookie, engineer_csrf = api_test.session_login("reviewer", "Reviewer123")
    api_test.request(
        "/api/auth/login",
        method="POST",
        payload={"username": "reviewer", "password": "Reviewer123", "login_mode": "guest"},
        expected=403,
    )
    with app.db() as conn:
        user_count_before = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    guest_cookie, guest_csrf = api_test.session_guest()
    with app.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == user_count_before
        assert conn.execute("SELECT COUNT(*) FROM guest_sessions").fetchone()[0] >= 1
    guest_me, _ = api_test.request("/api/auth/me", cookie=guest_cookie)
    assert guest_me["user"]["id"] == 0 and guest_me["user"]["anonymous"] is True
    admin_users, _ = api_test.request("/api/admin/users", cookie=admin_cookie)
    assert all(item["role"] != "guest" for item in admin_users["items"])
    public_users, _ = api_test.request("/api/users", cookie=guest_cookie)
    assert public_users["items"]
    assert all(item["role"] in {"admin", "engineer"} for item in public_users["items"])
    assert all("username" not in item and "last_login_at" not in item for item in public_users["items"])

    local_ai, _ = api_test.request("/api/admin/local-ai", cookie=admin_cookie)
    assert local_ai["enabled"] is False and local_ai["adapter"] == "openai_compatible"
    saved_local_ai, _ = api_test.request(
        "/api/admin/local-ai", method="PUT",
        payload={"enabled": False, "adapter": "generic_json", "endpoint": "http://127.0.0.1:9999/ai", "auth_type": "none"},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    assert saved_local_ai["adapter"] == "generic_json" and saved_local_ai["enabled"] is False
    api_test.request(
        "/api/admin/local-ai", method="PUT", payload={"enabled": False},
        cookie=engineer_cookie, csrf=engineer_csrf, expected=403,
    )
    for path in ("/api/admin/users", "/api/admin/local-ai", "/api/audit-logs", "/api/backups", "/api/system-tools/it-review"):
        api_test.request(path, cookie=engineer_cookie, expected=403)

    # 工程师可独立完成整套台账接力，但不能读取普通备份或进入管理员维护接口。
    engineer_tools, _ = api_test.request("/api/system-tools", cookie=engineer_cookie)
    assert engineer_tools["version"] == app.APP_VERSION
    admin_backup, _ = api_test.request(
        "/api/backups",
        method="POST",
        payload={},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=201,
    )
    engineer_migration, _ = api_test.request(
        "/api/system-tools/migration-package",
        method="POST",
        payload={},
        cookie=engineer_cookie,
        csrf=engineer_csrf,
        expected=201,
    )
    engineer_migration_path = app.BACKUP_DIR / engineer_migration["name"]
    assert engineer_migration_path.is_file()
    migration_bytes, migration_type = download(engineer_migration["download_url"], engineer_cookie)
    assert migration_bytes[:4] == b"PK\x03\x04" and migration_type == "application/zip"
    api_test.request(
        f"/api/backups/{admin_backup['name']}/download",
        cookie=engineer_cookie,
        expected=403,
    )
    engineer_preview, _ = api_test.request(
        "/api/system-tools/migration-preview",
        method="POST",
        multipart=("engineer-migration.zip", engineer_migration_path.read_bytes(), "application/zip"),
        cookie=engineer_cookie,
        csrf=engineer_csrf,
    )
    assert engineer_preview["defect_count"] >= 1
    api_test.request(
        "/api/system-tools/migration-restore",
        method="POST",
        payload={
            "preview_token": engineer_preview["preview_token"],
            "confirmation": "错误确认",
        },
        cookie=engineer_cookie,
        csrf=engineer_csrf,
        expected=400,
    )

    engineer_excel, engineer_excel_type = download("/api/exports/excel?record_state=all", engineer_cookie)
    engineer_photos, engineer_photo_type = download("/api/exports/photos?record_state=all", engineer_cookie)
    assert engineer_excel[:4] == b"PK\x03\x04" and "spreadsheetml" in engineer_excel_type
    assert engineer_photos[:4] == b"PK\x03\x04" and engineer_photo_type == "application/zip"
    api_test.request("/api/reviews?page=1&page_size=10", cookie=engineer_cookie)
    api_test.request("/api/batches", cookie=engineer_cookie)

    for path in ("/api/admin/users", "/api/admin/local-ai", "/api/audit-logs", "/api/backups", "/api/system-tools", "/api/reviews", "/api/batches", "/api/exports/excel", "/api/exports/photos", "/api/system-tools/it-review"):
        api_test.request(path, cookie=guest_cookie, expected=403)
    api_test.request(
        "/api/system-tools/migration-package",
        method="POST",
        payload={},
        cookie=guest_cookie,
        csrf=guest_csrf,
        expected=403,
    )
    api_test.request("/api/stats", cookie=guest_cookie)
    api_test.request("/api/defects?page=1&page_size=10", cookie=guest_cookie)
    api_test.request(
        "/api/defects",
        method="POST",
        payload={"description": "游客不应创建"},
        cookie=guest_cookie,
        csrf=guest_csrf,
        expected=403,
    )
    logout_cookie, logout_csrf = api_test.session_guest()
    api_test.request(
        "/api/auth/logout", method="POST", payload={},
        cookie=logout_cookie, csrf=logout_csrf,
    )
    api_test.request("/api/auth/me", cookie=logout_cookie, expected=401)
    # 浏览器主动断开属于正常网络收尾，不能再次尝试写响应或产生运行错误日志。
    app.handle_exception(None, ConnectionAbortedError("client closed"))  # type: ignore[arg-type]
    assert app.ROLES == ("admin", "engineer", "guest")
    assert app.SCHEMA_VERSION == 14
    # 中文姓名和 E 开头工号均可作为登录用户名，兼容未来公司账号规则。
    assert create_user(admin_cookie, admin_csrf, "江工") > 0
    assert create_user(admin_cookie, admin_csrf, "") > 0
    with app.db() as conn:
        now = app.now_iso()
        conn.execute(
            "INSERT INTO users(username, display_name, password_hash, role, active, created_at, updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            ("legacy-reviewer", "历史复查人", "test", "reviewer", now, now),
        )
        conn.execute(
            "INSERT INTO users(username, display_name, password_hash, role, active, created_at, updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            ("legacy-viewer", "历史只读用户", "test", "viewer", now, now),
        )
        app.migrate(conn)
        migrated = dict(conn.execute(
            "SELECT username, role FROM users WHERE username IN ('legacy-reviewer', 'legacy-viewer')"
        ).fetchall())
        assert migrated == {"legacy-reviewer": "engineer", "legacy-viewer": "guest"}
        conn.execute("DELETE FROM users WHERE username IN ('legacy-reviewer', 'legacy-viewer')")


def run_authentication_framework_api_tests() -> None:
    """验证 OIDC 仅为只读预留，未配置时本地认证和游客边界不变。"""
    admin_cookie, _ = api_test.session_login("admin", "Admin123456")
    status, _ = api_test.request("/api/admin/authentication", cookie=admin_cookie)
    assert status == {
        "provider": "oidc",
        "enabled": False,
        "status": "not_configured",
        "label": "统一认证：未配置（后续由 IT 对接）",
        "network_access": False,
        "identity_fields": ["issuer", "subject", "username", "display_name", "employee_id", "group_ids"],
        "active_provider": "local",
    }
    guest_cookie, _ = api_test.session_guest()
    api_test.request("/api/admin/authentication", cookie=guest_cookie, expected=403)


def run_registration_tests() -> None:
    """登录页注册只能生成待启用工程师账号，管理员启用前不能取得业务权限。"""
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    username = "T"
    api_test.request(
        "/api/auth/register", method="POST",
        payload={"username": username, "display_name": "注册测试工程师", "password": "Register12345"},
        expected=201,
    )
    api_test.request(
        "/api/auth/register", method="POST",
        payload={"username": username, "display_name": "重复申请", "password": "Register12345"},
        expected=400,
    )
    # 待启用账号不得登录，避免注册接口直接形成可用工程师权限。
    api_test.request(
        "/api/auth/login", method="POST",
        payload={"username": username, "password": "Register12345", "login_mode": "account"},
        expected=401,
    )
    users, _ = api_test.request("/api/admin/users", cookie=admin_cookie)
    pending = next(item for item in users["items"] if item["username"] == username)
    assert pending["role"] == "engineer" and pending["active"] == 0
    assert pending["registration_requested_at"]
    api_test.request(
        f"/api/admin/users/{pending['id']}", method="PUT",
        payload={"display_name": pending["display_name"], "role": "engineer", "active": True},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    enabled_users, _ = api_test.request("/api/admin/users", cookie=admin_cookie)
    enabled = next(item for item in enabled_users["items"] if item["username"] == username)
    assert enabled["active"] == 1 and not enabled["registration_requested_at"]
    api_test.session_login(username, "Register12345")
    with app.db() as conn:
        request_audit = conn.execute(
            "SELECT user_id, action, detail FROM audit_logs WHERE entity_type='user' AND entity_id=? AND action='registration_request'",
            (str(pending["id"]),),
        ).fetchone()
    assert request_audit and request_audit["user_id"] is None
    assert "等待管理员启用" in request_audit["detail"]

def run_no_photo_exception_tests() -> None:
    """工程师可有依据地无图结案，但不能绕过已有照片的正常复查流程。"""
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    engineer_cookie, engineer_csrf = api_test.session_login("engineer", "Engineer123")
    guest_cookie, guest_csrf = api_test.session_guest()
    packages, _ = api_test.request("/api/package-types", cookie=admin_cookie)
    package_id = int(packages["items"][0]["id"])
    defect_id = create_defect(engineer_cookie, engineer_csrf, package_id, "无需整改照片的资料类缺失")
    stats_before, _ = api_test.request("/api/stats", cookie=engineer_cookie)
    api_test.request(
        f"/api/defects/{defect_id}/transitions", method="POST",
        payload={"action": "close_without_photo", "reason_category": "资料错误", "note": ""},
        cookie=engineer_cookie, csrf=engineer_csrf, expected=400,
    )
    api_test.request(
        f"/api/defects/{defect_id}/transitions", method="POST",
        payload={"action": "close_without_photo", "reason_category": "资料错误", "note": "现场确认属于资料更正，无需照片"},
        cookie=guest_cookie, csrf=guest_csrf, expected=403,
    )
    api_test.request(
        f"/api/defects/{defect_id}/transitions", method="POST",
        payload={"action": "close_without_photo", "reason_category": "未定义类别", "note": "现场确认属于资料更正，无需照片"},
        cookie=engineer_cookie, csrf=engineer_csrf, expected=400,
    )
    api_test.request(
        f"/api/defects/{defect_id}/transitions", method="POST",
        payload={"action": "close_without_photo", "reason_category": "资料错误", "note": "太短"},
        cookie=engineer_cookie, csrf=engineer_csrf, expected=400,
    )
    closed, _ = api_test.request(
        f"/api/defects/{defect_id}/transitions", method="POST",
        payload={"action": "close_without_photo", "reason_category": "资料错误", "note": "现场确认属于资料更正，无需照片"},
        cookie=engineer_cookie, csrf=engineer_csrf,
    )
    assert closed["item"]["normalized_status"] == "已关闭"
    assert closed["item"]["reviewer_user_id"] is not None
    assert closed["item"]["review_note"].startswith("无照片例外结案（资料错误）：")
    detail, _ = api_test.request(f"/api/defects/{defect_id}", cookie=engineer_cookie)
    closure_event = next(event for event in detail["events"] if event["event_type"] == "无照片例外结案")
    assert closure_event["username"] == "engineer"
    assert closure_event["user_name"] == "整改工程师"
    assert closure_event["user_role"] == "engineer"
    assert closure_event["metadata"]["reason_category"] == "资料错误"
    assert closure_event["closure_method"] == "无照片例外结案"
    assert detail["closure_record"]["id"] == closure_event["id"]
    assert detail["item"]["reviewer_username"] == "engineer"
    assert detail["item"]["reviewer_role"] == "engineer"
    stats_after, _ = api_test.request("/api/stats", cookie=engineer_cookie)
    assert stats_after["verified_closed"] == stats_before["verified_closed"]
    assert stats_after["unverified_closed"] == stats_before["unverified_closed"] + 1
    with app.db() as conn:
        audit_row = conn.execute(
            "SELECT action, detail FROM audit_logs WHERE entity_type='defect' AND entity_id=? ORDER BY id DESC LIMIT 1",
            (str(defect_id),),
        ).fetchone()
    assert audit_row and audit_row["action"] == "transition"
    assert "操作人：整改工程师（账号：engineer）" in audit_row["detail"]
    assert "角色：工程师" in audit_row["detail"]
    assert "状态：新增 → 已关闭" in audit_row["detail"]
    assert "原因分类：资料错误" in audit_row["detail"]
    assert "结案依据：现场确认属于资料更正" in audit_row["detail"]
    # 操作人改名后，历史流程仍显示结案当时的姓名快照。
    with app.db() as conn:
        conn.execute("UPDATE users SET display_name='姓名已调整' WHERE username='engineer'")
    snapshot_detail, _ = api_test.request(f"/api/defects/{defect_id}", cookie=engineer_cookie)
    assert snapshot_detail["closure_record"]["user_name"] == "整改工程师"
    with app.db() as conn:
        conn.execute("UPDATE users SET display_name='整改工程师' WHERE username='engineer'")

    photographed_id = create_defect(engineer_cookie, engineer_csrf, package_id, "已有整改照片必须正常复查")
    api_test.request(
        f"/api/defects/{photographed_id}/attachments", method="POST",
        multipart=("整改照片.png", PNG, "image/png"),
        cookie=engineer_cookie, csrf=engineer_csrf, expected=201,
    )
    rejected, _ = api_test.request(
        f"/api/defects/{photographed_id}/transitions", method="POST",
        payload={"action": "close_without_photo", "reason_category": "其他", "note": "不应绕过正常流程"},
        cookie=engineer_cookie, csrf=engineer_csrf, expected=400,
    )
    assert "正常提交复查流程" in rejected["error"]

    waiting_id = create_defect(engineer_cookie, engineer_csrf, package_id, "待复查状态不得例外结案")
    with app.db() as conn:
        conn.execute("UPDATE defects SET normalized_status='待复查' WHERE id=?", (waiting_id,))
    api_test.request(
        f"/api/defects/{waiting_id}/transitions", method="POST",
        payload={"action": "close_without_photo", "reason_category": "其他", "note": "待复查记录不能跳过复查直接结案"},
        cookie=engineer_cookie, csrf=engineer_csrf, expected=403,
    )

def run_disposition_traceability_tests() -> None:
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    engineer_cookie, engineer_csrf = api_test.session_login("engineer", "Engineer123")
    guest_cookie, _ = api_test.session_guest()
    packages, _ = api_test.request("/api/package-types", cookie=admin_cookie)
    package_id = int(packages["items"][0]["id"])
    main_id = create_defect(admin_cookie, admin_csrf, package_id, "追溯主记录")
    duplicate_id = create_defect(admin_cookie, admin_csrf, package_id, "追溯重复记录")

    detail, _ = api_test.request(f"/api/defects/{main_id}", cookie=admin_cookie)
    assert detail["baseline_kind"] == "manual"
    assert detail["field_differences"] == []
    update_payload = {
        "serial_no": "", "inspection_date": "2026-06-30", "inspector": "自动化测试",
        "package_type_id": str(package_id), "building": "FAB2", "floor": "1F",
        "position": "测试位置", "system_name": "消防报警", "defect_level": "B",
        "description": "追溯主记录-已修改", "measure": "", "responsible_user_id": "",
        "responsible_unit": "", "due_date": "", "completion_time": "",
    }
    api_test.request(f"/api/defects/{main_id}", method="PUT", payload=update_payload, cookie=admin_cookie, csrf=admin_csrf)
    detail, _ = api_test.request(f"/api/defects/{main_id}", cookie=admin_cookie)
    assert any(item["key"] == "description" for item in detail["field_differences"])

    api_test.request(
        f"/api/defects/{duplicate_id}/disposition", method="POST",
        payload={"action": "merge", "target_id": main_id, "reason": "自动化重复测试"},
        cookie=engineer_cookie, csrf=engineer_csrf, expected=403,
    )
    api_test.request(
        f"/api/defects/{duplicate_id}/disposition", method="POST",
        payload={"action": "merge", "target_id": main_id, "reason": "自动化重复测试"},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    merged_detail, _ = api_test.request(f"/api/defects/{duplicate_id}", cookie=admin_cookie)
    assert merged_detail["item"]["record_state"] == "merged"
    assert merged_detail["merged_into"]["id"] == main_id
    api_test.request(f"/api/defects/{duplicate_id}", cookie=guest_cookie, expected=403)
    target_detail, _ = api_test.request(f"/api/defects/{main_id}", cookie=admin_cookie)
    assert any(item["id"] == duplicate_id for item in target_detail["merged_records"])

    api_test.request(
        f"/api/defects/{duplicate_id}/disposition", method="POST",
        payload={"action": "unmerge", "reason": "验证可撤销"}, cookie=admin_cookie, csrf=admin_csrf,
    )
    api_test.request(
        f"/api/defects/{duplicate_id}/disposition", method="POST",
        payload={"action": "void", "reason": "验证作废"}, cookie=admin_cookie, csrf=admin_csrf,
    )
    active, _ = api_test.request("/api/defects?page=1&page_size=200", cookie=admin_cookie)
    assert duplicate_id not in {item["id"] for item in active["items"]}
    void_rows, _ = api_test.request("/api/defects?record_state=void&page=1&page_size=200", cookie=admin_cookie)
    assert duplicate_id in {item["id"] for item in void_rows["items"]}
    api_test.request(
        f"/api/defects/{duplicate_id}/disposition", method="POST",
        payload={"action": "restore", "reason": "验证恢复"}, cookie=admin_cookie, csrf=admin_csrf,
    )


def run_phase_7_tests() -> None:
    assert app.acquire_data_lock() is True
    assert app.acquire_data_lock() is False
    app.release_data_lock()
    assert app.acquire_data_lock() is True
    app.release_data_lock()

    meta, _ = api_test.request("/api/meta")
    assert meta["deployment"] == {
        "mode": "single",
        "database": "sqlite",
        "listen_scope": "localhost",
        "multi_user_api_reserved": True,
    }
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    tools, _ = api_test.request("/api/system-tools", cookie=admin_cookie)
    diagnostic_keys = {item["key"] for item in tools["diagnostics"]["checks"]}
    assert {
        "ledger_lock",
        "program_location",
        "data_location_binding",
        "data_storage",
        "data_writable",
        "backup_writable",
        "log_writable",
        "persistence",
        "disk_space",
        "backup_age",
    } <= diagnostic_keys
    assert app.is_network_path(Path(r"\\server\share\台账")) is True
    assert app.storage_location_info(Path(r"\\server\share\台账"))["kind"] == "unc"
    assert app.is_network_path(app.DATA_DIR) is False
    assert tools["program_directory"] == str(app.APP_DIR)
    assert tools["program_location"]["kind"] in {"local", "user_profile", "temporary", "mapped_network", "unc", "removable"}
    assert tools["data_location"]["is_network"] is False

    diagnostics_zip, diagnostics_type = download(
        "/api/system-tools/diagnostics-export",
        admin_cookie,
    )
    assert diagnostics_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(diagnostics_zip)) as archive:
        assert "diagnostics.json" in archive.namelist()

    it_report, it_report_type = download("/api/system-tools/it-review", admin_cookie)
    assert it_report_type == "text/plain; charset=utf-8"
    it_text = it_report.decode("utf-8-sig")
    assert "IT 审核清单" in it_text
    assert "127.0.0.1" in it_text
    assert "公网通信：无" in it_text
    assert "EXE SHA-256" in it_text

    occupied = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    occupied.bind(("127.0.0.1", 0))
    occupied.listen(1)
    occupied_port = int(occupied.getsockname()[1])
    fallback_server = None
    try:
        fallback_server, selected_port = app.create_local_server(occupied_port, attempts=3)
        assert selected_port > occupied_port
    finally:
        occupied.close()
        if fallback_server is not None:
            fallback_server.server_close()

    original_data_dir = app.DATA_DIR
    original_db_path = app.DB_PATH
    original_binding_path = app.DEPLOYMENT_BINDING_PATH
    configured_data_dir = os.environ.pop("MISSING_SUMMARY_DATA_DIR", None)
    try:
        binding_root = TEST_ROOT / "binding-test"
        previous_data = binding_root / "old-data"
        current_data = binding_root / "new-data"
        previous_data.mkdir(parents=True)
        app.DATA_DIR = current_data
        app.DB_PATH = current_data / "missing_summary.db"
        app.DEPLOYMENT_BINDING_PATH = binding_root / "deployment-location.json"
        app.DEPLOYMENT_BINDING_PATH.write_text(
            app.json.dumps({"data_directory": str(previous_data.resolve())}, ensure_ascii=False),
            encoding="utf-8",
        )
        binding = app.data_location_binding_status()
        assert binding["status"] == "error" and binding["changed"] is True
        try:
            app.validate_data_location_binding()
            raise AssertionError("数据位置变化未阻止启动")
        except RuntimeError as exc:
            assert "迁移包恢复" in str(exc)
    finally:
        app.DATA_DIR = original_data_dir
        app.DB_PATH = original_db_path
        app.DEPLOYMENT_BINDING_PATH = original_binding_path
        if configured_data_dir is not None:
            os.environ["MISSING_SUMMARY_DATA_DIR"] = configured_data_dir

    marker = app.DATA_DIR / ".persistence-marker.json"
    first = app.persistence_status(update_marker=True)
    assert marker.is_file()
    marker_payload = app.json.loads(marker.read_text(encoding="utf-8"))
    current_boot = app.current_boot_epoch()
    if current_boot is not None:
        marker_payload["last_boot_epoch"] = current_boot - 7200
        marker.write_text(app.json.dumps(marker_payload, ensure_ascii=False), encoding="utf-8")
        persisted = app.persistence_status()
        assert persisted["verified"] is True

    migration, _ = api_test.request(
        "/api/system-tools/migration-package",
        method="POST",
        payload={},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=201,
    )
    migration_path = app.BACKUP_DIR / migration["name"]
    pre_migration_backup_count = len(list(app.BACKUP_DIR.glob("pre-migration-*.zip")))
    before_stats, _ = api_test.request("/api/stats", cookie=admin_cookie)
    with app.db() as conn:
        before_user_count = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        photo_rows = conn.execute(
            "SELECT file_path FROM attachments WHERE file_path <> '' ORDER BY id"
        ).fetchall()
    before_photo_hashes = sorted(
        app.sha256_file(path)
        for row in photo_rows
        if (path := app.try_resolve_stored_path(str(row["file_path"]))) is not None
        and path.is_file()
    )
    create_defect(admin_cookie, admin_csrf, 1, "迁移恢复后应消失的临时记录")

    malicious_buffer = io.BytesIO()
    with zipfile.ZipFile(malicious_buffer, "w") as archive:
        archive.writestr("../escape.txt", b"unsafe")
        archive.writestr("manifest.json", b'{"format":1,"files":{}}')
        archive.writestr("data/missing_summary.db", b"not-a-database")
    api_test.request(
        "/api/system-tools/migration-preview",
        method="POST",
        multipart=("malicious.zip", malicious_buffer.getvalue(), "application/zip"),
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=400,
    )

    future_db = TEST_ROOT / "future-schema.db"
    source_conn = sqlite3.connect(app.DB_PATH)
    target_conn = sqlite3.connect(future_db)
    try:
        source_conn.backup(target_conn)
    finally:
        target_conn.close()
        source_conn.close()
    future_conn = sqlite3.connect(future_db)
    try:
        future_conn.execute(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) VALUES (?, datetime('now'))",
            (app.SCHEMA_VERSION + 1,),
        )
        future_conn.commit()
    finally:
        future_conn.close()
    future_package = app.create_backup(
        future_db,
        app.ATTACHMENT_DIR,
        app.BACKUP_DIR,
        prefix="future-schema",
        application_version="9.0.0",
    )
    api_test.request(
        "/api/system-tools/migration-preview",
        method="POST",
        multipart=("future-schema.zip", future_package.read_bytes(), "application/zip"),
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=400,
    )

    expired_preview, _ = api_test.request(
        "/api/system-tools/migration-preview",
        method="POST",
        multipart=("migration-expired.zip", migration_path.read_bytes(), "application/zip"),
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    expired_token = expired_preview["preview_token"]
    expired_meta_path = app.STAGING_DIR / f"migration-{expired_token}.json"
    expired_meta = app.json.loads(expired_meta_path.read_text(encoding="utf-8"))
    expired_staged = Path(expired_meta["path"])
    expired_meta["expires_at"] = "2000-01-01T00:00:00+08:00"
    expired_meta_path.write_text(
        app.json.dumps(expired_meta, ensure_ascii=False),
        encoding="utf-8",
    )
    api_test.request(
        "/api/system-tools/migration-restore",
        method="POST",
        payload={"preview_token": expired_token, "confirmation": "确认恢复"},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=400,
    )
    assert not expired_meta_path.exists() and not expired_staged.exists()

    migration_engineer_cookie, migration_engineer_csrf = api_test.session_login("reviewer", "Reviewer123")
    preview, _ = api_test.request(
        "/api/system-tools/migration-preview",
        method="POST",
        multipart=("migration.zip", migration_path.read_bytes(), "application/zip"),
        cookie=migration_engineer_cookie,
        csrf=migration_engineer_csrf,
    )
    assert preview["defect_count"] == before_stats["total"]
    assert preview["user_count"] == before_user_count
    assert preview["photo_count"] == len(before_photo_hashes)
    assert preview["source_app_version"] == app.APP_VERSION
    assert preview["source_schema_version"] == app.SCHEMA_VERSION
    assert preview["target_schema_version"] == app.SCHEMA_VERSION
    assert len(preview["package_sha256"]) == 64
    assert preview["expires_at"]

    preview_token = preview["preview_token"]
    preview_meta_path = app.STAGING_DIR / f"migration-{preview_token}.json"
    preview_meta = app.json.loads(preview_meta_path.read_text(encoding="utf-8"))
    preview_staged = Path(preview_meta["path"])
    preview_bytes = preview_staged.read_bytes()
    preview_staged.write_bytes(preview_bytes + b"tampered")
    api_test.request(
        "/api/system-tools/migration-restore",
        method="POST",
        payload={"preview_token": preview_token, "confirmation": "确认恢复"},
        cookie=migration_engineer_cookie,
        csrf=migration_engineer_csrf,
        expected=400,
    )
    preview_staged.write_bytes(preview_bytes)
    api_test.request(
        "/api/system-tools/migration-restore",
        method="POST",
        payload={"preview_token": preview_token, "confirmation": "错误确认"},
        cookie=migration_engineer_cookie,
        csrf=migration_engineer_csrf,
        expected=400,
    )
    restored, _ = api_test.request(
        "/api/system-tools/migration-restore",
        method="POST",
        payload={"preview_token": preview_token, "confirmation": "确认恢复"},
        cookie=migration_engineer_cookie,
        csrf=migration_engineer_csrf,
    )
    assert restored["restart_required"] is True
    api_test.request("/api/system-tools", cookie=admin_cookie, expected=401)
    new_cookie, _ = api_test.session_login("admin", "Admin123456")
    after_stats, _ = api_test.request("/api/stats", cookie=new_cookie)
    assert after_stats["total"] == before_stats["total"]
    with app.db() as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]) == before_user_count
        restored_photo_rows = conn.execute(
            "SELECT file_path FROM attachments WHERE file_path <> '' ORDER BY id"
        ).fetchall()
    restored_photo_hashes = sorted(
        app.sha256_file(path)
        for row in restored_photo_rows
        if (path := app.try_resolve_stored_path(str(row["file_path"]))) is not None
        and path.is_file()
    )
    assert restored_photo_hashes == before_photo_hashes
    assert len(list(app.BACKUP_DIR.glob("pre-migration-*.zip"))) == pre_migration_backup_count + 1


def run_phase_8_tests() -> None:
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")

    if os.name == "nt":
        assert app.acquire_single_instance() is True
        assert app.acquire_single_instance() is False
        app.release_single_instance()

    app.mark_runtime_started(9999)
    app.mark_runtime_stopped()
    assert app.runtime_state_status()["status"] == "ok"
    runtime_payload = app.json.loads(app.RUNTIME_STATE_PATH.read_text(encoding="utf-8"))
    runtime_payload["clean_shutdown"] = False
    app.RUNTIME_STATE_PATH.write_text(
        app.json.dumps(runtime_payload, ensure_ascii=False),
        encoding="utf-8",
    )
    app.mark_runtime_started(9999)
    assert app.runtime_state_status()["status"] == "warning"
    app.mark_runtime_stopped()

    with app.db() as conn:
        conn.execute("DELETE FROM schema_migrations")
        conn.execute(
            "INSERT INTO schema_migrations(version, applied_at) VALUES (?, datetime('now'))",
            (app.SCHEMA_VERSION - 1,),
        )
    upgrade_backup = app.backup_before_schema_upgrade()
    assert upgrade_backup.startswith("pre-upgrade-")
    with app.db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) VALUES (?, datetime('now'))",
            (app.SCHEMA_VERSION,),
        )

    maintenance, _ = api_test.request(
        "/api/system-tools/database-maintenance",
        method="POST",
        payload={},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert maintenance["ok"] is True
    assert maintenance["quick_check"].lower() == "ok"
    assert maintenance["analyzed"] is True

    with app.db() as conn:
        attachment = conn.execute(
            """
            SELECT a.id, a.file_path
            FROM attachments a JOIN defects d ON d.id = a.defect_id
            WHERE d.source_file = '快速录入'
            ORDER BY a.id DESC LIMIT 1
            """
        ).fetchone()
    original_path = app.resolve_stored_path(attachment["file_path"])
    original_bytes = original_path.read_bytes()
    thumbnail, thumbnail_type = download(
        f"/api/attachments/{attachment['id']}/thumbnail",
        admin_cookie,
    )
    assert thumbnail_type == "image/jpeg"
    assert thumbnail[:2] == b"\xff\xd8"
    assert original_path.read_bytes() == original_bytes
    assert app.thumbnail_path(int(attachment["id"])).is_file()

    with app.db() as conn:
        defect_id = int(conn.execute("SELECT id FROM defects ORDER BY id LIMIT 1").fetchone()[0])
        cursor = conn.execute(
            """
            INSERT INTO attachments(defect_id, photo_type, source_ref, file_path, original_name)
            VALUES (?, '缺失照片', '故障模拟', ?, 'missing.jpg')
            """,
            (defect_id, str(app.ATTACHMENT_DIR / "missing.jpg")),
        )
        missing_attachment_id = int(cursor.lastrowid)
    orphan = app.ATTACHMENT_DIR / "orphan" / "orphan.jpg"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(PNG)
    stale_thumbnail = app.THUMBNAIL_DIR / "999999.jpg"
    stale_thumbnail.parent.mkdir(parents=True, exist_ok=True)
    stale_thumbnail.write_bytes(b"stale")
    stale_staging = app.STAGING_DIR / "stale.tmp"
    stale_staging.write_bytes(b"stale")
    old_time = app.time.time() - 25 * 3600
    os.utime(stale_staging, (old_time, old_time))

    scan, _ = api_test.request(
        "/api/system-tools/maintenance-scan",
        cookie=admin_cookie,
    )
    assert scan["missing_attachment_records"] >= 1
    assert scan["orphan_original_files"] >= 1
    assert scan["stale_thumbnails"] >= 1
    assert scan["stale_staging_files"] >= 1
    api_test.request(
        "/api/system-tools/repair-storage",
        method="POST",
        payload={"confirmation": "错误确认"},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=400,
    )
    repaired, _ = api_test.request(
        "/api/system-tools/repair-storage",
        method="POST",
        payload={"confirmation": "确认修复"},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert repaired["backup"].startswith("pre-repair-")
    assert repaired["removed_attachment_records"] >= 1
    assert repaired["moved_orphan_originals"] >= 1
    assert repaired["deleted_stale_thumbnails"] >= 1
    assert repaired["staging_deleted"] >= 1
    assert repaired["after"]["missing_attachment_records"] == 0
    assert repaired["after"]["orphan_original_files"] == 0
    with app.db() as conn:
        assert conn.execute(
            "SELECT 1 FROM attachments WHERE id = ?",
            (missing_attachment_id,),
        ).fetchone() is None
    assert not orphan.exists()
    assert any(path.name == "orphan.jpg" for path in app.RECOVERY_DIR.rglob("orphan.jpg"))
    assert not stale_thumbnail.exists()
    assert not stale_staging.exists()

    assert "password=[已隐藏]" in app.redact_log_text("password=Secret123")
    old_log = app.LOG_DIR / "old.log"
    old_log.write_text("old", encoding="utf-8")
    old_log_time = app.time.time() - 31 * 86400
    os.utime(old_log, (old_log_time, old_log_time))
    rotated = app.rotate_logs()
    assert rotated["deleted"] >= 1
    assert not old_log.exists()


def run_excel_evolution_tests() -> None:
    """验证0.3.5-0.3.6的保守映射、多工作表和多照片预览。"""
    fixture = ROOT / "tests" / "fixtures" / "excel" / "多照片-多工作表.xlsx"
    sheets, records, issues = app.workbook_rows(fixture)
    assert [sheet["mapping_confidence"] for sheet in sheets] == ["certain", "suspected"]
    assert sheets[0]["included_default"] is True and sheets[1]["included_default"] is False
    assert [len(record["images"]) for record in records] == [2, 1]
    assert "PHOTO_ROW_INFERRED" in {issue["issue_type"] for issue in issues}
    xlsm_sheets, xlsm_records, _ = app.parse_source_file(ROOT / "tests" / "fixtures" / "excel" / "宏格式兼容-无宏.xlsm")
    assert len(xlsm_sheets) == 2 and len(xlsm_records) == 2
    for csv_name in ("日期异常-UTF8.csv", "日期异常-GBK.csv"):
        _, csv_records, csv_issues = app.parse_source_file(ROOT / "tests" / "fixtures" / "excel" / csv_name)
        assert len(csv_records) == 2
        assert "DATE_PARSE" in {issue["issue_type"] for issue in csv_issues}

    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    preview, _ = api_test.request(
        "/api/imports/preview", method="POST",
        multipart_files=[("file", fixture.name, fixture.read_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")],
        cookie=admin_cookie, csrf=admin_csrf,
    )
    assert preview["included_sheets"] == ["标准多照片"]
    assert len(preview["preview_rows"]) == 2
    assert all(group.get("severity") in {"error", "warning", "info"} for group in preview["issue_groups"])
    assert all(group.get("action") for group in preview["issue_groups"])
    assert [row["image_count"] for row in preview["preview_rows"]] == [2, 1]
    assert all(image["url"].startswith("/api/imports/preview-images/") for row in preview["preview_rows"] for image in row["images"])
    image_bytes, image_type = download(preview["preview_rows"][0]["images"][0]["url"], admin_cookie)
    assert image_type == "image/jpeg" and image_bytes[:2] == b"\xff\xd8"
    guest_cookie, _ = api_test.session_guest()
    api_test.request(preview["preview_rows"][0]["images"][0]["url"], cookie=guest_cookie, expected=403)

    report_bytes, report_type = download(f"/api/imports/{preview['preview_token']}/report", admin_cookie)
    assert "spreadsheetml" in report_type
    report_book = app.openpyxl.load_workbook(io.BytesIO(report_bytes), data_only=True)
    assert report_book.sheetnames == ["检查概览", "字段映射", "问题明细", "预览记录", "异常处理"]
    api_test.request(f"/api/imports/{preview['preview_token']}/report", cookie=guest_cookie, expected=403)
    corrupt_preview, _ = api_test.request(
        "/api/imports/preview", method="POST",
        multipart_files=[("file", "损坏文件.xlsx", b"PK\x03\x04not-a-valid-zip", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")],
        cookie=admin_cookie, csrf=admin_csrf, expected=400,
    )
    assert "压缩结构损坏" in corrupt_preview["error"]

    effective_mapping = {sheet["sheet"]: sheet["mapping"] for sheet in preview["sheets"] if sheet.get("mapping")}
    manual_preview, _ = api_test.request(
        "/api/imports/preview", method="POST",
        multipart_files=[("file", fixture.name, fixture.read_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")],
        multipart_fields={"mapping_override": json.dumps(effective_mapping, ensure_ascii=False)},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    assert not manual_preview["suggested_mapping"]
    ambiguous_assignments = {
        str(image["id"]): "缺失照片"
        for row in manual_preview["preview_rows"] for image in row["images"] if image.get("ambiguous")
    }
    correction, _ = api_test.request(
        f"/api/imports/{manual_preview['preview_token']}/corrections", method="PUT",
        payload={"preview_revision": manual_preview["preview_revision"], "included_sheets": ["标准多照片"], "decisions": {}, "corrections": {}, "photo_assignments": ambiguous_assignments},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    assert correction["unresolved_count"] == 0, correction
    tampered = {key: dict(value) for key, value in effective_mapping.items()}
    tampered["标准多照片"]["description"] = 7
    api_test.request(
        "/api/imports/commit", method="POST",
        payload={"preview_token": manual_preview["preview_token"], "preview_revision": correction["preview_revision"], "package_type_id": 1, "mapping_override": tampered, "included_sheets": ["标准多照片"]},
        cookie=admin_cookie, csrf=admin_csrf, expected=400,
    )
    rejected_package, _ = api_test.request(
        "/api/imports/commit", method="POST",
        payload={
            "preview_token": manual_preview["preview_token"],
            "preview_revision": correction["preview_revision"],
            "package_type_id": 1,
            "package_type_name": "导入页临时包案",
            "mapping_override": effective_mapping,
            "included_sheets": ["标准多照片"],
        },
        cookie=admin_cookie, csrf=admin_csrf, expected=400,
    )
    assert "系统管理" in rejected_package["error"]
    committed, _ = api_test.request(
        "/api/imports/commit", method="POST",
        payload={"preview_token": manual_preview["preview_token"], "preview_revision": correction["preview_revision"], "package_type_id": 1, "mapping_override": effective_mapping, "included_sheets": ["标准多照片"]},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    assert committed["inserted"] == 2
    with app.db() as conn:
        attachment_count = int(conn.execute("SELECT COUNT(*) FROM attachments WHERE defect_id IN (SELECT id FROM defects WHERE batch_id = ?)", (committed["batch_id"],)).fetchone()[0])
    assert attachment_count == 3
    repeated_preview, _ = api_test.request(
        "/api/imports/preview", method="POST",
        multipart_files=[("file", fixture.name, fixture.read_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")],
        cookie=admin_cookie, csrf=admin_csrf,
    )
    assert "标准多照片" in repeated_preview["suggested_mapping"]

    corrected_sample = TEST_ROOT / "缺失汇总-W23-修正版.xlsx"
    sample_book = app.openpyxl.load_workbook(ROOT / "缺失汇总-W23.xlsx")
    sample_book.properties.subject = "0.3.9异常修正回归"
    sample_book.save(corrected_sample)
    correction_preview, _ = api_test.request(
        "/api/imports/preview", method="POST",
        multipart_files=[("file", corrected_sample.name, corrected_sample.read_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")],
        cookie=admin_cookie, csrf=admin_csrf,
    )
    assert len(correction_preview["invalid_rows"]) == 1
    invalid_key = correction_preview["invalid_rows"][0]["record_key"]
    corrected, _ = api_test.request(
        f"/api/imports/{correction_preview['preview_token']}/corrections", method="PUT",
        payload={
            "preview_revision": correction_preview["preview_revision"],
            "included_sheets": correction_preview["included_sheets"],
            "decisions": {invalid_key: "include"},
            "corrections": {invalid_key: {"description": "网页补充的问题描述"}},
            "photo_assignments": {},
        }, cookie=admin_cookie, csrf=admin_csrf,
    )
    assert corrected["unresolved_count"] == 0
    corrected_commit, _ = api_test.request(
        "/api/imports/commit", method="POST",
        payload={
            "preview_token": correction_preview["preview_token"],
            "preview_revision": corrected["preview_revision"],
            "package_type_id": 1,
            "included_sheets": correction_preview["included_sheets"],
            "duplicate_decisions": {},
        }, cookie=admin_cookie, csrf=admin_csrf,
    )
    assert corrected_commit["inserted"] == 1 and corrected_commit["skipped_duplicates"] == 2


def run_phase_a_tests() -> None:
    """验证方案A、多图导入和跨电脑附件路径。"""
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    building, _ = api_test.request(
        "/api/admin/dictionaries", method="POST",
        payload={"category": "building", "value": "CUB-A", "sort_order": 1},
        cookie=admin_cookie, csrf=admin_csrf, expected=201,
    )
    api_test.request(
        "/api/admin/dictionaries", method="POST",
        payload={"category": "problem_template", "value": "喷淋末端缺少标识"},
        cookie=admin_cookie, csrf=admin_csrf, expected=201,
    )
    dictionaries, _ = api_test.request("/api/dictionaries", cookie=admin_cookie)
    assert any(item["value"] == "CUB-A" for item in dictionaries["items"]["building"])
    api_test.request(
        f"/api/admin/dictionaries/{building['item']['id']}", method="PUT",
        payload={"category": "building", "value": "CUB-A1", "active": True, "sort_order": 2},
        cookie=admin_cookie, csrf=admin_csrf,
    )

    draft = {"building": "CUB-A1", "floor": "2F", "description": "尚未提交的草稿"}
    api_test.request(
        "/api/quick-entry/preferences", method="PUT", payload={"draft": draft},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    preferences, _ = api_test.request("/api/quick-entry/preferences", cookie=admin_cookie)
    assert preferences["quick_draft"]["description"] == draft["description"]

    quick_fields = {
        "package_type_id": "1", "building": "CUB-A1", "floor": "2F",
        "position": "A轴", "system_name": "喷淋", "description": "同一条快速录入含两张照片",
        "defect_level": "B", "responsible_unit": "消防施工组",
        "responsible_user_id": "", "due_date": "2026-07-20",
    }
    created, _ = api_test.request(
        "/api/quick-entry", method="POST",
        multipart_files=[
            ("photos", "现场-1.png", PNG, "image/png"),
            ("photos", "现场-2.png", PNG, "image/png"),
        ],
        multipart_fields=quick_fields, cookie=admin_cookie, csrf=admin_csrf, expected=201,
    )
    assert created["photo_count"] == 2
    detail, _ = api_test.request(f"/api/defects/{created['id']}", cookie=admin_cookie)
    assert len(detail["attachments"]) == 2
    with app.db() as conn:
        paths = [row[0] for row in conn.execute("SELECT file_path FROM attachments WHERE defect_id = ?", (created["id"],))]
    assert all(not Path(path).is_absolute() and app.resolve_stored_path(path).is_file() for path in paths)
    preferences, _ = api_test.request("/api/quick-entry/preferences", cookie=admin_cookie)
    assert preferences["quick_draft"] == {}
    assert preferences["quick_recent"]["building"] == "CUB-A1"

    image_source = TEST_ROOT / "excel-photo.png"
    image_source.write_bytes(PNG)
    workbook_path = TEST_ROOT / "同格多图.xlsx"
    workbook = app.openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "多图测试"
    sheet.append([field["label"] for field in app.STANDARD_FIELDS])
    values = [""] * len(app.STANDARD_FIELDS)
    values[0] = "A-MULTI-1"
    values[3] = "FAB-M"
    values[4] = "1F"
    values[6] = "消防报警"
    values[7] = "Excel 一个照片格包含两张照片"
    values[8] = "B"
    sheet.append(values)
    from openpyxl.drawing.image import Image as ExcelImage
    sheet.add_image(ExcelImage(str(image_source)), "J2")
    sheet.add_image(ExcelImage(str(image_source)), "J2")
    workbook.save(workbook_path)
    _, records, _ = app.parse_source_file(workbook_path)
    assert len(records) == 1 and len(records[0]["images"]) == 2
    with app.db() as conn:
        admin_id = int(conn.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0])
    token = app.uuid.uuid4().hex
    app.write_staged(token, {
        "path": str(workbook_path), "file_name": workbook_path.name,
        "file_sha256": app.sha256_file(workbook_path),
        "previewed_by_user_id": admin_id, "guessed_package_type_id": 1,
    })
    result = app.commit_import({"preview_token": token, "package_type_id": 1}, {"id": admin_id})
    assert result["inserted"] == 1
    with app.db() as conn:
        imported_id = int(conn.execute("SELECT id FROM defects WHERE description = ?", (values[7],)).fetchone()[0])
        imported_photos = conn.execute("SELECT file_path FROM attachments WHERE defect_id = ?", (imported_id,)).fetchall()
    assert len(imported_photos) == 2
    assert all(app.resolve_stored_path(row[0]).is_file() for row in imported_photos)


def run_v26_tests() -> None:
    """验证关闭保护、重开、严格流程、多图和导出安全。"""
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    reviewer_cookie, reviewer_csrf = api_test.session_login("reviewer", "Reviewer123")
    engineer_cookie, engineer_csrf = api_test.session_login("engineer", "Engineer123")
    closed, _ = api_test.request("/api/defects/1", cookie=admin_cookie)
    assert closed["item"]["normalized_status"] == "已关闭"
    item = closed["item"]
    edit_payload = {key: item.get(key) or "" for key in app.DEFECT_MUTABLE_FIELDS}
    edit_payload.update({
        "package_type_id": item.get("package_type_id") or "",
        "responsible_user_id": item.get("responsible_user_id") or "",
    })
    api_test.request(
        "/api/defects/1", method="PUT", payload=edit_payload,
        cookie=admin_cookie, csrf=admin_csrf, expected=400,
    )
    attachment_id = int(closed["attachments"][0]["id"])
    api_test.request(
        f"/api/attachments/{attachment_id}", method="DELETE",
        cookie=admin_cookie, csrf=admin_csrf, expected=400,
    )
    api_test.request(
        "/api/defects/1/transitions", method="POST",
        payload={"action": "reopen", "note": ""},
        cookie=admin_cookie, csrf=admin_csrf, expected=400,
    )
    api_test.request(
        "/api/defects/1/transitions", method="POST",
        payload={"action": "reopen", "note": "复查后发现需要返工"},
        cookie=reviewer_cookie, csrf=reviewer_csrf, expected=403,
    )
    reopened, _ = api_test.request(
        "/api/defects/1/transitions", method="POST",
        payload={"action": "reopen", "note": "复查后发现需要返工"},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    assert reopened["item"]["normalized_status"] == "整改中"
    api_test.request(
        "/api/defects/1", method="PUT", payload=edit_payload,
        cookie=admin_cookie, csrf=admin_csrf,
    )
    api_test.request(
        "/api/defects/1/transitions", method="POST",
        payload={"action": "submit_review", "note": "返工完成"},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    api_test.request(
        "/api/defects/1/transitions", method="POST",
        payload={"action": "approve", "note": "复查通过"},
        cookie=reviewer_cookie, csrf=reviewer_csrf,
    )

    package_id = create_package(admin_cookie, admin_csrf, "v2.6测试包")
    new_id = create_defect(admin_cookie, admin_csrf, package_id, "严格流程测试")
    api_test.request(
        f"/api/defects/{new_id}/transitions", method="POST",
        payload={"action": "submit_review", "note": "不允许跳级"},
        cookie=admin_cookie, csrf=admin_csrf, expected=403,
    )
    uploaded, _ = api_test.request(
        f"/api/defects/{new_id}/attachments", method="POST",
        multipart_files=[
            ("files", "整改-1.png", PNG, "image/png"),
            ("files", "整改-2.png", PNG, "image/png"),
        ],
        multipart_fields={"photo_type": "整改照片"},
        cookie=engineer_cookie, csrf=engineer_csrf, expected=201,
    )
    assert uploaded["count"] == 2 and len(uploaded["ids"]) == 2

    formula_id = create_defect(admin_cookie, admin_csrf, package_id, '=HYPERLINK("http://example.invalid","x")')
    assert formula_id > 0
    export_path = app.make_export({})
    workbook = app.openpyxl.load_workbook(export_path, data_only=False)
    exported_values = [cell.value for sheet in workbook.worksheets for row in sheet.iter_rows() for cell in row]
    assert '\'=HYPERLINK("http://example.invalid","x")' in exported_values
    detail_sheet = workbook["缺失明细"]
    export_headers = [cell.value for cell in detail_sheet[1]]
    assert "关闭方式" in export_headers and "登录账号" in export_headers
    method_col = export_headers.index("关闭方式") + 1
    username_col = export_headers.index("登录账号") + 1
    export_rows = list(detail_sheet.iter_rows(min_row=2, values_only=True))
    assert any(row[method_col - 1] == "无照片例外结案" and row[username_col - 1] == "engineer" for row in export_rows)

    assert app.try_resolve_stored_path("../outside.txt") is None
    html = (app.RESOURCE_STATIC_DIR / "index.html").read_text(encoding="utf-8")
    # 前端按职责分目录；测试按页面实际加载顺序组合，避免分文件后漏检。
    javascript = "\n".join((app.RESOURCE_STATIC_DIR / name).read_text(encoding="utf-8") for name in (
        "features/dashboard.js", "features/import-preview.js", "app.js",
    ))
    styles = "\n".join((app.RESOURCE_STATIC_DIR / name).read_text(encoding="utf-8") for name in (
        "styles.css", "styles/layout.css", "styles/components.css", "styles/pages.css",
    ))
    purple_theme = (app.RESOURCE_STATIC_DIR / "theme-purple-enterprise.css").read_text(encoding="utf-8")
    assert '/static/theme-industrial.css' not in html
    assert not (app.RESOURCE_STATIC_DIR / "theme-industrial.css").exists()
    assert '/static/theme-purple-enterprise.css' in html
    assert 'theme-purple-enterprise' in html
    assert html.count('src="/static/app-icon.svg"') == 2
    assert 'rel="icon" type="image/svg+xml" href="/static/app-icon.svg"' in html
    assert (app.RESOURCE_STATIC_DIR / "app-icon.svg").is_file()
    assert (app.RESOURCE_STATIC_DIR / "app-icon-128.png").is_file()
    assert 'class="skip-link" href="#workspaceMain"' in html
    assert 'id="workspaceMain" tabindex="-1"' in html
    assert styles.count("{") == styles.count("}")
    assert purple_theme.count("{") == purple_theme.count("}")
    assert "--nav: #0b222b" in styles and ".nav-item.active" in styles
    assert "--brand-purple: #74428a" in purple_theme and ".theme-purple-enterprise" in purple_theme
    assert 'id="adminNav"' in html and html.count('<button class="nav-item') == 7
    assert 'id="toolsNav"' in html and 'id="exchangeNav"' not in html and 'id="adminConsoleBtn"' not in html
    assert 'id="exportExcel"' in html and 'id="exportPhotos"' in html
    assert 'id="exportITReview"' in html and 'id="toolProgramPath"' in html and 'id="toolDataLocation"' in html
    assert html.count("admin-only hidden") >= 4
    assert 'id="newUserRole"' in html and '<option value="guest">游客</option>' not in html
    assert 'id="authModeSwitch"' in html and 'data-auth-mode="guest"' in html
    assert 'function setAuthMode(mode)' in javascript
    assert 'api("/api/auth/guest"' in javascript
    assert '"直接查看"' in javascript
    assert '无需账号和密码，不可修改或导出数据。' in javascript
    assert '>游客查看</button>' in html
    assert '<th>问题描述</th>' in html and '<th>缺失描述</th>' not in html
    assert '<th>计划完成日期</th>' in html
    assert '游客登录' not in html
    assert 'api("/api/admin/users")' in javascript
    assert 'reviews: ["admin", "engineer"]' in javascript
    assert 'guest: "游客"' in javascript
    assert "prefers-reduced-motion" in styles
    assert 'id="reviewPrevPage"' in html and 'id="reviewNextPage"' in html
    assert 'id="openCommandPalette"' not in html and 'id="commandDialog"' not in html
    assert 'function availableCommands()' not in javascript
    assert 'id="savedDefectView"' not in html and 'id="savedViewDialog"' not in html
    assert 'id="statusDonut"' not in html and 'permission-panel' not in html
    assert 'id="newPackageName"' not in html
    assert 'id="runFullSystemCheck"' in html and 'function runFullSystemCheck()' in javascript
    assert 'class="surface table-surface disclosure-surface"' in html
    assert 'id="photoFile" type="file" accept=".jpg,.jpeg,.png,.webp" multiple' in html
    assert "不用查找目录" not in html and "掌握缺失分布" not in javascript


def run_efficiency_tests() -> None:
    """验证旧版个人视图数据兼容、期限配置权限和服务端清洗。"""
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    engineer_cookie, engineer_csrf = api_test.session_login("engineer", "Engineer123")
    empty, _ = api_test.request("/api/defect-views", cookie=admin_cookie)
    assert empty["items"] == []
    saved, _ = api_test.request(
        "/api/defect-views", method="PUT",
        payload={"items": [
            {"name": "A级未关闭", "filters": {"quick_filter": "A", "record_state": "active", "page_size": 50}},
            {"name": "逾期", "filters": {"quick_filter": "overdue", "status": "非法状态", "keyword": "喷淋"}},
        ]},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    assert len(saved["items"]) == 2
    assert saved["items"][1]["filters"]["status"] == ""
    engineer_views, _ = api_test.request("/api/defect-views", cookie=engineer_cookie)
    assert engineer_views["items"] == []
    guest_cookie, _ = api_test.session_guest()
    api_test.request("/api/defect-views", expected=403, cookie=guest_cookie)

    defaults, _ = api_test.request("/api/efficiency-settings", cookie=engineer_cookie)
    assert defaults["due_days"] == {"A": 3, "B": 7, "C": 14}
    api_test.request(
        "/api/efficiency-settings", method="PUT",
        payload={"due_days": {"A": 2, "B": 5, "C": 10}},
        cookie=engineer_cookie, csrf=engineer_csrf, expected=403,
    )
    configured, _ = api_test.request(
        "/api/efficiency-settings", method="PUT",
        payload={"due_days": {"A": 2, "B": 5, "C": 10}},
        cookie=admin_cookie, csrf=admin_csrf,
    )
    assert configured["due_days"] == {"A": 2, "B": 5, "C": 10}
    visible, _ = api_test.request("/api/efficiency-settings", cookie=engineer_cookie)
    assert visible == configured

def run_grid_edit_tests() -> None:
    """验证安全表格编辑的权限、原子提交、冲突保护和审计。"""
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    guest_cookie, _ = api_test.session_guest()
    package_id = create_package(admin_cookie, admin_csrf, "表格编辑测试包案")
    responsible_id = create_user(admin_cookie, admin_csrf, "grid_owner")
    first_id = create_defect(admin_cookie, admin_csrf, package_id, "表格编辑事务测试一")
    second_id = create_defect(admin_cookie, admin_csrf, package_id, "表格编辑事务测试二")

    first, _ = api_test.request(f"/api/defects/{first_id}", cookie=admin_cookie)
    second, _ = api_test.request(f"/api/defects/{second_id}", cookie=admin_cookie)
    result, _ = api_test.request(
        "/api/defects/grid-update",
        method="POST",
        payload={"changes": [
            {
                "id": first_id,
                "expected_updated_at": first["item"]["updated_at"],
                "fields": {
                    "building": "GRID-A",
                    "floor": "3F",
                    "position": "东侧阀组间",
                    "defect_level": "A",
                    "responsible_user_id": str(responsible_id),
                    "due_date": "2026-08-01",
                },
            },
            {
                "id": second_id,
                "expected_updated_at": second["item"]["updated_at"],
                "fields": {"system_name": "气体灭火", "responsible_unit": "设施部"},
            },
        ]},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert result["updated"] == 2 and result["requested"] == 2
    first_after, _ = api_test.request(f"/api/defects/{first_id}", cookie=admin_cookie)
    second_after, _ = api_test.request(f"/api/defects/{second_id}", cookie=admin_cookie)
    assert first_after["item"]["building"] == "GRID-A"
    assert first_after["item"]["responsible_user_id"] == responsible_id
    assert second_after["item"]["system_name"] == "气体灭火"
    assert any(item["event_type"] == "表格编辑" for item in first_after["events"])

    api_test.request(
        "/api/defects/grid-update",
        method="POST",
        payload={"changes": [{
            "id": first_id,
            "expected_updated_at": first_after["item"]["updated_at"],
            "fields": {"building": "不得写入"},
        }]},
        cookie=guest_cookie,
        expected=403,
    )

    # 第二条校验失败时，第一条也不得写入。
    api_test.request(
        "/api/defects/grid-update",
        method="POST",
        payload={"changes": [
            {
                "id": first_id,
                "expected_updated_at": first_after["item"]["updated_at"],
                "fields": {"building": "ROLLBACK-A"},
            },
            {
                "id": second_id,
                "expected_updated_at": second_after["item"]["updated_at"],
                "fields": {"defect_level": "D"},
            },
        ]},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=400,
    )
    rollback_first, _ = api_test.request(f"/api/defects/{first_id}", cookie=admin_cookie)
    assert rollback_first["item"]["building"] == "GRID-A"

    # 其他操作更新了第二条后，使用旧版本号提交必须整批冲突。
    api_test.request(
        "/api/defects/bulk-update",
        method="POST",
        payload={"ids": [second_id], "responsible_unit": "并发更新单位"},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    api_test.request(
        "/api/defects/grid-update",
        method="POST",
        payload={"changes": [
            {
                "id": first_id,
                "expected_updated_at": rollback_first["item"]["updated_at"],
                "fields": {"building": "CONFLICT-A"},
            },
            {
                "id": second_id,
                "expected_updated_at": second_after["item"]["updated_at"],
                "fields": {"floor": "9F"},
            },
        ]},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=409,
    )
    conflict_first, _ = api_test.request(f"/api/defects/{first_id}", cookie=admin_cookie)
    conflict_second, _ = api_test.request(f"/api/defects/{second_id}", cookie=admin_cookie)
    assert conflict_first["item"]["building"] == "GRID-A"
    assert conflict_second["item"]["floor"] == "1F"

    html = (app.RESOURCE_STATIC_DIR / "index.html").read_text(encoding="utf-8")
    grid_js = (app.RESOURCE_STATIC_DIR / "grid-edit.js").read_text(encoding="utf-8")
    assert 'id="startGridEdit"' in html and '/static/grid-edit.js' in html
    assert 'id="gridChangeDialog"' in html and 'id="gridEditBar"' in html
    assert 'api("/api/defects/grid-update"' in grid_js
    assert '问题描述（只读）' in grid_js


def run_quick_duplicate_tests() -> None:
    """验证快速录入重复检查只提示、保守匹配且不产生新记录。"""
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    guest_cookie, guest_csrf = api_test.session_guest()
    package_id = create_package(admin_cookie, admin_csrf, "重复检查测试包案")
    description = "消防泵控制柜前杂物堆放未及时清理"
    create_payload = {
        "serial_no": "",
        "inspection_date": app.date.today().isoformat(),
        "inspector": "重复检查测试",
        "package_type_id": str(package_id),
        "building": "FAB-DUP",
        "floor": "1F",
        "position": "消防泵房",
        "system_name": "消防电气",
        "defect_level": "B",
        "description": description,
        "measure": "",
        "responsible_user_id": "",
        "responsible_unit": "消防维保",
        "due_date": "",
        "completion_time": "",
    }
    created, _ = api_test.request(
        "/api/defects",
        method="POST",
        payload=create_payload,
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=201,
    )
    check_payload = {
        key: create_payload[key]
        for key in (
            "package_type_id", "building", "floor", "position", "system_name",
            "description", "defect_level", "responsible_unit", "responsible_user_id", "due_date",
        )
    }
    exact, _ = api_test.request(
        "/api/quick-entry/duplicate-check",
        method="POST",
        payload=check_payload,
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert exact["has_duplicates"] is True
    assert exact["items"][0]["id"] == created["id"]
    assert exact["items"][0]["match_type"] == "exact"
    assert exact["items"][0]["score"] == 100

    similar_payload = {**check_payload, "description": "消防泵控制柜前杂物堆放未清理"}
    similar, _ = api_test.request(
        "/api/quick-entry/duplicate-check",
        method="POST",
        payload=similar_payload,
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert any(item["id"] == created["id"] and item["match_type"] == "similar" for item in similar["items"])

    different_location = {
        **check_payload,
        "building": "FAB-OTHER",
        "floor": "9F",
        "position": "屋面水箱间",
        "system_name": "消防给水",
    }
    unrelated, _ = api_test.request(
        "/api/quick-entry/duplicate-check",
        method="POST",
        payload=different_location,
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert not any(item["id"] == created["id"] for item in unrelated["items"])

    api_test.request(
        "/api/quick-entry/duplicate-check",
        method="POST",
        payload=check_payload,
        cookie=guest_cookie,
        csrf=guest_csrf,
        expected=403,
    )
    api_test.request(
        "/api/quick-entry/duplicate-check",
        method="POST",
        payload={**check_payload, "description": "问" * 4001},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=400,
    )
    with app.db() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM defects WHERE description = ?",
            (description,),
        ).fetchone()[0]
    assert count == 1

def run_dashboard_0_4_3_tests() -> None:
    """验证厂建阶段总览口径、自适应趋势和未关闭下钻。"""
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    stats, _ = api_test.request("/api/stats?trend_window=auto", cookie=admin_cookie)
    # 0.6.2起总览范围统一为全部/本周；默认全部保留原有全量统计口径。
    assert stats["scope"]["key"] == "all"
    assert stats["scope"]["label"] == "全部记录"
    assert stats["verified_closed"] <= stats["completed"] <= stats["total"]
    assert stats["unverified_closed"] == stats["completed"] - stats["verified_closed"]
    assert stats["closure_rate"] == round(stats["verified_closed"] / stats["total"] * 100, 1)
    assert stats["submitted"] <= stats["total"]
    assert stats["trend"]["resolved_window"] in {"actual_weeks", "3m"}
    assert stats["trend"]["granularity"] in {"week", "month"}
    assert all({"created", "closed", "net_change"} <= set(item) for item in stats["trend"]["items"])
    assert all({"label", "open", "overdue"} <= set(item) for item in stats["by_building_operational"])
    assert all(item["overdue"] <= item["open"] for item in stats["by_system_operational"])

    # 管理员强制关闭属于审计例外，不得混入“复查通过结案”。
    forced_id = create_defect(admin_cookie, admin_csrf, 1, "强制关闭不计入结案率")
    api_test.request(
        f"/api/defects/{forced_id}/transitions",
        method="POST",
        payload={"action": "force_close", "note": "仅验证结案统计边界"},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    after_force, _ = api_test.request("/api/stats?trend_window=6m", cookie=admin_cookie)
    assert after_force["total"] == stats["total"] + 1
    assert after_force["completed"] == stats["completed"] + 1
    assert after_force["verified_closed"] == stats["verified_closed"]
    assert after_force["unverified_closed"] == stats["unverified_closed"] + 1
    assert len(after_force["trend"]["items"]) == 6
    stats = after_force

    open_rows, _ = api_test.request("/api/defects?page=1&page_size=200&open=1", cookie=admin_cookie)
    assert all(item["normalized_status"] != "已关闭" for item in open_rows["items"])
    assert open_rows["total"] == stats["open"]

    weekly = app.build_dashboard_trend(
        [
            {"id": 1, "inspection_date": "2026-07-01", "created_at": ""},
            {"id": 2, "inspection_date": "2026-07-15", "created_at": ""},
        ],
        {},
        "auto",
    )
    assert weekly["granularity"] == "week"
    assert 1 <= len(weekly["items"]) <= 8
    monthly = app.build_dashboard_trend(
        [
            {"id": 1, "inspection_date": "2026-01-01", "created_at": ""},
            {"id": 2, "inspection_date": "2026-07-15", "created_at": ""},
        ],
        {2: app.date(2026, 7, 16)},
        "auto",
    )
    assert monthly["resolved_window"] == "3m" and len(monthly["items"]) == 3
    six_months = app.build_dashboard_trend(
        [{"id": 1, "inspection_date": "2026-07-15", "created_at": ""}],
        {},
        "6m",
    )
    assert six_months["resolved_window"] == "6m" and len(six_months["items"]) == 6

def run_account_security_tests() -> None:
    """验证本人改密、游客隔离、其他会话失效和审计记录。"""
    first_cookie, first_csrf = api_test.session_login("engineer", "Engineer123")
    second_cookie, _ = api_test.session_login("engineer", "Engineer123")
    guest_cookie, guest_csrf = api_test.session_guest()
    api_test.request(
        "/api/auth/change-password",
        method="POST",
        payload={"current_password": "Engineer123", "new_password": "Engineer98765"},
        cookie=guest_cookie,
        csrf=guest_csrf,
        expected=403,
    )
    api_test.request(
        "/api/auth/change-password",
        method="POST",
        payload={"current_password": "Wrong12345", "new_password": "Engineer98765"},
        cookie=first_cookie,
        csrf=first_csrf,
        expected=400,
    )
    changed, _ = api_test.request(
        "/api/auth/change-password",
        method="POST",
        payload={"current_password": "Engineer123", "new_password": "Engineer98765"},
        cookie=first_cookie,
        csrf=first_csrf,
    )
    assert changed["ok"] is True and changed["revoked_sessions"] >= 1
    api_test.request("/api/auth/me", cookie=second_cookie, expected=401)
    api_test.request(
        "/api/auth/login",
        method="POST",
        payload={"username": "engineer", "password": "Engineer123", "login_mode": "account"},
        expected=401,
    )
    api_test.session_login("engineer", "Engineer98765")
    restored, _ = api_test.request(
        "/api/auth/change-password",
        method="POST",
        payload={"current_password": "Engineer98765", "new_password": "Engineer123"},
        cookie=first_cookie,
        csrf=first_csrf,
    )
    assert restored["ok"] is True
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    logs, _ = api_test.request("/api/audit-logs?limit=500", cookie=admin_cookie)
    assert sum(item["action"] == "change_password" for item in logs["items"]) >= 2


def run_edit_prefill_data_tests() -> None:
    """验证完整编辑保留来源状态，并可读取和保存包商相关字段。"""
    admin_cookie, admin_csrf = api_test.session_login("admin", "Admin123456")
    packages, _ = api_test.request("/api/package-types", cookie=admin_cookie)
    package_id = int(packages["items"][0]["id"])
    payload = {
        "serial_no": "EDIT-001",
        "inspection_date": "2026-07-01",
        "inspector": "原巡检人",
        "package_type_id": str(package_id),
        "building": "FAB-EDIT",
        "floor": "2F",
        "position": "A轴测试点",
        "system_name": "消防报警",
        "defect_level": "A",
        "description": "编辑回填测试",
        "measure": "原改善措施",
        "responsible_user_id": "",
        "responsible_unit": "原责任单位",
        "contractor_name": "原包商",
        "liaison_name": "原对接人",
        "rectifier_name": "原整改人",
        "suggestion": "原整改建议",
        "due_date": "2026-07-10",
        "completion_time": "",
    }
    created, _ = api_test.request(
        "/api/defects", method="POST", payload=payload,
        cookie=admin_cookie, csrf=admin_csrf, expected=201,
    )
    defect_id = int(created["id"])
    with app.db() as conn:
        conn.execute("UPDATE defects SET raw_status='包商原始状态' WHERE id=?", (defect_id,))
    before, _ = api_test.request(f"/api/defects/{defect_id}", cookie=admin_cookie)
    for key in ("contractor_name", "liaison_name", "rectifier_name", "suggestion"):
        assert before["item"][key] == payload[key]
    payload["description"] = "只修改问题描述"
    api_test.request(
        f"/api/defects/{defect_id}", method="PUT", payload=payload,
        cookie=admin_cookie, csrf=admin_csrf,
    )
    after, _ = api_test.request(f"/api/defects/{defect_id}", cookie=admin_cookie)
    assert after["item"]["description"] == "只修改问题描述"
    assert after["item"]["raw_status"] == "包商原始状态"
    for key in ("contractor_name", "liaison_name", "rectifier_name", "suggestion"):
        assert after["item"][key] == payload[key]

def main() -> None:
    app.BACKUP_DIR = TEST_ROOT / "backups"
    app.LOG_DIR = TEST_ROOT / "logs"
    app.init_db()
    app.collect_runtime_diagnostics(update_marker=True)
    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.AppHandler)
    api_test.BASE = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api_test.main()
        run_phase_tests()
        run_phase_3_5_tests()
        run_role_permission_tests()
        run_authentication_framework_api_tests()
        run_registration_tests()
        run_no_photo_exception_tests()
        run_disposition_traceability_tests()
        run_phase_7_tests()
        run_phase_8_tests()
        run_excel_evolution_tests()
        run_phase_a_tests()
        run_v26_tests()
        run_efficiency_tests()
        run_grid_edit_tests()
        run_quick_duplicate_tests()
        run_dashboard_0_4_3_tests()
        run_edit_prefill_data_tests()
        run_account_security_tests()
        print("PHASE_1_2_3_4_5_7_8_A_0_3_0_0_5_0_OK")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        shutil.rmtree(TEST_ROOT, ignore_errors=True)


if __name__ == "__main__":
    main()



