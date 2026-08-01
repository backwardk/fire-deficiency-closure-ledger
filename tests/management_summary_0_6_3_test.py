from __future__ import annotations

# 0.6.3：管理摘要、原生趋势图和周度Review PPT回归。
import os
import shutil
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="missing-summary-management-summary-") as temp_name:
        temp = Path(temp_name)
        os.environ["MISSING_SUMMARY_DATA_DIR"] = str(temp / "data")
        os.environ["LOCALAPPDATA"] = str(temp / "local")
        os.environ["NO_BROWSER"] = "1"
        import app
        import integration_test as api

        app.ensure_dirs()
        app.init_db()
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.AppHandler)
        api.BASE = f"http://127.0.0.1:{server.server_address[1]}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            api.request("/api/setup", method="POST", payload={"username": "admin", "display_name": "测试管理员", "password": "Admin123456"}, expected=201)
            cookie, csrf = api.session_login("admin", "Admin123456")
            start = date.today() - timedelta(days=49)
            for index in range(8):
                day = start + timedelta(days=7 * index)
                api.request("/api/defects", method="POST", payload={
                    "serial_no": str(index + 1), "inspection_date": day.isoformat(), "inspector": "周报验收",
                    "package_type_id": "1", "building": "FAB2", "floor": "1F", "position": f"{index + 1}轴",
                    "system_name": "喷淋系统" if index < 6 else "报警系统", "defect_level": "A" if index in {4, 6} else "B",
                    "description": "喷头标识缺失，支吊架设置不规范，需要复核整改资料", "measure": "",
                    "responsible_user_id": "", "responsible_unit": "模拟包商", "due_date": (day - timedelta(days=1)).isoformat(), "completion_time": "",
                }, cookie=cookie, csrf=csrf, expected=201)
            stats, _ = api.request("/api/stats?trend_window=8w&dashboard_scope=all", cookie=cookie)
            summary = stats["management_summary"]
            support = stats["engineering_support"]
            assert summary["headline"] and summary["trend_note"]
            assert "本地核查" in support["mode"]
            assert isinstance(support["checks"], list)
            assert isinstance(support["similar_closed_cases"], list)
            assert len(summary["focus_items"]) <= 3
            assert len(summary["recommendations"]) <= 3
            assert "根因" not in summary["headline"]
            output = app.make_weekly_review_ppt({}, "8w", scope_info={"key": "all", "label": "全部记录"})
            assert output.is_file() and output.stat().st_size > 20_000
            presentation = app.Presentation(str(output))
            assert len(presentation.slides) == 4
            assert any(getattr(shape, "has_chart", False) for shape in presentation.slides[1].shapes)
            assert any(getattr(shape, "has_table", False) for shape in presentation.slides[3].shapes)
            qa_output = os.environ.get("PPT_QA_OUTPUT", "").strip()
            if qa_output:
                target = Path(qa_output)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(output, target)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    print("MANAGEMENT_SUMMARY_0_6_3_OK")


if __name__ == "__main__":
    main()
