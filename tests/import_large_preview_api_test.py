from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-large-preview-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["NO_BROWSER"] = "1"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import app  # noqa: E402
import integration_test as api_test  # noqa: E402


def build_large_workbook(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "大表"
    sheet.append(["序号", "日期", "栋号", "系统", "问题描述"])
    for number in range(1, 502):
        sheet.append([number, "2026-07-25", "FAB2", "火灾报警", f"大表导入分页回归 {number}"])
    workbook.save(path)


def main() -> None:
    app.init_db()
    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.AppHandler)
    api_test.BASE = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api_test.request("/api/setup", method="POST", payload={"username": "admin", "display_name": "测试管理员", "password": "Admin123456"}, expected=201)
        cookie, csrf = api_test.session_login("admin", "Admin123456")
        source = TEST_ROOT / "500行分页回归.xlsx"
        build_large_workbook(source)
        preview, _ = api_test.request(
            "/api/imports/preview", method="POST",
            multipart=(source.name, source.read_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            cookie=cookie, csrf=csrf,
        )
        assert preview["total_rows"] == 501, preview
        assert len(preview["preview_rows"]) == 501, len(preview["preview_rows"])
        assert preview["preview_page"] == 1 and preview["preview_page_size"] == 100, preview
        assert preview["preview_rows"][100]["values"]["description"] == "大表导入分页回归 101", preview["preview_rows"][100]
        print("IMPORT_LARGE_PREVIEW_API_OK")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        shutil.rmtree(TEST_ROOT, ignore_errors=True)


if __name__ == "__main__":
    main()