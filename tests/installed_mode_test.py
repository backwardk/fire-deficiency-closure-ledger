from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="missing-summary-installed-") as temp_name:
        test_root = Path(temp_name)
        local_app_data = test_root / "LocalAppData"
        runtime_root = local_app_data / "消防缺失闭环台账"
        old_data = test_root / "旧便携版" / "data"
        old_data.mkdir(parents=True)
        runtime_root.mkdir(parents=True)
        (runtime_root / ".deployment-location.json").write_text(
            json.dumps(
                {
                    "data_directory": str(old_data),
                    "application_version": "0.2.12",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        environment = os.environ.copy()
        environment["LOCALAPPDATA"] = str(local_app_data)
        environment["MISSING_SUMMARY_INSTALLED_MODE"] = "1"
        environment["NO_BROWSER"] = "1"
        environment["PYTHONUTF8"] = "1"
        environment["PYTHONIOENCODING"] = "utf-8"
        environment.pop("MISSING_SUMMARY_DATA_DIR", None)
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import json, app; "
                    "app.validate_data_location_binding(); "
                    "print(json.dumps({"
                    "'installed': app.INSTALLED_MODE,"
                    "'runtime': str(app.RUNTIME_ROOT),"
                    "'data': str(app.DATA_DIR),"
                    "'binding': str(app.DEPLOYMENT_BINDING_PATH)"
                    "}, ensure_ascii=False))"
                ),
            ],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert payload["installed"] is True
        assert Path(payload["runtime"]).resolve() == runtime_root.resolve()
        assert Path(payload["data"]).resolve() == (runtime_root / "data").resolve()
        assert Path(payload["binding"]).name == ".desktop-deployment-location.json"
        assert (runtime_root / ".desktop-deployment-location.json").is_file()
        print("INSTALLED_MODE_OK")


if __name__ == "__main__":
    main()
