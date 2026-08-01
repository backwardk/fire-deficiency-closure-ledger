from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="missing-summary-desktop-binding-") as tmp:
        temp = Path(tmp)
        local_app_data = temp / "LocalAppData"
        old_runtime = temp / "old-portable"
        old_data = old_runtime / "data"
        old_data.mkdir(parents=True)
        (old_data / "missing_summary.db").write_bytes(b"old-placeholder")
        legacy_binding = local_app_data / "消防缺失闭环台账" / ".deployment-location.json"
        legacy_binding.parent.mkdir(parents=True)
        legacy_binding.write_text(
            json.dumps(
                {
                    "data_directory": str(old_data),
                    "application_version": "0.2.12",
                    "created_at": "2026-07-01T00:00:00+08:00",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["LOCALAPPDATA"] = str(local_app_data)
        env["MISSING_SUMMARY_DESKTOP_MODE"] = "1"
        env["NO_BROWSER"] = "1"
        env["PYTHONUTF8"] = "1"
        env.pop("MISSING_SUMMARY_DATA_DIR", None)
        env.pop("MISSING_SUMMARY_INSTALLED_MODE", None)
        script = (
            "import json, app; "
            "app.validate_data_location_binding(); "
            "print(json.dumps({"
            "'desktop': app.DESKTOP_DISTRIBUTION, "
            "'runtime': str(app.RUNTIME_ROOT), "
            "'data': str(app.DATA_DIR), "
            "'binding': str(app.DEPLOYMENT_BINDING_PATH), "
            "'binding_exists': app.DEPLOYMENT_BINDING_PATH.is_file()"
            "}, ensure_ascii=False))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            env=env,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=30,
            check=True,
        )
        payload = json.loads(completed.stdout.strip().splitlines()[-1])
        assert payload["desktop"] is True, payload
        assert str(local_app_data) in payload["runtime"], payload
        assert payload["data"].endswith("消防缺失闭环台账\\data") or payload["data"].endswith("消防缺失闭环台账/data"), payload
        assert payload["binding"].endswith(".desktop-deployment-location.json"), payload
        assert payload["binding_exists"] is True, payload
        assert legacy_binding.is_file(), "旧 .deployment-location.json 应保留但不能阻断桌面模式"
    print("DESKTOP_DISTRIBUTION_DATA_OK")


if __name__ == "__main__":
    main()
