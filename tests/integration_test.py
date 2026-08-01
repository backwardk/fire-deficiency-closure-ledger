from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path


# 本文件是接口用例库；由 full_function_test.py 启动隔离服务后调用，不能直接当作自启动测试。
BASE = "http://127.0.0.1:8876"
ROOT = Path(__file__).resolve().parents[1]


def request(
    path: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    cookie: str = "",
    csrf: str = "",
    multipart: tuple[str, bytes, str] | None = None,
    multipart_files: list[tuple[str, str, bytes, str]] | None = None,
    multipart_fields: dict[str, str] | None = None,
    multipart_field_name: str = "file",
    expected: int = 200,
) -> tuple[dict, dict[str, str]]:
    headers: dict[str, str] = {}
    data = None
    if cookie:
        headers["Cookie"] = cookie
    if csrf:
        headers["X-CSRF-Token"] = csrf
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if multipart or multipart_files:
        files = list(multipart_files or [])
        if multipart:
            filename, content, field_type = multipart
            files.insert(0, (multipart_field_name, filename, content, field_type))
        boundary = f"----Codex{uuid.uuid4().hex}"
        chunks = []
        for field_name, filename, content, field_type in files:
            chunks.extend([
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("utf-8"),
                f"Content-Type: {field_type}\r\n\r\n".encode(),
                content,
                b"\r\n",
            ])
        fields = dict(multipart_fields or {})
        if multipart and field_type.startswith("image/") and multipart_field_name == "file":
            fields.setdefault("photo_type", "整改照片")
        for key, value in fields.items():
            chunks.extend(
                [
                    f"--{boundary}\r\n".encode(),
                    f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode("utf-8"),
                    str(value).encode("utf-8"),
                    b"\r\n",
                ]
            )
        chunks.append(f"--{boundary}--\r\n".encode())
        data = b"".join(chunks)
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            status = response.status
            body = response.read()
            response_headers = dict(response.headers.items())
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read()
        response_headers = dict(exc.headers.items())
    parsed = json.loads(body.decode("utf-8")) if body else {}
    if status != expected:
        raise AssertionError(f"{method} {path}: expected {expected}, got {status}: {parsed}")
    return parsed, response_headers


def session_login(username: str, password: str, login_mode: str = "account") -> tuple[str, str]:
    result, headers = request(
        "/api/auth/login",
        method="POST",
        payload={"username": username, "password": password, "login_mode": login_mode},
    )
    cookie = headers["Set-Cookie"].split(";", 1)[0]
    return cookie, result["csrf_token"]


def session_guest() -> tuple[str, str]:
    result, headers = request("/api/auth/guest", method="POST", payload={})
    assert result["user"]["role"] == "guest"
    assert result["user"]["anonymous"] is True
    cookie = headers["Set-Cookie"].split(";", 1)[0]
    return cookie, result["csrf_token"]


def main() -> None:
    meta, _ = request("/api/meta")
    assert meta["setup_required"] is True
    request("/api/auth/guest", method="POST", payload={}, expected=409)
    request(
        "/api/setup",
        method="POST",
        payload={"username": "admin", "display_name": "测试管理员", "password": "Admin123456"},
        expected=201,
    )
    admin_cookie, admin_csrf = session_login("admin", "Admin123456")

    for user in [
        {"username": "engineer", "display_name": "整改工程师", "password": "Engineer123", "role": "engineer"},
        {"username": "reviewer", "display_name": "复查工程师", "password": "Reviewer123", "role": "engineer"},
    ]:
        request(
            "/api/admin/users",
            method="POST",
            payload=user,
            cookie=admin_cookie,
            csrf=admin_csrf,
            expected=201,
        )

    users, _ = request("/api/admin/users", cookie=admin_cookie)
    engineer_id = next(item["id"] for item in users["items"] if item["username"] == "engineer")
    defect_payload = {
        "serial_no": "T-001",
        "inspection_date": "2026-06-29",
        "inspector": "测试管理员",
        "package_type_id": "1",
        "building": "FAB1",
        "floor": "B1F",
        "position": "63U轴",
        "system_name": "消防水",
        "defect_level": "A",
        "description": "测试缺少支架",
        "measure": "",
        "responsible_user_id": str(engineer_id),
        "responsible_unit": "消防施工组",
        "due_date": "2026-07-05",
        "completion_time": "",
    }
    created, _ = request(
        "/api/defects",
        method="POST",
        payload=defect_payload,
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=201,
    )
    defect_id = created["id"]

    defect_payload["measure"] = "增设符合规范的支架并复紧"
    request(
        f"/api/defects/{defect_id}",
        method="PUT",
        payload=defect_payload,
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    request(
        f"/api/defects/{defect_id}/attachments",
        method="POST",
        multipart=("rectified.png", png, "image/png"),
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=201,
    )
    request(
        f"/api/defects/{defect_id}/transitions",
        method="POST",
        payload={"action": "start", "note": ""},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    request(
        f"/api/defects/{defect_id}/transitions",
        method="POST",
        payload={"action": "submit_review", "note": "已完成整改"},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    # 单机版允许同一工程师在人工核对整改资料后完成复查；必须显式点击通过，且保留审核审计。
    approved, _ = request(
        f"/api/defects/{defect_id}/transitions",
        method="POST",
        payload={"action": "approve", "note": "现场复查通过"},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert approved["item"]["normalized_status"] == "已关闭"
    assert approved["item"]["reviewer_user_id"] is not None

    reviewer_cookie, reviewer_csrf = session_login("reviewer", "Reviewer123")
    detail, _ = request(f"/api/defects/{defect_id}", cookie=reviewer_cookie)
    assert detail["item"]["normalized_status"] == "已关闭"
    assert len(detail["events"]) >= 5
    assert any(event["event_type"] == "上传照片" for event in detail["events"])
    assert len(detail["attachments"]) == 1

    sample = (ROOT / "缺失汇总-W23.xlsx").read_bytes()
    preview, _ = request(
        "/api/imports/preview",
        method="POST",
        multipart=("缺失汇总-W23.xlsx", sample, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert preview["total_rows"] == 2
    assert {item["issue_type"] for item in preview["issues"]} == {"PHOTO_UNREADABLE", "REQUIRED_FIELD"}
    assert len(preview["invalid_rows"]) == 1
    invalid_key = preview["invalid_rows"][0]["record_key"]
    correction, _ = request(
        f"/api/imports/{preview['preview_token']}/corrections",
        method="PUT",
        payload={"preview_revision": preview["preview_revision"], "decisions": {invalid_key: "ignore"}, "corrections": {}, "photo_assignments": {}},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert correction["unresolved_count"] == 0
    committed, _ = request(
        "/api/imports/commit",
        method="POST",
        payload={"preview_token": preview["preview_token"], "preview_revision": correction["preview_revision"], "package_type_id": 1, "duplicate_decisions": {}},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert committed["inserted"] == 2

    duplicate, _ = request(
        "/api/imports/preview",
        method="POST",
        multipart=("缺失汇总-W23.xlsx", sample, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert duplicate["exact_duplicate"]["id"] == committed["batch_id"]
    request(
        "/api/imports/commit",
        method="POST",
        payload={"preview_token": duplicate["preview_token"], "preview_revision": duplicate["preview_revision"], "package_type_id": 1},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=400,
    )

    backup, _ = request(
        "/api/backups",
        method="POST",
        payload={},
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=201,
    )
    assert backup["name"].endswith(".zip")
    request("/api/defects", expected=401)
    request(
        "/api/defects",
        method="POST",
        payload=defect_payload,
        cookie=admin_cookie,
        expected=403,
    )
    extra = dict(defect_payload)
    extra["description"] = "恢复测试临时记录"
    request(
        "/api/defects",
        method="POST",
        payload=extra,
        cookie=admin_cookie,
        csrf=admin_csrf,
        expected=201,
    )
    restored, _ = request(
        f"/api/backups/{backup['name']}/restore",
        method="POST",
        payload={"confirmation": "恢复备份"},
        cookie=admin_cookie,
        csrf=admin_csrf,
    )
    assert restored["restart_required"] is True
    restored_cookie, _ = session_login("admin", "Admin123456")
    stats, _ = request("/api/stats", cookie=restored_cookie)
    assert stats["total"] == 3
    print(
        json.dumps(
            {
                "ok": True,
                "defect_id": defect_id,
                "workflow_status": detail["item"]["normalized_status"],
                "sample_inserted": committed["inserted"],
                "sample_issues": preview["issue_count"],
                "backup": backup["name"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        raise
