from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from missing_summary.local_ai import (
    LocalAIError,
    clean_local_ai_config,
    local_ai_public_config,
    test_local_ai_connection,
    validate_private_ai_target,
)


class StubHandler(BaseHTTPRequestHandler):
    requests: list[dict] = []

    def do_POST(self) -> None:
        payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8"))
        self.__class__.requests.append({"payload": payload, "authorization": self.headers.get("Authorization")})
        response = {"choices": [{"message": {"content": "OK"}}]} if "messages" in payload else {"result": "OK"}
        body = json.dumps(response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    disabled = clean_local_ai_config({"adapter": "windows_pipe", "enabled": False})
    assert disabled["adapter"] == "windows_pipe"
    try:
        clean_local_ai_config({"adapter": "windows_pipe", "enabled": True})
        raise AssertionError("预留接入方式不应允许启用")
    except LocalAIError:
        pass
    try:
        validate_private_ai_target("https://8.8.8.8/v1/chat/completions")
        raise AssertionError("公网地址不应通过")
    except LocalAIError:
        pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    endpoint = f"http://127.0.0.1:{server.server_port}/ai"
    try:
        generic = clean_local_ai_config({
            "enabled": True,
            "adapter": "generic_json",
            "endpoint": endpoint,
            "auth_type": "none",
            "timeout_seconds": 3,
        })
        result = test_local_ai_connection(generic, app_version="0.5.8")
        assert result["ok"] and result["response_preview"] == "OK", result
        assert StubHandler.requests[-1]["payload"]["task"] == "connection_test"
        assert "description" not in StubHandler.requests[-1]["payload"]

        os.environ["MISSING_SUMMARY_LOCAL_AI_TEST_TOKEN"] = "sample-secret"
        openai = clean_local_ai_config({
            "enabled": True,
            "adapter": "openai_compatible",
            "endpoint": endpoint,
            "model": "company-local-model",
            "auth_type": "bearer",
            "token_env_var": "MISSING_SUMMARY_LOCAL_AI_TEST_TOKEN",
        })
        public = local_ai_public_config(openai)
        assert public["token_available"] is True
        assert "sample-secret" not in json.dumps(public, ensure_ascii=False)
        result = test_local_ai_connection(openai, app_version="0.5.8")
        assert result["ok"] and result["business_data_sent"] is False, result
        assert StubHandler.requests[-1]["authorization"] == "Bearer sample-secret"
        assert StubHandler.requests[-1]["payload"]["model"] == "company-local-model"
    finally:
        os.environ.pop("MISSING_SUMMARY_LOCAL_AI_TEST_TOKEN", None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
    print("LOCAL_AI_INTERFACE_OK")


if __name__ == "__main__":
    main()