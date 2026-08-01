"""本机运行环境识别。

此模块只处理程序位置、活动数据根目录及桌面版配置，不包含业务逻辑。
保持其独立可避免桌面壳、SQLite 和导入服务相互依赖。
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path


def is_network_path(path: Path) -> bool:
    """判断目录是否位于 Windows 网络共享盘或 UNC 路径。"""
    raw_path = str(path)
    if raw_path.startswith(("\\\\", "//")):
        return True
    if os.name != "nt":
        return False
    try:
        anchor = path.resolve().anchor
        return bool(anchor) and int(ctypes.windll.kernel32.GetDriveTypeW(str(anchor))) == 4
    except Exception:
        return False


def storage_location_info(path: Path) -> dict[str, object]:
    """识别本地盘、用户配置文件、临时目录、映射盘和 UNC 共享。"""
    resolved = path.resolve()
    raw_path = str(path)
    network = is_network_path(path)
    drive_type = 0
    if os.name == "nt":
        try:
            drive_type = int(ctypes.windll.kernel32.GetDriveTypeW(str(resolved.anchor)))
        except Exception:
            drive_type = 0
    temp_roots = [Path(value).resolve() for value in (os.environ.get("TEMP"), os.environ.get("TMP")) if value]
    profile_roots = [
        Path(value).resolve()
        for value in (os.environ.get("USERPROFILE"), os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA"))
        if value
    ]
    in_temp = any(resolved == root or root in resolved.parents for root in temp_roots)
    in_profile = any(resolved == root or root in resolved.parents for root in profile_roots)
    if raw_path.startswith(("\\\\", "//")):
        kind, label = "unc", "UNC网络共享"
    elif network:
        kind, label = "mapped_network", "映射网络盘或 NAS"
    elif in_temp or "_MEI" in str(resolved).upper():
        kind, label = "temporary", "临时目录"
    elif in_profile:
        kind, label = "user_profile", "用户配置文件目录"
    elif drive_type == 2:
        kind, label = "removable", "可移动磁盘"
    else:
        kind, label = "local", "本地磁盘"
    return {
        "path": str(resolved), "kind": kind, "label": label, "is_network": network,
        "is_user_profile": in_profile, "drive_type": drive_type,
    }


@dataclass(frozen=True)
class RuntimeEnvironment:
    app_dir: Path
    resource_dir: Path
    local_runtime_root: Path
    runtime_root: Path
    deployment_binding_path: Path
    app_dir_is_network: bool
    installed_mode: bool
    desktop_distribution: bool
    desktop_data_mode: bool
    local_auto_admin: bool
    desktop_mode_config: dict[str, object]


def resolve_runtime_environment() -> RuntimeEnvironment:
    """集中生成运行路径；共享盘启动时强制把活动数据放到本机用户目录。"""
    app_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    resource_dir = Path(getattr(sys, "_MEIPASS", app_dir))
    app_dir_is_network = is_network_path(app_dir)
    installed_mode = os.environ.get("MISSING_SUMMARY_INSTALLED_MODE") == "1" or (app_dir / ".installed-mode.json").is_file()
    marker = resource_dir / "desktop-mode.json"
    try:
        desktop_mode_config = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else {}
    except (OSError, ValueError):
        desktop_mode_config = {}
    desktop_distribution = os.environ.get("MISSING_SUMMARY_DESKTOP_MODE") == "1" or marker.is_file()
    override = os.environ.get("MISSING_SUMMARY_AUTO_ADMIN")
    local_auto_admin = override == "1" if override in {"0", "1"} else bool(desktop_mode_config.get("local_auto_admin", False))
    local_runtime_root = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "消防缺失闭环台账"
    desktop_data_mode = installed_mode or desktop_distribution
    runtime_root = local_runtime_root if app_dir_is_network or desktop_data_mode else app_dir
    deployment_binding_path = local_runtime_root / (".desktop-deployment-location.json" if desktop_data_mode else ".deployment-location.json")
    return RuntimeEnvironment(
        app_dir=app_dir, resource_dir=resource_dir, local_runtime_root=local_runtime_root,
        runtime_root=runtime_root, deployment_binding_path=deployment_binding_path,
        app_dir_is_network=app_dir_is_network, installed_mode=installed_mode,
        desktop_distribution=desktop_distribution, desktop_data_mode=desktop_data_mode,
        local_auto_admin=local_auto_admin, desktop_mode_config=desktop_mode_config,
    )
