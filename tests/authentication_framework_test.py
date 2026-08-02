from __future__ import annotations

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from missing_summary.authentication import AUTHENTICATION, IDENTITY_FIELDS, OidcAuthenticationProvider


def main() -> None:
    status = AUTHENTICATION.enterprise_status()
    assert AUTHENTICATION.active_provider_id() == "local"
    assert status["provider"] == "oidc"
    assert status["enabled"] is False
    assert status["network_access"] is False
    assert status["identity_fields"] == list(IDENTITY_FIELDS)
    assert not status.get("issuer") and not status.get("client_id")

    calls: list[str] = []
    row = {"username": "engineer", "password_hash": "stored"}
    accepted = AUTHENTICATION.local.authenticate_account(
        "engineer", "password", lambda username: calls.append(username) or row,
        lambda password_hash, password: password_hash == "stored" and password == "password",
    )
    rejected = AUTHENTICATION.local.authenticate_account(
        "engineer", "incorrect", lambda username: row,
        lambda password_hash, password: False,
    )
    assert accepted is row and rejected is None and calls == ["engineer"]
    try:
        OidcAuthenticationProvider().begin_login()
    except RuntimeError as exc:
        assert "尚未配置" in str(exc)
    else:
        raise AssertionError("未配置的 OIDC 入口不得开始认证")
    print("AUTHENTICATION_FRAMEWORK_OK")


if __name__ == "__main__":
    main()
