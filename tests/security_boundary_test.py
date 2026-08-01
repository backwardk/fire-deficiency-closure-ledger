from __future__ import annotations

from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app
from missing_summary.security import validate_password


def handler(headers: dict[str, str], client: str = "127.0.0.1") -> SimpleNamespace:
    return SimpleNamespace(
        headers=headers,
        client_address=(client, 52000),
        server=SimpleNamespace(server_port=8765),
    )


def rejected(headers: dict[str, str], client: str = "127.0.0.1") -> None:
    try:
        app.validate_api_request_source(handler(headers, client))
    except app.AppError as exc:
        assert exc.status == HTTPStatus.FORBIDDEN
    else:
        raise AssertionError("不安全的接口来源未被拒绝。")


def main() -> None:
    app.validate_api_request_source(
        handler(
            {
                "Host": "127.0.0.1:8765",
                "Origin": "http://127.0.0.1:8765",
                "Sec-Fetch-Site": "same-origin",
            }
        )
    )
    rejected({})
    rejected({"Host": "example.com:8765"})
    rejected({"Host": "127.0.0.1:8765", "Origin": "null"})
    rejected({"Host": "127.0.0.1:8765", "Sec-Fetch-Site": "cross-site"})
    rejected({"Host": "127.0.0.1:8765"}, client="192.168.1.10")
    try:
        validate_password("A1" + "x" * 255)
    except ValueError:
        pass
    else:
        raise AssertionError("超长密码未被拒绝。")
    print("SECURITY_BOUNDARY_OK")


if __name__ == "__main__":
    main()
