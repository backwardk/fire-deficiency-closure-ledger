from __future__ import annotations

import importlib
import os
import socket
import sys
import tempfile
from pathlib import Path


def find_contiguous_ports(count: int = 11) -> int:
    """寻找一段可完整占用的连续端口，避免测试依赖固定机器状态。"""
    for start in range(21000, 59000 - count):
        sockets: list[socket.socket] = []
        try:
            for port in range(start, start + count):
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.bind(("127.0.0.1", port))
                sockets.append(sock)
            return start
        except OSError:
            pass
        finally:
            for sock in sockets:
                sock.close()
    raise RuntimeError("未找到可供测试的连续端口。")


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project_root))
    with tempfile.TemporaryDirectory(prefix="missing-summary-port-") as temp_dir:
        os.environ["MISSING_SUMMARY_DATA_DIR"] = str(Path(temp_dir) / "data")
        app = importlib.import_module("app")
        start_port = find_contiguous_ports()
        occupied: list[socket.socket] = []
        server = None
        try:
            for port in range(start_port, start_port + 11):
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.bind(("127.0.0.1", port))
                sock.listen(1)
                occupied.append(sock)
            server, selected_port = app.create_local_server(start_port, attempts=11)
            assert selected_port == int(server.server_port)
            assert selected_port not in range(start_port, start_port + 11)
            host, bound_port = server.server_address[:2]
            assert host == "127.0.0.1"
            assert bound_port == selected_port
            assert 1024 <= selected_port <= 65535
        finally:
            if server is not None:
                server.server_close()
            for sock in occupied:
                sock.close()
    print("PORT_AUTO_FALLBACK_OK")


if __name__ == "__main__":
    main()