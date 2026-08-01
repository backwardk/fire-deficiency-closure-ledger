from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from missing_summary.runtime import is_network_path, resolve_runtime_environment, storage_location_info


def main() -> None:
    environment = resolve_runtime_environment()
    assert environment.app_dir.exists()
    assert environment.runtime_root
    assert environment.deployment_binding_path.parent == environment.local_runtime_root
    info = storage_location_info(Path.cwd())
    assert info["kind"] in {"local", "mapped_network", "unc", "temporary", "user_profile", "removable"}
    assert isinstance(is_network_path(Path.cwd()), bool)
    print("RUNTIME_ENVIRONMENT_0_6_13_OK")


if __name__ == "__main__":
    main()
