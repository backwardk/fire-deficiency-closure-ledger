from __future__ import annotations

import cgi
import csv
from collections import Counter, defaultdict
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import time
import traceback
import uuid
import webbrowser
import zipfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from PIL import Image, ImageOps

from importers.ppt_parser import collect_ppt_images, configure_ppt_parser, pptx_rows
from importers.excel_parser import (
    MAX_IMPORT_CELLS,
    MAX_IMPORT_COLUMNS,
    MAX_IMPORT_ROWS,
    ExcelImportParser,
)

from missing_summary.authentication import AUTHENTICATION
from missing_summary.backups import (
    create_backup,
    restore_backup,
    rotate_backups,
    sha256_file,
    verify_backup,
)
from missing_summary.contractor_roundtrip import (
    match_return_record,
    meaningful_text,
    rectification_completeness,
    source_field_changes,
)
from missing_summary.ledger_query import (
    DEFECT_SORT_COLUMNS,
    build_ledger_query,
    defect_sort_clause,
    parse_filters,
)
from missing_summary.dashboard_analysis import (
    DASHBOARD_KEYWORD_STOPWORDS,
    DASHBOARD_PROTECTED_COMPONENT_PATTERN,
    build_dashboard_trend,
    dashboard_date,
    shift_month,
)
from missing_summary.local_ai import (
    DEFAULT_LOCAL_AI_CONFIG,
    LocalAIError,
    clean_local_ai_config,
    local_ai_public_config,
    test_local_ai_connection,
)
from missing_summary.schema import ROLES, SCHEMA_VERSION, WORKFLOW_STATUSES, migrate
from missing_summary.review_exchange import (
    REVIEW_CONCLUSIONS,
    ReviewPackageError,
    create_result_package,
    create_task_package,
    install_task_package,
    list_tasks,
    read_result_package,
    save_task_feedback,
    task_attachment_path,
    task_detail,
    task_item,
)
from missing_summary.runtime import is_network_path, resolve_runtime_environment, storage_location_info
from missing_summary.security import (
    clear_session_cookie_header,
    constant_time_equal,
    cookie_token,
    expires_iso,
    hash_password,
    now_iso,
    password_needs_rehash,
    random_token,
    session_cookie_header,
    token_hash,
    validate_password,
    verify_password,
)

RUNTIME_ENV = resolve_runtime_environment()
APP_DIR = RUNTIME_ENV.app_dir
RESOURCE_DIR = RUNTIME_ENV.resource_dir
ROOT = APP_DIR
APP_DIR_IS_NETWORK = RUNTIME_ENV.app_dir_is_network
INSTALLED_MODE = RUNTIME_ENV.installed_mode
DESKTOP_MODE_CONFIG = RUNTIME_ENV.desktop_mode_config
DESKTOP_DISTRIBUTION = RUNTIME_ENV.desktop_distribution
LOCAL_AUTO_ADMIN = RUNTIME_ENV.local_auto_admin
LOCAL_RUNTIME_ROOT = RUNTIME_ENV.local_runtime_root
DESKTOP_DATA_MODE = RUNTIME_ENV.desktop_data_mode
DEPLOYMENT_BINDING_PATH = RUNTIME_ENV.deployment_binding_path
RUNTIME_ROOT = RUNTIME_ENV.runtime_root
VENDOR_DIR = APP_DIR / "_vendor"
if VENDOR_DIR.exists():
    sys.path.insert(0, str(VENDOR_DIR))

try:
    import openpyxl
except ImportError as exc:
    raise SystemExit(
        "缺少 openpyxl。请先运行: python -m pip install -r requirements.txt"
    ) from exc

try:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt
except ImportError as exc:
    raise SystemExit(
        "缺少 python-pptx。请先运行: python -m pip install -r requirements.txt"
    ) from exc

DATA_DIR = Path(os.environ.get("MISSING_SUMMARY_DATA_DIR", str(RUNTIME_ROOT / "data"))).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
STAGING_DIR = DATA_DIR / "staging"
ATTACHMENT_DIR = DATA_DIR / "attachments"
EXPORT_DIR = DATA_DIR / "exports"
THUMBNAIL_DIR = DATA_DIR / "thumbnails"
RECOVERY_DIR = DATA_DIR / "recovery"
REVIEW_TASK_DIR = DATA_DIR / "review_tasks"
IMPORT_TEMPLATE_DIR = DATA_DIR / "import_templates"
BACKUP_DIR = RUNTIME_ROOT / "backups"
LOG_DIR = RUNTIME_ROOT / "logs"
STATIC_DIR = ROOT / "static"
RESOURCE_STATIC_DIR = RESOURCE_DIR / "static"
DB_PATH = DATA_DIR / "missing_summary.db"
RUNTIME_STATE_PATH = DATA_DIR / ".runtime-state.json"
INSTANCE_INFO_PATH = DATA_DIR / ".instance.json"
MAX_IMPORT_BYTES = 50 * 1024 * 1024
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_QUICK_PHOTOS = 10
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_QUICK_ENTRY_BYTES = MAX_PHOTO_BYTES * MAX_QUICK_PHOTOS + MAX_JSON_BYTES
MAX_MIGRATION_BYTES = 1024 * 1024 * 1024
MIGRATION_PREVIEW_HOURS = 2
MAX_REVIEW_PACKAGE_BYTES = 1024 * 1024 * 1024
MAX_PPT_SLIDES = 1000
MAX_PPT_SHAPES_PER_SLIDE = 500
MAX_PPT_IMAGES_PER_SLIDE = 50
MAX_PPT_TEXT_PER_SLIDE = 200_000
LOGIN_ATTEMPTS: dict[str, list[float]] = {}
REGISTRATION_ATTEMPTS: dict[str, list[float]] = {}
PASSWORD_CHANGE_ATTEMPTS: dict[int, list[float]] = {}
BACKUP_LOCK = threading.Lock()
ACCESS_LOG_LOCK = threading.Lock()
API_REQUEST_CONDITION = threading.Condition()
ACTIVE_API_REQUESTS = 0
MAINTENANCE_ACTIVE = False
MAINTENANCE_OWNER: int | None = None
APP_VERSION = "0.6.26"
APP_AUTHOR = "Orion Jiang"
APP_AI_COLLABORATOR = "OpenAI GPT-5.6"


def runtime_build_info() -> dict[str, str]:
    """返回可供 IT 核对的本机构建信息；源码运行时标明源码指纹。"""
    artifact = Path(sys.executable) if getattr(sys, "frozen", False) else Path(__file__)
    try:
        stat = artifact.stat()
        fingerprint = sha256_file(artifact)[:8].upper()
        built_at = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
    except OSError:
        fingerprint, built_at = "不可用", "不可用"
    return {
        "version": APP_VERSION,
        "artifact": artifact.name,
        "artifact_type": "EXE" if getattr(sys, "frozen", False) else "源码",
        "built_at": built_at,
        "fingerprint": fingerprint,
    }
DEPLOYMENT_MODE = "single"
DATABASE_BACKEND = "sqlite"
INSTANCE_MUTEX_HANDLE: Any = None
DATA_LOCK_HANDLE: Any = None

DEFAULT_PACKAGE_TYPES = ["消防A包", "消防B包", "洁净包", "消防包", "机电包", "土建包", "二次配包"]
# 小型受控主题词库：仅用于统计和建议，不替代工程师对原问题描述的判断。
DEFAULT_DEFECT_THEMES = [
    ("消防给水与泵房", ["消防泵", "泵房", "稳压泵", "水泵接合器"]),
    ("消火栓系统", ["消火栓", "水带", "水枪", "栓箱"]),
    ("自动喷水灭火系统", ["喷淋", "喷头", "报警阀", "末端试水"]),
    ("火灾自动报警", ["火灾报警", "探测器", "手报", "声光", "报警主机"]),
    ("防排烟系统", ["排烟", "送风", "风阀", "排烟风机"]),
    ("气体灭火系统", ["气体灭火", "七氟丙烷", "钢瓶", "灭火喷嘴"]),
    ("防火分隔与封堵", ["防火封堵", "防火门", "防火卷帘", "孔洞封堵"]),
    ("应急照明与疏散", ["应急照明", "疏散指示", "应急灯"]),
    ("消防电源与联动", ["消防电源", "联动", "控制柜", "配电箱"]),
    ("资料与标识", ["图纸", "资料", "铭牌", "标识"])
]
THEME_RULE_VERSION = "1"
LOOKUP_CATEGORIES = {
    "building": "栋号",
    "floor": "楼层",
    "system": "系统",
    "responsible_unit": "责任单位",
    "problem_template": "问题描述模板",
}
QUICK_PREFERENCE_KEYS = {"quick_draft", "quick_recent"}
IMPORT_MAPPING_PROFILE_KEY = "import_mapping_profiles"
PPT_LAYOUT_PROFILE_KEY = "ppt_layout_profiles"
SAVED_DEFECT_VIEWS_KEY = "defect_saved_views"
EFFICIENCY_SETTINGS_KEY = "efficiency_settings"
LOCAL_AI_SETTINGS_KEY = "local_ai_settings"
DEFAULT_DUE_DAYS = {"A": 3, "B": 7, "C": 14}
NO_PHOTO_CLOSURE_REASONS = (
    "资料错误",
    "重复缺失",
    "现场已拆除或不再适用",
    "无需实物整改",
    "其他",
)

STANDARD_FIELDS = [
    {"key": "serial_no", "label": "序号", "aliases": ["序号", "编号", "no", "number"]},
    {"key": "inspection_date", "label": "日期", "aliases": ["日期", "巡检日期", "巡检时间", "检查日期", "检查时间", "发现日期", "发现时间", "排查日期", "排查时间", "巡查日期", "巡查时间", "稽核日期", "点检日期", "时间"]},
    {"key": "inspector", "label": "巡检人", "aliases": ["巡检人", "巡检人员", "检查人", "检查人员", "巡查人", "点检人", "发现人", "提报人", "填报人", "编制人", "报告人", "制作人"]},
    {"key": "building", "label": "栋号", "aliases": ["栋号", "栋别", "楼栋", "建筑", "单体", "厂房", "厂务楼", "区域", "FAB", "Building", "building"]},
    {"key": "floor", "label": "楼层", "aliases": ["楼层", "层", "楼层号", "层别", "所在楼层", "标高", "Floor", "floor"]},
    {
        "key": "position",
        "label": "轴位/位置描述",
        "aliases": ["轴位/位置描述", "轴位", "位置", "位置描述", "具体位置", "详细位置", "现场位置", "点位", "区域位置", "轴线", "房间", "房号", "机房", "Location", "location"],
    },
    {"key": "system_name", "label": "系统", "aliases": ["系统", "消防系统", "子系统", "专业", "专业类别", "类别", "分项", "设施类型", "设备系统", "系统类型"]},
    {
        "key": "description",
        "label": "问题描述",
        "aliases": ["问题描述", "缺失描述", "缺陷描述", "异常描述", "问题", "问题点", "问题现象", "现场问题", "缺失内容", "缺陷内容", "缺失事项", "缺失项", "不符合项", "故障现象", "描述"],
    },
    {"key": "defect_level", "label": "缺失等级", "aliases": ["缺失等级", "缺失级别", "缺陷等级", "风险等级", "严重等级", "等级", "级别", "严重程度"]},
    {"key": "responsible_unit", "label": "责任单位", "aliases": ["责任单位", "责任部门", "责任厂商", "整改单位", "整改厂商", "承包商", "施工单位", "维保单位", "所属单位", "责任归属", "责任", "Owner单位"]},
    {"key": "contractor_name", "label": "包商", "aliases": ["包商", "缺失包商", "整改包商"]},
    {"key": "liaison_name", "label": "对接人", "aliases": ["对接人", "接口人", "联络人", "联系人"]},
    {"key": "rectifier_name", "label": "整改人", "aliases": ["整改人", "整改人员", "实际整改人", "施工人"]},
    {"key": "suggestion", "label": "建议", "aliases": ["建议", "整改建议", "改善建议", "处理建议"]},
    {"key": "responsible_user_name", "label": "责任人", "aliases": ["责任人", "整改责任人", "负责人", "包案人", "处理人", "担当", "责任担当", "对应人", "Owner", "owner"]},
    {"key": "due_date", "label": "计划完成日期", "aliases": ["计划完成日期", "计划完成时间", "预计完成日期", "预计完成时间", "要求完成日期", "目标完成日期", "完成期限", "整改期限", "关闭期限", "ETA", "eta"]},
    {"key": "missing_photo", "label": "缺失照片", "aliases": ["缺失照片", "问题照片", "现场照片", "照片", "图片"]},
    {
        "key": "rectification_photo",
        "label": "整改照片",
        "aliases": ["整改照片", "改善照片", "完成照片", "复查照片", "整改后照片"],
    },
    {"key": "measure", "label": "改善措施", "aliases": ["改善措施", "整改措施", "处理措施", "措施"]},
    {
        "key": "completion_time",
        "label": "整改完成时间",
        "aliases": ["整改完成时间", "完成时间", "整改时间", "整改日期", "关闭时间", "销项时间"],
    },
    {"key": "raw_status", "label": "完成状态", "aliases": ["完成状态", "状态", "整改状态", "关闭状态", "闭环状态", "销项状态", "处理状态", "进度"]},
]

FIELD_BY_KEY = {field["key"]: field for field in STANDARD_FIELDS}
FIELD_KEYS = [field["key"] for field in STANDARD_FIELDS]
EXPORT_FIELD_KEYS = [key for key in FIELD_KEYS if key != "responsible_user_name"]
PHOTO_FIELDS = {"missing_photo": "缺失照片", "rectification_photo": "整改照片"}
TEXT_FIELD_KEYS = [key for key in FIELD_KEYS if key not in PHOTO_FIELDS]
DEFECT_MUTABLE_FIELDS = [
    "serial_no",
    "inspection_date",
    "inspector",
    "building",
    "floor",
    "position",
    "system_name",
    "description",
    "defect_level",
    "measure",
    "completion_time",
    "responsible_unit",
    "contractor_name",
    "liaison_name",
    "rectifier_name",
    "suggestion",
    "due_date",
]

# 表格编辑只开放不影响整改流程和原始证据的低风险字段。
GRID_EDITABLE_FIELDS = {
    "package_type_id": "包案类型",
    "building": "栋号",
    "floor": "楼层",
    "position": "位置",
    "system_name": "系统",
    "defect_level": "缺失等级",
    "responsible_user_id": "责任人",
    "responsible_unit": "责任单位",
    "due_date": "计划完成日期",
}

# 统一修改只开放适合多条记录设为同一值的字段；空值不代表清空，避免误覆盖。
BULK_EDITABLE_FIELDS = {
    "package_type_id": "包案类型",
    "responsible_user_id": "责任人",
    "responsible_unit": "责任单位",
    "due_date": "计划完成日期",
}

DEFECT_BASELINE_FIELDS = [
    ("serial_no", "序号"),
    ("inspection_date", "巡检日期"),
    ("inspector", "巡检人"),
    ("package_type_name", "包案类型"),
    ("building", "栋号"),
    ("floor", "楼层"),
    ("position", "位置"),
    ("system_name", "系统"),
    ("description", "问题描述"),
    ("defect_level", "缺失等级"),
    ("responsible_name", "责任人"),
    ("responsible_unit", "责任单位"),
    ("due_date", "计划完成日期"),
    ("missing_photo", "缺失照片单元格"),
    ("rectification_photo", "整改照片单元格"),
    ("measure", "改善措施"),
    ("completion_time", "整改完成时间"),
    ("raw_status", "来源状态"),
]
RECORD_STATES = {"active", "void", "merged"}

SUMMARY_DIMENSIONS = {
    "status": {"label": "完成状态", "expr": "d.normalized_status"},
    "level": {"label": "缺失等级", "expr": "d.defect_level"},
    "package": {"label": "包案类型", "expr": "p.name"},
    "building": {"label": "栋号", "expr": "d.building"},
    "floor": {"label": "楼层", "expr": "d.floor"},
    "system": {"label": "系统", "expr": "d.system_name"},
    "inspector": {"label": "巡检人", "expr": "d.inspector"},
    "date": {"label": "日期", "expr": "d.inspection_date"},
    "source": {"label": "来源文件", "expr": "d.source_file"},
    "theme": {"label": "缺失主题", "expr": "t.name"},
}

DEFAULT_SUMMARY_DIMENSIONS = ["package", "status", "level"]


def ensure_dirs() -> None:
    for path in [
        DATA_DIR,
        UPLOAD_DIR,
        STAGING_DIR,
        ATTACHMENT_DIR,
        EXPORT_DIR,
        THUMBNAIL_DIR,
        RECOVERY_DIR,
        REVIEW_TASK_DIR,
        IMPORT_TEMPLATE_DIR,
        BACKUP_DIR,
        LOG_DIR,
    ]:
        path.mkdir(parents=True, exist_ok=True)


def stored_data_path(path: Path) -> str:
    """将数据目录内文件保存为可跨电脑迁移的相对路径。"""
    resolved = path.resolve()
    root = DATA_DIR.resolve()
    if root not in resolved.parents:
        raise ValueError("文件不在软件数据目录内。")
    return resolved.relative_to(root).as_posix()


def resolve_stored_path(raw_path: str) -> Path:
    path = Path(raw_path)
    resolved = path.resolve() if path.is_absolute() else (DATA_DIR / path).resolve()
    root = DATA_DIR.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("文件路径超出数据目录。")
    return resolved


def try_resolve_stored_path(raw_path: str) -> Path | None:
    """安全解析历史附件路径；无效路径由调用方按缺失文件处理。"""
    try:
        return resolve_stored_path(raw_path)
    except (OSError, ValueError):
        return None


def normalize_attachment_paths() -> int:
    """将历史绝对附件路径转换为相对 data/ 路径，并修复迁移后的旧盘符。"""
    if not DB_PATH.is_file():
        return 0
    updated = 0
    with db() as conn:
        rows = conn.execute("SELECT id, file_path FROM attachments WHERE file_path <> ''").fetchall()
        for row in rows:
            raw = str(row["file_path"] or "")
            path = Path(raw)
            target: Path | None = None
            if not path.is_absolute():
                candidate = (DATA_DIR / path).resolve()
                if DATA_DIR.resolve() in candidate.parents:
                    target = candidate
            else:
                resolved = path.resolve()
                if DATA_DIR.resolve() in resolved.parents:
                    target = resolved
                else:
                    lower_parts = [part.casefold() for part in path.parts]
                    if "attachments" in lower_parts:
                        index = lower_parts.index("attachments")
                        candidate = ATTACHMENT_DIR.joinpath(*path.parts[index + 1 :]).resolve()
                        if ATTACHMENT_DIR.resolve() in candidate.parents:
                            target = candidate
            if target is None:
                continue
            normalized = stored_data_path(target)
            if raw.replace("\\", "/") != normalized:
                conn.execute("UPDATE attachments SET file_path = ? WHERE id = ?", (normalized, row["id"]))
                updated += 1
    return updated


def rotate_logs() -> dict[str, int]:
    """轮转超限日志并清理30天以前的日志文件。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    rotated = 0
    deleted = 0
    cutoff = time.time() - 30 * 86400
    for path in LOG_DIR.glob("*.log"):
        if not path.is_file():
            continue
        if path.stat().st_mtime < cutoff:
            path.unlink(missing_ok=True)
            deleted += 1
            continue
        if path.stat().st_size > 5 * 1024 * 1024:
            stamp = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y%m%d-%H%M%S")
            rotated_path = unique_path(LOG_DIR, f"{path.stem}-{stamp}.log")
            path.replace(rotated_path)
            rotated += 1
    return {"rotated": rotated, "deleted": deleted}


def write_runtime_log(file_name: str, message: str) -> None:
    """尽可能写入本地运行日志，日志失败不应掩盖原始异常。"""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        target = LOG_DIR / safe_filename(file_name)
        if target.is_file() and target.stat().st_size > 5 * 1024 * 1024:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            target.replace(unique_path(LOG_DIR, f"{target.stem}-{stamp}.log"))
        with target.open("a", encoding="utf-8") as stream:
            stream.write(f"{now_iso()} {message.rstrip()}\n")
    except Exception:
        pass


def write_bootstrap_error(message: str) -> Path | None:
    """启动目录不可用时，将错误写入当前用户的本地日志目录。"""
    candidates = [LOG_DIR, LOCAL_RUNTIME_ROOT / "logs"]
    for directory in candidates:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / "startup-error.log"
            with target.open("a", encoding="utf-8") as stream:
                stream.write(f"{now_iso()} {message.rstrip()}\n")
            return target
        except Exception:
            continue
    return None


def show_windows_message(title: str, message: str, *, error: bool = False) -> None:
    """在冻结版启动失败或浏览器不可用时显示可见提示。"""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return
    try:
        import ctypes

        flags = 0x10 if error else 0x40
        ctypes.windll.user32.MessageBoxW(None, message, title, flags)
    except Exception:
        pass


def validate_runtime_storage() -> None:
    """活动数据库不得直接位于 NAS、UNC 或映射网络盘。"""
    if is_network_path(DATA_DIR):
        raise RuntimeError(
            "数据目录位于共享盘或 NAS。为防止数据库损坏，请让程序使用当前用户的本地数据目录，"
            "共享盘仅用于存放发布包和关闭软件后生成的迁移包。"
        )


def data_location_binding_status(*, update: bool = False) -> dict[str, Any]:
    """记录活动数据目录，避免移动程序后误建一套空台账。"""
    current = str(DATA_DIR.resolve())
    if os.environ.get("MISSING_SUMMARY_DATA_DIR"):
        return {
            "key": "data_location_binding",
            "label": "数据位置绑定",
            "status": "ok",
            "detail": "当前由明确配置指定数据目录。",
            "current_path": current,
            "previous_path": "",
            "changed": False,
        }
    marker: dict[str, Any] = {}
    if DEPLOYMENT_BINDING_PATH.is_file():
        try:
            marker = json.loads(DEPLOYMENT_BINDING_PATH.read_text(encoding="utf-8"))
        except Exception:
            marker = {}
    previous = str(marker.get("data_directory") or "")
    changed = bool(previous) and os.path.normcase(previous) != os.path.normcase(current)
    previous_exists = bool(previous) and Path(previous).exists()
    blocked = changed and previous_exists
    status = "error" if blocked else ("warning" if changed else "ok")
    if blocked:
        detail = f"检测到原数据目录仍存在：{previous}。请使用迁移包恢复，禁止自动创建新台账。"
    elif changed:
        detail = f"原数据目录当前不可访问：{previous}。已切换为：{current}，请核对数据完整性。"
    elif previous:
        detail = f"已绑定：{current}"
    else:
        detail = f"首次绑定：{current}"
    if update and not blocked:
        DEPLOYMENT_BINDING_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "data_directory": current,
            "updated_at": now_iso(),
            "application_version": APP_VERSION,
        }
        temp_path = DEPLOYMENT_BINDING_PATH.with_suffix(".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp_path, DEPLOYMENT_BINDING_PATH)
    return {
        "key": "data_location_binding",
        "label": "数据位置绑定",
        "status": status,
        "detail": detail,
        "current_path": current,
        "previous_path": previous,
        "changed": changed,
    }


def validate_data_location_binding() -> None:
    result = data_location_binding_status(update=True)
    if result["status"] == "error":
        raise RuntimeError(result["detail"])


def directory_write_check(path: Path) -> tuple[bool, str]:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write-test-{uuid.uuid4().hex}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True, "可写"
    except Exception as exc:
        return False, f"不可写：{exc}"


def current_boot_epoch() -> int | None:
    """获取 Windows 本次启动的大致时间，用于跨重启持久性验证。"""
    if os.name != "nt":
        return None
    try:
        import ctypes

        uptime_seconds = int(ctypes.windll.kernel32.GetTickCount64() / 1000)
        return int(time.time()) - uptime_seconds
    except Exception:
        return None


def persistence_status(*, update_marker: bool = False) -> dict[str, Any]:
    marker_path = DATA_DIR / ".persistence-marker.json"
    boot_epoch = current_boot_epoch()
    marker: dict[str, Any] = {}
    if marker_path.is_file():
        try:
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
        except Exception:
            marker = {}
    verified = bool(marker.get("verified"))
    previous_boot = marker.get("last_boot_epoch")
    if (
        boot_epoch is not None
        and isinstance(previous_boot, int)
        and abs(boot_epoch - previous_boot) > 300
    ):
        verified = True
    temp_roots = {
        Path(value).resolve()
        for value in (os.environ.get("TEMP"), os.environ.get("TMP"))
        if value
    }
    in_temp = any(DATA_DIR == root or root in DATA_DIR.parents for root in temp_roots)
    if "_MEI" in str(DATA_DIR).upper():
        in_temp = True
    if update_marker:
        payload = {
            "installation_id": marker.get("installation_id") or uuid.uuid4().hex,
            "created_at": marker.get("created_at") or now_iso(),
            "last_seen_at": now_iso(),
            "last_boot_epoch": boot_epoch,
            "verified": verified,
        }
        temp_path = marker_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp_path, marker_path)
    if in_temp:
        return {
            "status": "warning",
            "label": "目录存在还原风险",
            "detail": "数据目录位于系统临时目录，请迁移到云电脑持久化磁盘。",
            "verified": verified,
        }
    if verified:
        return {
            "status": "ok",
            "label": "已通过跨重启验证",
            "detail": "持久性标记经历 Windows 重启后仍然存在。",
            "verified": True,
        }
    return {
        "status": "pending",
        "label": "待重启验证",
        "detail": "首次运行后请重启一次云电脑，再查看此项。",
        "verified": False,
    }


def acquire_single_instance() -> bool:
    """按数据目录创建 Windows 命名互斥量，防止同一台账重复启动。"""
    global INSTANCE_MUTEX_HANDLE
    if os.name != "nt":
        return True
    try:
        import ctypes

        suffix = hashlib.sha256(str(DATA_DIR).casefold().encode("utf-8")).hexdigest()[:16]
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, False, f"Local\\MissingSummary-{suffix}")
        if not handle:
            return True
        if ctypes.get_last_error() == 183:
            kernel32.CloseHandle(handle)
            return False
        INSTANCE_MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


def acquire_data_lock() -> bool:
    """独占锁定活动台账目录，防止不同 Windows 会话同时写入。"""
    global DATA_LOCK_HANDLE
    if DATA_LOCK_HANDLE is not None:
        return False
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = DATA_DIR / ".active-ledger.lock"
    handle = lock_path.open("a+b")
    try:
        if lock_path.stat().st_size == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        metadata = json.dumps(
            {"pid": os.getpid(), "started_at": now_iso(), "version": APP_VERSION},
            ensure_ascii=False,
        ).encode("utf-8")
        handle.seek(1)
        handle.truncate()
        handle.write(metadata)
        handle.flush()
        DATA_LOCK_HANDLE = handle
        return True
    except (OSError, BlockingIOError):
        handle.close()
        return False


def release_data_lock() -> None:
    """释放台账独占锁；异常退出时 Windows 也会自动释放句柄。"""
    global DATA_LOCK_HANDLE
    handle = DATA_LOCK_HANDLE
    if handle is None:
        return
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    finally:
        handle.close()
        DATA_LOCK_HANDLE = None


def release_single_instance() -> None:
    global INSTANCE_MUTEX_HANDLE
    if INSTANCE_MUTEX_HANDLE is None or os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle(INSTANCE_MUTEX_HANDLE)
    finally:
        INSTANCE_MUTEX_HANDLE = None


def existing_instance_url() -> str:
    try:
        payload = json.loads(INSTANCE_INFO_PATH.read_text(encoding="utf-8"))
        port = int(payload.get("port", 8765))
        if 1024 <= port <= 65535:
            return f"http://127.0.0.1:{port}"
    except Exception:
        pass
    return "http://127.0.0.1:8765"


def mark_runtime_started(port: int) -> dict[str, Any]:
    previous: dict[str, Any] = {}
    if RUNTIME_STATE_PATH.is_file():
        try:
            previous = json.loads(RUNTIME_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            previous = {}
    previous_unclean = bool(previous) and not bool(previous.get("clean_shutdown"))
    payload = {
        "version": APP_VERSION,
        "pid": os.getpid(),
        "port": port,
        "started_at": now_iso(),
        "clean_shutdown": False,
        "previous_unclean_shutdown": previous_unclean,
        "previous_started_at": previous.get("started_at", ""),
        "previous_stopped_at": previous.get("stopped_at", ""),
    }
    RUNTIME_STATE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    INSTANCE_INFO_PATH.write_text(
        json.dumps(
            {"pid": os.getpid(), "port": port, "started_at": payload["started_at"]},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return payload


def mark_runtime_stopped() -> None:
    payload: dict[str, Any] = {}
    if RUNTIME_STATE_PATH.is_file():
        try:
            payload = json.loads(RUNTIME_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            payload = {}
    payload.update({"clean_shutdown": True, "stopped_at": now_iso()})
    try:
        RUNTIME_STATE_PATH.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        INSTANCE_INFO_PATH.unlink(missing_ok=True)
    except Exception:
        pass


def runtime_state_status() -> dict[str, Any]:
    if not RUNTIME_STATE_PATH.is_file():
        return {"status": "pending", "label": "尚无退出记录", "detail": "首次启动。"}
    try:
        payload = json.loads(RUNTIME_STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"status": "warning", "label": "运行状态文件异常", "detail": "建议导出诊断日志。"}
    if payload.get("previous_unclean_shutdown"):
        return {
            "status": "warning",
            "label": "上次异常退出",
            "detail": f"上次启动：{payload.get('previous_started_at') or '未知'}",
        }
    return {
        "status": "ok",
        "label": "上次正常退出",
        "detail": payload.get("previous_stopped_at") or "当前为首次完整运行。",
    }


def collect_runtime_diagnostics(*, update_marker: bool = False) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    checks.append(
        {
            "key": "ledger_lock",
            "label": "台账独占保护",
            "status": "ok" if DATA_LOCK_HANDLE is not None else "pending",
            "detail": (
                "当前进程已独占台账目录。"
                if DATA_LOCK_HANDLE is not None
                else "诊断模式未持有运行锁。"
            ),
        }
    )
    program_location = storage_location_info(APP_DIR)
    checks.append(
        {
            "key": "program_location",
            "label": "程序运行位置",
            "status": "warning" if program_location["is_network"] else "ok",
            "detail": f"{program_location['label']}：{program_location['path']}",
        }
    )
    data_location = storage_location_info(DATA_DIR)
    data_on_network = data_location["is_network"]
    checks.append(
        {
            "key": "data_storage",
            "label": "数据存储位置",
            "status": "error" if data_on_network else "ok",
            "detail": (
                "活动数据位于共享盘或 NAS，禁止直接运行。"
                if data_on_network
                else f"{data_location['label']}：{data_location['path']}"
            ),
        }
    )
    checks.append(data_location_binding_status())
    for key, label, path in (
        ("data_writable", "数据目录可写", DATA_DIR),
        ("backup_writable", "备份目录可写", BACKUP_DIR),
        ("log_writable", "日志目录可写", LOG_DIR),
    ):
        ok, detail = directory_write_check(path)
        checks.append(
            {"key": key, "label": label, "status": "ok" if ok else "error", "detail": detail}
        )

    persistence = persistence_status(update_marker=update_marker)
    checks.append({"key": "persistence", **persistence})
    checks.append({"key": "runtime_state", **runtime_state_status()})

    try:
        usage = shutil.disk_usage(DATA_DIR)
        free_ratio = usage.free / usage.total if usage.total else 0
        disk_low = usage.free < 2 * 1024**3 or free_ratio < 0.10
        checks.append(
            {
                "key": "disk_space",
                "label": "磁盘剩余空间",
                "status": "warning" if disk_low else "ok",
                "detail": f"剩余 {usage.free / 1024**3:.1f} GB（{free_ratio * 100:.1f}%）",
                "free_bytes": usage.free,
                "total_bytes": usage.total,
            }
        )
    except Exception as exc:
        checks.append(
            {"key": "disk_space", "label": "磁盘剩余空间", "status": "error", "detail": str(exc)}
        )

    backups = sorted(BACKUP_DIR.glob("*.zip"), key=lambda item: item.stat().st_mtime, reverse=True)
    if backups:
        age_hours = max(0, (time.time() - backups[0].stat().st_mtime) / 3600)
        checks.append(
            {
                "key": "backup_age",
                "label": "最近备份",
                "status": "warning" if age_hours > 48 else "ok",
                "detail": f"{age_hours:.1f} 小时前 · {backups[0].name}",
                "age_hours": round(age_hours, 1),
            }
        )
    else:
        checks.append(
            {
                "key": "backup_age",
                "label": "最近备份",
                "status": "warning",
                "detail": "尚未生成备份。",
                "age_hours": None,
            }
        )
    severity = "ok"
    if any(item["status"] == "error" for item in checks):
        severity = "error"
    elif any(item["status"] in {"warning", "pending"} for item in checks):
        severity = "warning"
    return {"status": severity, "checked_at": now_iso(), "checks": checks}


def redact_log_text(text: str) -> str:
    patterns = [
        r"(?i)(password|密码)\s*[:=]\s*[^\s,;]+",
        r"(?i)(csrf(?:_token)?|session|token)\s*[:=]\s*[A-Za-z0-9._-]+",
        r"(?i)(cookie|authorization)\s*[:=]\s*[^\r\n]+",
    ]
    redacted = text
    for pattern in patterns:
        redacted = re.sub(pattern, lambda match: f"{match.group(1)}=[已隐藏]", redacted)
    return redacted


def make_diagnostics_zip(listen_address: str) -> Path:
    diagnostics = collect_runtime_diagnostics()
    diagnostics.update(
        {
            "version": APP_VERSION,
            "listen_address": listen_address,
            "database_path": str(DB_PATH),
            "data_directory": str(DATA_DIR),
            "backup_directory": str(BACKUP_DIR),
            "log_directory": str(LOG_DIR),
        }
    )
    output = unique_path(EXPORT_DIR, f"运行诊断-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip")
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "diagnostics.json",
            json.dumps(diagnostics, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        if LOG_DIR.exists():
            included_bytes = 0
            for path in LOG_DIR.glob("*.log"):
                if path.is_file() and path.stat().st_size <= 20 * 1024 * 1024:
                    raw = path.read_text(encoding="utf-8", errors="replace")
                    data = redact_log_text(raw).encode("utf-8")
                    if included_bytes + len(data) > 50 * 1024 * 1024:
                        break
                    archive.writestr(f"logs/{safe_filename(path.name)}", data)
                    included_bytes += len(data)
    return output


def make_it_review_report(listen_address: str) -> Path:
    """生成公司 IT 审核和企业白名单登记所需的文本清单。"""
    program_location = storage_location_info(APP_DIR)
    data_location = storage_location_info(DATA_DIR)
    executable_path = Path(sys.executable).resolve() if getattr(sys, "frozen", False) else None
    executable_hash = sha256_file(executable_path) if executable_path and executable_path.is_file() else "源码运行模式，不适用"
    lines = [
        "消防缺失闭环台账 - IT 审核清单",
        "=" * 42,
        f"生成时间：{now_iso()}",
        f"软件版本：{APP_VERSION}",
        f"部署模式：单机、离线、本地账号",
        f"监听地址：{listen_address}",
        "公网通信：无",
        "外部 API / CDN：无",
        "",
        "一、程序与数据位置",
        f"程序目录：{APP_DIR}",
        f"程序位置类型：{program_location['label']}",
        f"活动数据目录：{DATA_DIR}",
        f"数据位置类型：{data_location['label']}",
        f"数据库：{DB_PATH}",
        f"备份目录：{BACKUP_DIR}",
        "说明：公档、NAS 和映射盘只用于发布包、备份或迁移包，不直接运行 SQLite 活动数据库。",
        "",
        "二、数据流向",
        "浏览器 <-> 127.0.0.1 本机服务 <-> SQLite 数据库及本地附件目录",
        "Excel / CSV 和照片仅由用户主动导入本机数据目录。",
        "导出、备份和迁移包仅由管理员主动生成。",
        "",
        "三、运行依赖",
        "兼容版已随包携带 Python 运行时、SQLite、openpyxl、Pillow 和 Argon2 依赖。",
        "无需管理员权限、浏览器插件、Python环境或联网安装。",
        "",
        "四、EXE审核与白名单",
        f"EXE路径：{executable_path or '源码运行模式'}",
        f"EXE SHA-256：{executable_hash}",
        "代码签名：当前测试版不内置企业签名；正式部署由公司 IT 签名或按 SHA-256 加入白名单。",
        "建议IT命令：Get-AuthenticodeSignature <EXE路径>",
        "",
        "五、安全边界",
        "仅监听127.0.0.1，不开放0.0.0.0或局域网端口。",
        "管理员和工程师账号使用Argon2id密码哈希；游客仅获得只读权限。",
        "数据库活动文件不得由多台电脑或多个Windows会话同时打开。",
    ]
    output = unique_path(EXPORT_DIR, f"IT 审核清单-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt")
    output.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return output


def stale_staging_files() -> list[Path]:
    cutoff = time.time() - 24 * 3600
    if not STAGING_DIR.exists():
        return []
    return [
        path
        for path in STAGING_DIR.iterdir()
        if path.is_file() and path.stat().st_mtime < cutoff
    ]


def cleanup_stale_temporary_files() -> dict[str, int]:
    staging_deleted = 0
    thumbnail_temps_deleted = 0
    for path in stale_staging_files():
        path.unlink(missing_ok=True)
        staging_deleted += 1
    cutoff = time.time() - 3600
    if THUMBNAIL_DIR.exists():
        for path in THUMBNAIL_DIR.glob(".*.tmp"):
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
                thumbnail_temps_deleted += 1
    return {
        "staging_deleted": staging_deleted,
        "thumbnail_temps_deleted": thumbnail_temps_deleted,
    }


def scan_local_storage() -> dict[str, Any]:
    """只读扫描数据库附件、原图、缩略图和暂存文件的一致性。"""
    with db() as conn:
        rows = conn.execute(
            "SELECT id, defect_id, file_path, original_name FROM attachments ORDER BY id"
        ).fetchall()
    attachment_ids = {int(row["id"]) for row in rows}
    referenced_files: set[Path] = set()
    missing_rows: list[dict[str, Any]] = []
    attachment_root = ATTACHMENT_DIR.resolve()
    for row in rows:
        raw_path = str(row["file_path"] or "")
        path = try_resolve_stored_path(raw_path) if raw_path else None
        if (
            path is None
            or attachment_root not in path.parents
            or not path.is_file()
        ):
            missing_rows.append(
                {
                    "attachment_id": int(row["id"]),
                    "defect_id": int(row["defect_id"]),
                    "name": row["original_name"] or "",
                    "path": raw_path,
                }
            )
        else:
            referenced_files.add(path)
    orphan_files = [
        path
        for path in ATTACHMENT_DIR.rglob("*")
        if path.is_file() and path.resolve() not in referenced_files
    ] if ATTACHMENT_DIR.exists() else []
    stale_thumbnails: list[Path] = []
    thumbnail_bytes = 0
    if THUMBNAIL_DIR.exists():
        for path in THUMBNAIL_DIR.glob("*.jpg"):
            thumbnail_bytes += path.stat().st_size
            try:
                attachment_id = int(path.stem)
            except ValueError:
                attachment_id = -1
            if attachment_id not in attachment_ids:
                stale_thumbnails.append(path)
    staging = stale_staging_files()
    return {
        "scanned_at": now_iso(),
        "attachment_records": len(rows),
        "missing_attachment_records": len(missing_rows),
        "orphan_original_files": len(orphan_files),
        "stale_thumbnails": len(stale_thumbnails),
        "stale_staging_files": len(staging),
        "thumbnail_cache_bytes": thumbnail_bytes,
        "details": {
            "missing_attachment_records": missing_rows[:50],
            "orphan_original_files": [str(path) for path in orphan_files[:50]],
            "stale_thumbnails": [str(path) for path in stale_thumbnails[:50]],
            "stale_staging_files": [str(path) for path in staging[:50]],
        },
    }


def repair_local_storage(user_id: int) -> dict[str, Any]:
    """备份后修复可确定的问题；孤立原图移动到恢复目录而不是删除。"""
    before = scan_local_storage()
    backup = create_backup(DB_PATH, ATTACHMENT_DIR, BACKUP_DIR, prefix="pre-repair", application_version=APP_VERSION)
    verify_backup(backup)
    missing_ids = [
        int(item["attachment_id"])
        for item in before["details"]["missing_attachment_records"]
    ]
    # 扫描详情最多50条，因此超过上限时重新查询所有缺失记录。
    if before["missing_attachment_records"] > len(missing_ids):
        with db() as conn:
            all_rows = conn.execute("SELECT id, file_path FROM attachments").fetchall()
        missing_ids = []
        root = ATTACHMENT_DIR.resolve()
        for row in all_rows:
            raw_path = str(row["file_path"] or "")
            path = try_resolve_stored_path(raw_path) if raw_path else None
            if path is None or root not in path.parents or not path.is_file():
                missing_ids.append(int(row["id"]))
    with db() as conn:
        for attachment_id in missing_ids:
            row = conn.execute(
                "SELECT defect_id, photo_type FROM attachments WHERE id = ?",
                (attachment_id,),
            ).fetchone()
            if not row:
                continue
            conn.execute("DELETE FROM attachments WHERE id = ?", (attachment_id,))
            add_defect_event(
                conn,
                int(row["defect_id"]),
                user_id,
                "修复无效附件",
                "",
                "",
                str(row["photo_type"] or ""),
            )
        audit(
            conn,
            user_id,
            "repair_storage",
            "system_tool",
            detail=f"恢复前备份：{backup.name}",
            before=before,
        )
    recovery_target = RECOVERY_DIR / f"orphaned-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    with db() as conn:
        current_rows = conn.execute("SELECT id, file_path FROM attachments").fetchall()
    current_ids = {int(row["id"]) for row in current_rows}
    current_references: set[Path] = set()
    for row in current_rows:
        if not row["file_path"]:
            continue
        path = try_resolve_stored_path(str(row["file_path"]))
        if path is not None and ATTACHMENT_DIR.resolve() in path.parents:
            current_references.add(path)
    orphan_paths = [
        path.resolve()
        for path in ATTACHMENT_DIR.rglob("*")
        if path.is_file() and path.resolve() not in current_references
    ] if ATTACHMENT_DIR.exists() else []
    moved = 0
    for source in orphan_paths:
        if ATTACHMENT_DIR.resolve() not in source.parents or not source.is_file():
            continue
        relative = source.relative_to(ATTACHMENT_DIR.resolve())
        target = recovery_target / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        moved += 1
    stale_thumbnail_deleted = 0
    for path in (THUMBNAIL_DIR.glob("*.jpg") if THUMBNAIL_DIR.exists() else []):
        try:
            attachment_id = int(path.stem)
        except ValueError:
            attachment_id = -1
        if attachment_id not in current_ids and path.is_file():
            path.unlink(missing_ok=True)
            stale_thumbnail_deleted += 1
    temp_result = cleanup_stale_temporary_files()
    return {
        "backup": backup.name,
        "removed_attachment_records": len(missing_ids),
        "moved_orphan_originals": moved,
        "deleted_stale_thumbnails": stale_thumbnail_deleted,
        **temp_result,
        "after": scan_local_storage(),
    }


class DatabaseConnection(sqlite3.Connection):
    """上下文结束时自动提交/回滚并关闭连接。"""

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool:
        try:
            return super().__exit__(exc_type, exc, traceback)
        finally:
            self.close()


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, factory=DatabaseConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def database_maintenance(*, analyze: bool = False) -> dict[str, Any]:
    """执行不会删除业务数据的 SQLite 健康检查与维护。"""
    started = time.perf_counter()
    conn = sqlite3.connect(DB_PATH, isolation_level=None)
    try:
        quick_check = str(conn.execute("PRAGMA quick_check").fetchone()[0])
        checkpoint = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        conn.execute("PRAGMA optimize")
        if analyze:
            conn.execute("ANALYZE")
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
    finally:
        conn.close()
    return {
        "ok": quick_check.lower() == "ok",
        "quick_check": quick_check,
        "checkpoint": list(checkpoint or ()),
        "analyzed": analyze,
        "database_bytes": page_count * page_size,
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        "checked_at": now_iso(),
    }


def backup_before_schema_upgrade() -> str:
    """检测数据库版本并在迁移前创建一致性备份。"""
    if not DB_PATH.is_file() or DB_PATH.stat().st_size == 0:
        return ""
    conn = sqlite3.connect(DB_PATH)
    try:
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        current = (
            int(conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0])
            if table
            else 0
        )
    finally:
        conn.close()
    if current > SCHEMA_VERSION:
        raise RuntimeError(
            f"数据库版本 {current} 高于软件支持版本 {SCHEMA_VERSION}，请使用更新的软件。"
        )
    if current == SCHEMA_VERSION:
        return ""
    output = create_backup(DB_PATH, ATTACHMENT_DIR, BACKUP_DIR, prefix="pre-upgrade", application_version=APP_VERSION)
    verify_backup(output)
    return output.name


def build_defect_baseline(
    values: dict[str, Any],
    *,
    package_type_name: Any = "",
    responsible_name: Any = "",
) -> dict[str, str]:
    """生成不可变的业务字段基线，不包含流程状态和系统时间。"""
    baseline = {key: str(values.get(key) or "").strip() for key, _ in DEFECT_BASELINE_FIELDS}
    baseline["package_type_name"] = str(package_type_name or values.get("package_type_name") or "").strip()
    baseline["responsible_name"] = str(responsible_name or values.get("responsible_name") or values.get("responsible_user_name") or "").strip()
    return baseline


def backfill_defect_baselines(conn: sqlite3.Connection) -> int:
    """旧数据只建立升级时快照，不伪装成原始文件解析结果。"""
    rows = conn.execute(
        """
        SELECT d.*, p.name AS package_type_name, u.display_name AS responsible_name
        FROM defects d
        LEFT JOIN package_types p ON p.id = d.package_type_id
        LEFT JOIN users u ON u.id = d.responsible_user_id
        WHERE COALESCE(d.source_baseline_json, '') = ''
        """
    ).fetchall()
    for row in rows:
        payload = build_defect_baseline(row_to_dict(row) or {})
        conn.execute(
            "UPDATE defects SET source_baseline_json = ?, baseline_kind = 'upgrade_snapshot' WHERE id = ?",
            (json.dumps(payload, ensure_ascii=False, sort_keys=True), row["id"]),
        )
    return len(rows)


def defect_field_differences(item: dict[str, Any]) -> list[dict[str, str]]:
    try:
        baseline = json.loads(str(item.get("source_baseline_json") or "{}"))
    except json.JSONDecodeError:
        baseline = {}
    if not isinstance(baseline, dict):
        baseline = {}
    result: list[dict[str, str]] = []
    for key, label in DEFECT_BASELINE_FIELDS:
        original = str(baseline.get(key) or "").strip()
        current = str(item.get(key) or "").strip()
        same_value = normalize_building_value(original) == normalize_building_value(current) if key == "building" else original == current
        if not same_value:
            result.append({"key": key, "label": label, "original": original, "current": current})
    return result


def init_db() -> None:
    ensure_dirs()
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS package_types (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS import_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_name TEXT NOT NULL,
                stored_file_path TEXT NOT NULL,
                package_type_id INTEGER,
                imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                total_rows INTEGER NOT NULL DEFAULT 0,
                success_rows INTEGER NOT NULL DEFAULT 0,
                issue_rows INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (package_type_id) REFERENCES package_types(id)
            );

            CREATE TABLE IF NOT EXISTS defects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id INTEGER NOT NULL,
                package_type_id INTEGER,
                source_file TEXT NOT NULL,
                source_sheet TEXT NOT NULL,
                source_row INTEGER NOT NULL,
                serial_no TEXT,
                inspection_date TEXT,
                inspector TEXT,
                building TEXT,
                floor TEXT,
                position TEXT,
                system_name TEXT,
                description TEXT,
                defect_level TEXT,
                missing_photo TEXT,
                rectification_photo TEXT,
                measure TEXT,
                completion_time TEXT,
                raw_status TEXT,
                normalized_status TEXT NOT NULL DEFAULT '未知',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (batch_id) REFERENCES import_batches(id) ON DELETE CASCADE,
                FOREIGN KEY (package_type_id) REFERENCES package_types(id)
            );

            CREATE TABLE IF NOT EXISTS attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                defect_id INTEGER NOT NULL,
                photo_type TEXT NOT NULL,
                source_ref TEXT,
                file_path TEXT,
                original_name TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (defect_id) REFERENCES defects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS import_issues (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id INTEGER,
                preview_token TEXT,
                source_sheet TEXT,
                source_row INTEGER,
                issue_type TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (batch_id) REFERENCES import_batches(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_defects_package ON defects(package_type_id);
            CREATE INDEX IF NOT EXISTS idx_defects_status ON defects(normalized_status);
            CREATE INDEX IF NOT EXISTS idx_defects_level ON defects(defect_level);
            CREATE INDEX IF NOT EXISTS idx_defects_location ON defects(building, floor);
            CREATE INDEX IF NOT EXISTS idx_defects_batch ON defects(batch_id);
            CREATE INDEX IF NOT EXISTS idx_attachments_defect ON attachments(defect_id);
            """
        )
        for name in DEFAULT_PACKAGE_TYPES:
            conn.execute("INSERT OR IGNORE INTO package_types(name) VALUES (?)", (name,))
        migrate(conn)
        for order, (name, keywords) in enumerate(DEFAULT_DEFECT_THEMES, 1):
            conn.execute(
                "INSERT OR IGNORE INTO defect_themes(name, keywords_json, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (name, json.dumps(keywords, ensure_ascii=False), order, now_iso(), now_iso()),
            )
        backfill_defect_baselines(conn)
        rows = conn.execute("SELECT id, building FROM defects WHERE COALESCE(building, '') <> ''").fetchall()
        for row in rows:
            normalized_building = normalize_building_value(row["building"])
            if normalized_building != str(row["building"] or ""):
                conn.execute("UPDATE defects SET building = ? WHERE id = ?", (normalized_building, row["id"]))


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def ledger_instance_id(conn: sqlite3.Connection) -> str:
    """返回随主台账迁移的稳定标识，用于拒绝跨台账结果包。"""
    row = conn.execute("SELECT value FROM app_settings WHERE key='ledger_instance_id'").fetchone()
    if row and str(row["value"] or "").strip():
        return str(row["value"]).strip()
    value = uuid.uuid4().hex
    conn.execute(
        "INSERT OR REPLACE INTO app_settings(key,value,updated_at) VALUES ('ledger_instance_id',?,?)",
        (value, now_iso()),
    )
    return value


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip().lower()
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[\\/_\-:：,，.。()（）\[\]【】]", "", text)
    return text


def display_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def normalize_building_value(value: Any) -> str:
    """统一栋号内的英文字母大小写，不改写中文、数字和原有分隔。"""
    return re.sub(r"[A-Za-z]+", lambda match: match.group(0).upper(), display_value(value))


def normalize_import_buildings(
    result: tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """让 Excel、CSV、PPT 的预览与入库共用栋号标准写法。"""
    sheets, records, issues = result
    for record in records:
        values = record.get("values") if isinstance(record, dict) else None
        if not isinstance(values, dict):
            continue
        values["building"] = normalize_building_value(values.get("building"))
        record["fingerprint"] = record_fingerprint(values)
    for sheet in sheets:
        for record in sheet.get("invalid_records", []) or []:
            values = record.get("values") if isinstance(record, dict) else None
            if isinstance(values, dict):
                values["building"] = normalize_building_value(values.get("building"))
    return sheets, records, issues


def parse_date_text(value: Any) -> tuple[str, bool]:
    if value is None or value == "":
        return "", True
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return "", True
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d"), True
        except ValueError:
            pass
    excel_like = re.match(r"^(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})日?$", text)
    if excel_like:
        y, m, d = [int(part) for part in excel_like.groups()]
        try:
            return date(y, m, d).isoformat(), True
        except ValueError:
            return text, False
    return text, False


def normalize_status(value: Any) -> str:
    text = normalize_text(value)
    if not text:
        return "新增"
    if any(token in text for token in ["待复查", "待验收", "待确认", "review"]):
        return "待复查"
    if any(token in text for token in ["已完成", "完成", "closed", "close", "done", "已关闭", "关闭", "销项"]):
        return "已关闭"
    if any(token in text for token in ["整改中", "处理中", "进行中", "inprogress", "pending"]):
        return "整改中"
    if any(token in text for token in ["未完成", "未整改", "open", "待整改", "待处理", "新增"]):
        return "新增"
    return "新增"


def is_data_record(values: dict[str, str]) -> bool:
    return bool(values.get("description", "").strip())


def is_candidate_record(values: dict[str, str]) -> bool:
    """判断是否像业务行，用于把缺少描述的行列为导入问题。"""
    keys = {
        "serial_no", "inspection_date", "building", "floor", "position", "system_name",
        "description", "defect_level", "responsible_unit", "responsible_user_name", "due_date"
    }
    return sum(1 for key in keys if values.get(key, "").strip()) >= 2


IMPORT_ISSUE_GUIDANCE = {
    "HEADER_NOT_FOUND": ("error", "展开字段映射，人工指定表头和问题描述列。"),
    "MAPPING_REVIEW_REQUIRED": ("error", "核对黄色字段映射，确认后重新解析。"),
    "REQUIRED_FIELD": ("error", "补充问题描述后纳入，或明确选择本次忽略。"),
    "PHOTO_MISSING": ("error", "源文件缺少对应图片；重新保存文件或取消该图片。"),
    "PHOTO_INVALID": ("error", "替换损坏或超限图片，再重新导入。"),
    "PHOTO_ASSIGNMENT_REVIEW": ("warning", "确认图片属于缺失照片还是整改照片。"),
    "PHOTO_ROW_INFERRED": ("warning", "核对跨行图片是否关联到正确记录。"),
    "PHOTO_ROW_UNMATCHED": ("warning", "检查图片锚点附近是否缺少有效问题描述。"),
    "PHOTO_UNREADABLE": ("warning", "单元格不是可读取附件；原文件中重新插入图片。"),
    "DATE_PARSE": ("warning", "按 YYYY-MM-DD 修正日期，或确认留空。"),
    "DATE_INFERRED_YEAR": ("warning", "原文补全年份后重试，或在预览中人工填写日期。"),
    "PERSON_UNCERTAIN": ("warning", "标题未使用巡检人标签，姓名保持留空，请人工确认。"),
    "PPT_PAGE_MERGED": ("warning", "核对本页多行内容合并成的一条缺失。"),
    "PPT_CONTEXT_CONFLICT": ("warning", "核对PPT标题、正文和文件名中的不同值，确认当前采用结果。"),
    "PPT_CONTEXT_INHERITED": ("info", "确认从文件名或首页标题继承的巡检人、日期适用于本页。"),
    "OTHER": ("info", "核对提示内容后再决定是否入库。"),
}


def group_import_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按工作表和问题类型汇总，补充严重程度和明确处理建议。"""
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for issue in issues:
        sheet = str(issue.get("sheet") or "未知来源")
        issue_type = str(issue.get("issue_type") or "OTHER")
        severity, action = IMPORT_ISSUE_GUIDANCE.get(issue_type, IMPORT_ISSUE_GUIDANCE["OTHER"])
        key = (sheet, issue_type)
        group = grouped.setdefault(
            key,
            {
                "sheet": sheet,
                "issue_type": issue_type,
                "severity": severity,
                "action": action,
                "count": 0,
                "items": [],
            },
        )
        group["count"] += 1
        if len(group["items"]) < 50:
            group["items"].append({"row": issue.get("row"), "message": str(issue.get("message") or "")})
    order = {"error": 0, "warning": 1, "info": 2}
    return sorted(grouped.values(), key=lambda item: (order.get(item["severity"], 9), item["sheet"], item["issue_type"]))


def record_fingerprint(values: dict[str, Any]) -> str:
    parts = [
        normalize_text(values.get(key))
        for key in ("inspection_date", "building", "floor", "position", "system_name", "description")
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def load_roundtrip_candidates(baseline_batch_id: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """读取下发基线和当前有效台账，用于保守匹配包商回传。"""
    with db() as conn:
        baseline = conn.execute(
            "SELECT d.* FROM defects d WHERE d.record_state='active' AND (d.batch_id=? OR EXISTS (SELECT 1 FROM contractor_baseline_items bi WHERE bi.baseline_batch_id=? AND bi.defect_id=d.id)) ORDER BY d.id",
            (baseline_batch_id, baseline_batch_id),
        ).fetchall()
        all_rows = conn.execute(
            "SELECT * FROM defects WHERE record_state='active' ORDER BY id"
        ).fetchall()
    return [row_to_dict(row) for row in baseline], [row_to_dict(row) for row in all_rows]


def build_roundtrip_preview(records: list[dict[str, Any]], baseline_batch_id: int) -> list[dict[str, Any]]:
    """构建逐行前后对比；整改图片列文字只作为备注，不能满足照片条件。"""
    baseline, global_rows = load_roundtrip_candidates(baseline_batch_id)
    by_id = {int(row["id"]): row for row in global_rows}
    output: list[dict[str, Any]] = []
    for record in records:
        match = match_return_record(record, baseline, global_rows)
        valid_rectification_photos = sum(
            1
            for image in record.get("preview_images", [])
            if image.get("valid") and image.get("photo_type") == "整改照片"
        )
        completeness = rectification_completeness(record.get("values") or {}, valid_rectification_photos)
        matched_id = match.get("matched_defect_id")
        matched = by_id.get(int(matched_id)) if matched_id else None
        default_action = "update" if match["match_type"] in {"baseline_exact", "global_exact"} else "ignore"
        output.append(
            {
                "record_key": record["record_key"],
                "sheet": record["sheet"],
                "row": record["row"],
                "values": record.get("values") or {},
                "match_type": match["match_type"],
                "matched_defect_id": matched_id,
                "match_score": match.get("score") or 0,
                "candidates": match.get("candidates") or [],
                "default_action": default_action,
                "completeness": completeness,
                "source_changes": source_field_changes(record.get("values") or {}, matched),
                "matched_status": str((matched or {}).get("normalized_status") or ""),
                "matched_description": str((matched or {}).get("description") or ""),
                "images": [dict(image) for image in record.get("preview_images", [])],
            }
        )
    return output

def rectification_evidence_for_defect(conn: sqlite3.Connection, row: Any) -> dict[str, Any]:
    """统一计算已入库缺失的整改证据，避免页面与状态流转出现两套判断。"""
    item = row_to_dict(row) or {}
    photo_count = int(conn.execute(
        "SELECT COUNT(*) FROM attachments WHERE defect_id=? AND photo_type='整改照片'",
        (int(item.get("id") or 0),),
    ).fetchone()[0])
    return rectification_completeness(item, photo_count)


def evidence_event_metadata(evidence: dict[str, Any], *, source: str, source_file: str = "") -> dict[str, Any]:
    """将证据摘要写进既有事件元数据，保持数据库结构和导出兼容。"""
    return {
        "submission_source": source,
        "source_file": source_file,
        "evidence_type": evidence.get("evidence_type", "none"),
        "evidence_sources": evidence.get("evidence_sources", []),
        "evidence_summary": evidence.get("evidence_summary", ""),
        "photo_count": evidence.get("valid_rectification_photo_count", 0),
    }

def find_quick_duplicate_candidates(
    conn: sqlite3.Connection,
    clean: dict[str, Any],
    *,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """保守筛选快速录入疑似重复项；只提示，不替代人工判断。"""
    values = {key: clean.get(key, "") for key in FIELD_KEYS}
    fingerprint = record_fingerprint(values)
    filters = ["record_fingerprint = ?"]
    params: list[Any] = [fingerprint]
    for key in ("building", "floor", "position", "system_name"):
        value = str(clean.get(key) or "").strip()
        if value:
            filters.append(f"{key} = ? COLLATE NOCASE")
            params.append(value)
    description = str(clean.get("description") or "").strip()
    if description:
        filters.append("description = ? COLLATE NOCASE")
        params.append(description)
    rows = conn.execute(
        f"""
        SELECT id, record_fingerprint, normalized_status, defect_level, building, floor,
               position, system_name, description, responsible_unit, due_date, updated_at
        FROM defects
        WHERE record_state = 'active' AND ({' OR '.join(filters)})
        ORDER BY CASE WHEN record_fingerprint = ? THEN 0 ELSE 1 END, updated_at DESC, id DESC
        LIMIT 500
        """,
        [*params, fingerprint],
    ).fetchall()

    target_description = normalize_text(description)[:4000]
    target_fields = {
        key: normalize_text(clean.get(key))
        for key in ("building", "floor", "position", "system_name")
        if normalize_text(clean.get(key))
    }
    labels = {"building": "栋号", "floor": "楼层", "position": "位置", "system_name": "系统"}
    candidates: list[dict[str, Any]] = []
    for row in rows:
        candidate_description = normalize_text(row["description"])[:4000]
        description_similarity = SequenceMatcher(None, target_description, candidate_description).ratio()
        matches: list[str] = []
        conflicts = 0
        for key, target_value in target_fields.items():
            candidate_value = normalize_text(row[key])
            if not candidate_value:
                continue
            if candidate_value == target_value:
                matches.append(labels[key])
            else:
                conflicts += 1
        exact = row["record_fingerprint"] == fingerprint
        same_description = bool(target_description) and target_description == candidate_description
        long_enough = min(len(target_description), len(candidate_description)) >= 6
        similar = long_enough and description_similarity >= 0.86
        include = exact
        if not include and same_description:
            include = (not target_fields) or (bool(matches) and conflicts <= 1)
        if not include and similar:
            include = len(matches) >= 2 and conflicts <= 1
        if not include:
            continue
        reasons = []
        if exact:
            reasons.append("日期、位置、系统和问题一致")
        elif same_description:
            reasons.append("问题描述一致")
        else:
            reasons.append(f"问题描述相似 {round(description_similarity * 100)}%")
        if matches:
            reasons.append("、".join(matches) + "一致")
        score = 100 if exact else min(99, round(description_similarity * 70 + min(len(matches), 3) * 10))
        candidates.append(
            {
                "id": int(row["id"]),
                "status": row["normalized_status"] or "",
                "defect_level": row["defect_level"] or "",
                "building": row["building"] or "",
                "floor": row["floor"] or "",
                "position": row["position"] or "",
                "system_name": row["system_name"] or "",
                "description": row["description"] or "",
                "responsible_unit": row["responsible_unit"] or "",
                "due_date": row["due_date"] or "",
                "match_type": "exact" if exact else "similar",
                "score": score,
                "reasons": reasons,
            }
        )
    candidates.sort(key=lambda item: (item["match_type"] != "exact", -item["score"], -item["id"]))
    return candidates[:limit]


def build_alias_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for field in STANDARD_FIELDS:
        for alias in [field["label"], *field["aliases"]]:
            index[normalize_text(alias)] = field["key"]
    return index


ALIAS_INDEX = build_alias_index()


def match_header(value: Any) -> str | None:
    text = normalize_text(value)
    if not text:
        return None
    if text in ALIAS_INDEX:
        return ALIAS_INDEX[text]
    for alias, key in ALIAS_INDEX.items():
        if alias and (alias in text or text in alias):
            return key
    return None


def get_package_types(include_inactive: bool = True) -> list[dict[str, Any]]:
    with db() as conn:
        sql = "SELECT id, name, active FROM package_types"
        if not include_inactive:
            sql += " WHERE active = 1"
        rows = conn.execute(sql + " ORDER BY active DESC, id").fetchall()
    return [row_to_dict(row) for row in rows if row is not None]


def get_lookup_values(include_inactive: bool = False) -> dict[str, list[dict[str, Any]]]:
    grouped = {key: [] for key in LOOKUP_CATEGORIES}
    with db() as conn:
        sql = "SELECT id, category, value, active, sort_order FROM lookup_values"
        params: list[Any] = []
        if not include_inactive:
            sql += " WHERE active = 1"
        rows = conn.execute(sql + " ORDER BY category, active DESC, sort_order, value").fetchall()
    for row in rows:
        if row["category"] in grouped:
            grouped[row["category"]].append(row_to_dict(row))
    return grouped


def clean_quick_preference(value: Any) -> dict[str, str]:
    """只保留快速录入字段，避免把任意大对象写入个人偏好。"""
    if not isinstance(value, dict):
        return {}
    allowed = {
        "package_type_id", "building", "floor", "position", "system_name",
        "description", "defect_level", "responsible_unit", "responsible_user_id", "due_date",
    }
    return {
        key: str(value.get(key) or "").strip()[:1000 if key == "description" else 200]
        for key in allowed
        if key in value
    }


def get_user_preferences(user_id: int) -> dict[str, dict[str, str]]:
    result = {"quick_draft": {}, "quick_recent": {}}
    with db() as conn:
        rows = conn.execute(
            "SELECT key, value_json FROM user_preferences WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    for row in rows:
        if row["key"] in QUICK_PREFERENCE_KEYS:
            try:
                result[row["key"]] = clean_quick_preference(json.loads(row["value_json"]))
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
    return result


def set_user_preference(conn: sqlite3.Connection, user_id: int, key: str, value: Any) -> None:
    if key not in QUICK_PREFERENCE_KEYS:
        raise ValueError("偏好项无效。")
    clean = clean_quick_preference(value)
    conn.execute(
        "INSERT INTO user_preferences(user_id, key, value_json, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id, key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
        (user_id, key, json.dumps(clean, ensure_ascii=False), now_iso()),
    )


def clean_saved_defect_views(value: Any) -> list[dict[str, Any]]:
    """校验个人台账视图，避免把任意查询条件写入数据库。"""
    if not isinstance(value, list):
        return []
    allowed_statuses = {"", *WORKFLOW_STATUSES}
    allowed_states = {"active", "void", "merged", "all"}
    allowed_quick = {"", "新增", "整改中", "待复查", "overdue", "A"}
    result: list[dict[str, Any]] = []
    names: set[str] = set()
    for raw in value[:20]:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()[:30]
        normalized_name = name.casefold()
        if not name or normalized_name in names:
            continue
        filters = raw.get("filters") if isinstance(raw.get("filters"), dict) else {}
        package_type_id = str(filters.get("package_type_id") or "").strip()
        status = str(filters.get("status") or "").strip()
        record_state = str(filters.get("record_state") or "active").strip()
        quick_filter = str(filters.get("quick_filter") or "").strip()
        page_size = int(filters.get("page_size") or 50) if str(filters.get("page_size") or "50").isdigit() else 50
        clean_filters = {
            "package_type_id": package_type_id if not package_type_id or package_type_id.isdigit() else "",
            "status": status if status in allowed_statuses else "",
            "record_state": record_state if record_state in allowed_states else "active",
            "building": str(filters.get("building") or "").strip()[:100],
            "system_name": str(filters.get("system_name") or "").strip()[:100],
            "keyword": str(filters.get("keyword") or "").strip()[:100],
            "quick_filter": quick_filter if quick_filter in allowed_quick else "",
            "page_size": page_size if page_size in {10, 20, 50, 100, 200} else 50,
        }
        result.append({"id": str(raw.get("id") or uuid.uuid4().hex)[:32], "name": name, "filters": clean_filters})
        names.add(normalized_name)
    return result


def get_saved_defect_views(user_id: int) -> list[dict[str, Any]]:
    with db() as conn:
        row = conn.execute(
            "SELECT value_json FROM user_preferences WHERE user_id=? AND key=?",
            (user_id, SAVED_DEFECT_VIEWS_KEY),
        ).fetchone()
    if not row:
        return []
    try:
        return clean_saved_defect_views(json.loads(row["value_json"]))
    except (TypeError, ValueError, json.JSONDecodeError):
        return []


def save_saved_defect_views(conn: sqlite3.Connection, user_id: int, value: Any) -> list[dict[str, Any]]:
    clean = clean_saved_defect_views(value)
    conn.execute(
        "INSERT INTO user_preferences(user_id,key,value_json,updated_at) VALUES (?,?,?,?) "
        "ON CONFLICT(user_id,key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
        (user_id, SAVED_DEFECT_VIEWS_KEY, json.dumps(clean, ensure_ascii=False), now_iso()),
    )
    return clean


def get_efficiency_settings() -> dict[str, Any]:
    with db() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key=?", (EFFICIENCY_SETTINGS_KEY,)).fetchone()
    try:
        payload = json.loads(row["value"]) if row else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        payload = {}
    raw_days = payload.get("due_days") if isinstance(payload, dict) and isinstance(payload.get("due_days"), dict) else {}
    due_days = {}
    for level, default in DEFAULT_DUE_DAYS.items():
        try:
            due_days[level] = max(0, min(365, int(raw_days.get(level, default))))
        except (TypeError, ValueError):
            due_days[level] = default
    return {"due_days": due_days}


def save_efficiency_settings(conn: sqlite3.Connection, value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not isinstance(value.get("due_days"), dict):
        raise ValueError("等级完成期限配置无效。")
    due_days: dict[str, int] = {}
    for level in DEFAULT_DUE_DAYS:
        try:
            days = int(value["due_days"].get(level))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{level}级期限必须是整数。") from exc
        if not 0 <= days <= 365:
            raise ValueError(f"{level}级期限必须在0至365天之间。")
        due_days[level] = days
    clean = {"due_days": due_days}
    conn.execute(
        "INSERT INTO app_settings(key,value,updated_at) VALUES (?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
        (EFFICIENCY_SETTINGS_KEY, json.dumps(clean, ensure_ascii=False), now_iso()),
    )
    return clean

def get_local_ai_settings() -> dict[str, Any]:
    with db() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key=?", (LOCAL_AI_SETTINGS_KEY,)).fetchone()
    try:
        payload = json.loads(row["value"]) if row else dict(DEFAULT_LOCAL_AI_CONFIG)
        return clean_local_ai_config(payload)
    except (TypeError, ValueError, json.JSONDecodeError, LocalAIError):
        # 配置损坏时回到关闭状态，不能因为可选AI接口阻断台账启动。
        return dict(DEFAULT_LOCAL_AI_CONFIG)


def save_local_ai_settings(conn: sqlite3.Connection, value: Any) -> dict[str, Any]:
    clean = clean_local_ai_config(value)
    conn.execute(
        "INSERT INTO app_settings(key,value,updated_at) VALUES (?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
        (LOCAL_AI_SETTINGS_KEY, json.dumps(clean, ensure_ascii=False), now_iso()),
    )
    return clean

def sheet_header_signature(headers: list[Any]) -> str:
    normalized = [normalize_text(value) for value in headers]
    return hashlib.sha256(json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def get_import_mapping_profiles(user_id: int) -> dict[str, dict[str, Any]]:
    with db() as conn:
        row = conn.execute(
            "SELECT value_json FROM user_preferences WHERE user_id = ? AND key = ?",
            (user_id, IMPORT_MAPPING_PROFILE_KEY),
        ).fetchone()
    if not row:
        return {}
    try:
        payload = json.loads(row["value_json"])
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    clean: dict[str, dict[str, Any]] = {}
    for signature, profile in payload.items():
        if not re.fullmatch(r"[a-f0-9]{64}", str(signature)) or not isinstance(profile, dict):
            continue
        mapping = normalize_mapping_override({"sheet": profile.get("mapping")}).get("sheet", {})
        if mapping:
            clean[str(signature)] = {"mapping": mapping, "updated_at": str(profile.get("updated_at") or "")}
    return clean


def suggested_import_mappings(user_id: int, sheets: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    profiles = get_import_mapping_profiles(user_id)
    result: dict[str, dict[str, int]] = {}
    for sheet in sheets:
        headers = sheet.get("headers") or []
        if not headers:
            continue
        profile = profiles.get(sheet_header_signature(headers))
        if profile:
            result[sheet["sheet"]] = dict(profile["mapping"])
    return result


def save_import_mapping_profiles(
    conn: sqlite3.Connection,
    user_id: int,
    sheets: list[dict[str, Any]],
    mapping: dict[str, dict[str, int]],
) -> None:
    row = conn.execute(
        "SELECT value_json FROM user_preferences WHERE user_id = ? AND key = ?",
        (user_id, IMPORT_MAPPING_PROFILE_KEY),
    ).fetchone()
    try:
        profiles = json.loads(row["value_json"]) if row else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        profiles = {}
    if not isinstance(profiles, dict):
        profiles = {}
    for sheet in sheets:
        headers = sheet.get("headers") or []
        sheet_mapping = mapping.get(sheet["sheet"], {})
        if not headers or not sheet_mapping:
            continue
        signature = sheet_header_signature(headers)
        profiles[signature] = {"mapping": sheet_mapping, "updated_at": now_iso()}
    ordered = sorted(profiles.items(), key=lambda item: str(item[1].get("updated_at") or ""), reverse=True)[:20]
    payload = dict(ordered)
    conn.execute(
        "INSERT INTO user_preferences(user_id, key, value_json, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id, key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
        (user_id, IMPORT_MAPPING_PROFILE_KEY, json.dumps(payload, ensure_ascii=False), now_iso()),
    )


def get_ppt_layout_profiles(user_id: int) -> dict[str, dict[str, Any]]:
    """读取当前用户已确认的 PPT 版式建议；只保存结构，不保存业务内容。"""
    with db() as conn:
        row = conn.execute(
            "SELECT value_json FROM user_preferences WHERE user_id = ? AND key = ?",
            (user_id, PPT_LAYOUT_PROFILE_KEY),
        ).fetchone()
    try:
        payload = json.loads(row["value_json"]) if row else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        str(signature): profile
        for signature, profile in payload.items()
        if re.fullmatch(r"[a-f0-9]{64}", str(signature)) and isinstance(profile, dict)
    }


def save_ppt_layout_profiles(conn: sqlite3.Connection, user_id: int, profiles: list[dict[str, Any]]) -> int:
    """人工确认后保存最多 20 个本机 PPT 版式，不影响既有导入映射。"""
    row = conn.execute(
        "SELECT value_json FROM user_preferences WHERE user_id = ? AND key = ?",
        (user_id, PPT_LAYOUT_PROFILE_KEY),
    ).fetchone()
    try:
        stored = json.loads(row["value_json"]) if row else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    count = 0
    for profile in profiles:
        signature = str(profile.get("signature") or "")
        if not re.fullmatch(r"[a-f0-9]{64}", signature):
            continue
        fields = profile.get("fields") if isinstance(profile.get("fields"), dict) else {}
        # 不保存问题描述、姓名、日期等业务值，只保存字段来源/坐标关系。
        clean_fields = {
            str(key): {
                "source": str(item.get("source") or "")[:40],
                "anchor": item.get("anchor") if isinstance(item.get("anchor"), dict) else {},
            }
            for key, item in fields.items()
            if key in FIELD_BY_KEY and isinstance(item, dict)
        }
        if not clean_fields:
            continue
        stored[signature] = {"fields": clean_fields, "updated_at": now_iso()}
        count += 1
    ordered = sorted(stored.items(), key=lambda item: str(item[1].get("updated_at") or ""), reverse=True)[:20]
    conn.execute(
        "INSERT INTO user_preferences(user_id, key, value_json, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id, key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
        (user_id, PPT_LAYOUT_PROFILE_KEY, json.dumps(dict(ordered), ensure_ascii=False), now_iso()),
    )
    return count

def guess_package_type(file_name: str) -> dict[str, Any] | None:
    normalized_name = normalize_text(Path(file_name).stem)
    package_types = get_package_types(include_inactive=False)
    for package in package_types:
        if normalize_text(package["name"]) in normalized_name:
            return package
    parts = re.split(r"[-_—\s]+", Path(file_name).stem)
    for part in reversed(parts):
        cleaned = part.strip()
        if not cleaned:
            continue
        for package in package_types:
            if normalize_text(cleaned) == normalize_text(package["name"]):
                return package
    return None


def safe_filename(name: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1F]', "_", name).strip(". ")
    return stem or "file"


def unique_path(directory: Path, name: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    base = safe_filename(Path(name).stem)
    suffix = Path(name).suffix
    candidate = directory / f"{base}{suffix}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{base}-{counter}{suffix}"
        counter += 1
    return candidate


def excel_import_parser() -> ExcelImportParser:
    """构造无全局状态的Excel解析器，供Excel、CSV和PPT表格识别共用。"""
    return ExcelImportParser(
        fields=STANDARD_FIELDS,
        photo_fields=PHOTO_FIELDS,
        normalize_text=normalize_text,
        display_value=display_value,
        parse_date_text=parse_date_text,
        normalize_status=normalize_status,
        is_data_record=is_data_record,
        is_candidate_record=is_candidate_record,
        record_fingerprint=record_fingerprint,
    )


def score_header_candidates(value: Any) -> list[dict[str, Any]]:
    return excel_import_parser().score_header_candidates(value)


def analyze_header_rows(rows: list[list[Any]]) -> dict[str, Any]:
    return excel_import_parser().analyze_header_rows(rows)


def find_header_row(rows: list[list[Any]]) -> tuple[int | None, dict[str, int]]:
    return excel_import_parser().find_header_row(rows)


def normalize_mapping_override(mapping_override: dict[str, Any] | None) -> dict[str, dict[str, int]]:
    return excel_import_parser().normalize_mapping_override(mapping_override)


def workbook_rows(path: Path, mapping_override: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    return excel_import_parser().workbook_rows(path, mapping_override)


def csv_rows(path: Path, mapping_override: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    return excel_import_parser().csv_rows(path, mapping_override)


# PPT 解析由 importers.ppt_parser 承担；此处仅注入台账字段与校验规则，避免解析模块依赖 HTTP 入口。
configure_ppt_parser({
    "display_value": display_value,
    "normalize_text": normalize_text,
    "ALIAS_INDEX": ALIAS_INDEX,
    "FIELD_BY_KEY": FIELD_BY_KEY,
    "STANDARD_FIELDS": STANDARD_FIELDS,
    "FIELD_KEYS": FIELD_KEYS,
    "MAX_PPT_SLIDES": MAX_PPT_SLIDES,
    "MAX_PPT_SHAPES_PER_SLIDE": MAX_PPT_SHAPES_PER_SLIDE,
    "MAX_PPT_TEXT_PER_SLIDE": MAX_PPT_TEXT_PER_SLIDE,
    "MAX_PPT_IMAGES_PER_SLIDE": MAX_PPT_IMAGES_PER_SLIDE,
    "normalize_mapping_override": normalize_mapping_override,
    "find_header_row": find_header_row,
    "match_header": match_header,
    "parse_date_text": parse_date_text,
    "normalize_status": normalize_status,
    "is_data_record": is_data_record,
    "is_candidate_record": is_candidate_record,
    "record_fingerprint": record_fingerprint,
})

def parse_source_file(
    path: Path, mapping_override: dict[str, Any] | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        result = workbook_rows(path, mapping_override)
    elif suffix == ".csv":
        result = csv_rows(path, mapping_override)
    elif suffix == ".pptx":
        result = pptx_rows(path, mapping_override)
    else:
        raise ValueError("仅支持 .xlsx、.xlsm、.csv、.pptx 文件。")
    return normalize_import_buildings(result)


def save_image_bytes(image: Any, output_path: Path) -> bool:
    try:
        if isinstance(image, bytes):
            data = image
        elif isinstance(image, dict) and isinstance(image.get("blob"), bytes):
            data = image["blob"]
        elif hasattr(image, "blob"):
            data = image.blob
        else:
            data = image._data()
        output_path.write_bytes(data)
        return True
    except Exception:
        return False


def extract_images_for_commit(path: Path) -> dict[tuple[str, int], Any]:
    """一次读取源文件内全部图片，同一来源的多张图片按各自序号保留。"""
    suffix = path.suffix.lower()
    images: dict[tuple[str, int], Any] = {}
    if suffix in {".xlsx", ".xlsm"}:
        wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
        for ws in wb.worksheets:
            for index, image in enumerate(getattr(ws, "_images", []), start=1):
                images[(ws.title, index)] = image
        return images
    if suffix == ".pptx":
        presentation = Presentation(str(path))
        for slide_index, slide in enumerate(presentation.slides, start=1):
            for image_index, image in enumerate(collect_ppt_images(slide.shapes), start=1):
                images[(f"PPT第{slide_index}页", image_index)] = image
    return images


def get_workbook_image(path: Path, sheet_name: str, image_index: int) -> Any | None:
    if path.suffix.lower() not in {".xlsx", ".xlsm"}:
        return None
    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    if sheet_name not in wb.sheetnames:
        return None
    ws = wb[sheet_name]
    images = getattr(ws, "_images", [])
    if 1 <= image_index <= len(images):
        return images[image_index - 1]
    return None


def embedded_image_bytes(image: Any) -> bytes:
    if isinstance(image, bytes):
        return image
    if isinstance(image, dict) and isinstance(image.get("blob"), bytes):
        return image["blob"]
    if hasattr(image, "blob"):
        return image.blob
    return image._data()


def create_import_preview_thumbnail(image: Any, output: Path) -> dict[str, Any]:
    """验证嵌入图片并生成仅供导入预览使用的JPEG缩略图。"""
    raw = embedded_image_bytes(image)
    if not raw or len(raw) > MAX_PHOTO_BYTES:
        raise ValueError("图片为空或超过10 MB。")
    try:
        source = Image.open(io.BytesIO(raw))
        source.verify()
        source = Image.open(io.BytesIO(raw))
    except Exception as exc:
        raise ValueError("图片内容损坏或格式无法识别。") from exc
    width, height = source.size
    if width * height > 25_000_000:
        raise ValueError("图片像素超过2500万。")
    image_format = (source.format or "").upper()
    if image_format not in {"JPEG", "PNG", "WEBP"}:
        raise ValueError(f"暂不支持{image_format or '未知'}图片格式。")
    source = ImageOps.exif_transpose(source)
    source.thumbnail((360, 260), Image.Resampling.LANCZOS)
    if source.mode not in {"RGB", "L"}:
        background = Image.new("RGB", source.size, "white")
        if "A" in source.getbands():
            background.paste(source, mask=source.getchannel("A"))
        else:
            background.paste(source)
        source = background
    elif source.mode == "L":
        source = source.convert("RGB")
    output.parent.mkdir(parents=True, exist_ok=True)
    source.save(output, format="JPEG", quality=76, optimize=True)
    return {"size_bytes": len(raw), "width": width, "height": height, "format": image_format}


def import_image_identity(sheet: str, row: Any, image_index: Any) -> str:
    return f"{sheet}\x1f{int(row)}\x1f{int(image_index)}"


def import_record_key(sheet: str, row: Any) -> str:
    return hashlib.sha256(f"{sheet}\x1f{int(row)}".encode("utf-8")).hexdigest()[:24]


def load_json_body(handler: SimpleHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    if length > MAX_JSON_BYTES:
        raise AppError("请求内容超过 2 MB 限制。", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
    raw = handler.rfile.read(length) if length else b"{}"
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8"))


def normalize_term_aliases(values: Any) -> list[str]:
    """规范缺失词只描述问题现象；同义词用于建议，不改写原描述。"""
    return normalize_theme_keywords(values)[:20]


def get_defect_terms(include_inactive: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT dt.id, dt.theme_id, dt.name, dt.aliases_json, dt.active, dt.sort_order, th.name AS theme_name FROM defect_terms dt JOIN defect_themes th ON th.id=dt.theme_id"
    if not include_inactive:
        sql += " WHERE dt.active=1 AND th.active=1"
    sql += " ORDER BY dt.active DESC, th.sort_order, dt.sort_order, dt.name"
    with db() as conn:
        rows = conn.execute(sql).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        item = row_to_dict(row) or {}
        try:
            item["aliases"] = normalize_term_aliases(json.loads(str(item.get("aliases_json") or "[]")))
        except (TypeError, ValueError, json.JSONDecodeError):
            item["aliases"] = []
        item.pop("aliases_json", None)
        result.append(item)
    return result


def suggest_defect_term(values: dict[str, Any], terms: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    description = normalize_text(values.get("description") or "")
    if not description:
        return {"id": None, "name": "未确认", "source": "unclassified", "confidence": "none", "hits": []}
    candidates: list[dict[str, Any]] = []
    # 防止把系统、包商、栋号或责任主体的名称误作“缺失词”。
    protected_values = {normalize_text(values.get(key) or "") for key in ("building", "floor", "position", "system_name", "contractor_name", "responsible_unit")}
    protected_values.discard("")
    for term in terms if terms is not None else get_defect_terms():
        words = [str(term.get("name") or ""), *(term.get("aliases") or [])]
        hits = [word for word in words if normalize_text(word) and normalize_text(word) not in protected_values and normalize_text(word) in description]
        if hits:
            candidates.append({"id": int(term["id"]), "name": str(term["name"]), "theme_id": int(term["theme_id"]), "theme_name": str(term["theme_name"]), "hits": hits})
    if not candidates:
        return {"id": None, "name": "未确认", "source": "unclassified", "confidence": "none", "hits": []}
    candidates.sort(key=lambda item: (-len(item["hits"]), -max(map(len, item["hits"])), item["name"]))
    chosen = candidates[0]
    return {**chosen, "source": "rule_suggestion", "confidence": "high" if len(chosen["hits"]) >= 2 else "medium", "candidates": candidates[:3]}


def effective_term_for_row(row: dict[str, Any], terms: list[dict[str, Any]]) -> dict[str, Any]:
    if row.get("defect_term_id") and row.get("defect_term_name"):
        return {"id": int(row["defect_term_id"]), "name": str(row["defect_term_name"]), "theme_id": row.get("defect_theme_id"), "theme_name": str(row.get("defect_theme_name") or ""), "source": str(row.get("term_source") or "manual"), "confidence": "confirmed", "hits": []}
    return suggest_defect_term(row, terms)


def get_import_templates(include_inactive: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT id,name,version,active,file_name,file_sha256,definition_json,created_at,updated_at FROM import_templates"
    if not include_inactive:
        sql += " WHERE active=1"
    sql += " ORDER BY active DESC,name COLLATE NOCASE,version DESC"
    with db() as conn:
        rows = conn.execute(sql).fetchall()
    result=[]
    for row in rows:
        item=row_to_dict(row) or {}
        try:
            definition=json.loads(str(item.pop("definition_json") or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            definition={}
        item["sheet_count"]=len(definition.get("sheets") or [])
        item["definition"]=definition
        result.append(item)
    return result


def template_mapping_for_sheets(template: dict[str, Any], sheets: list[dict[str, Any]]) -> tuple[dict[str, dict[str, int]], str]:
    definition=template.get("definition") if isinstance(template.get("definition"),dict) else {}
    expected=definition.get("sheets") if isinstance(definition.get("sheets"),list) else []
    by_name={str(item.get("sheet") or ""):item for item in expected if isinstance(item,dict)}
    mapping: dict[str,dict[str,int]]={}
    for sheet in sheets:
        configured=by_name.get(str(sheet.get("sheet") or ""))
        if not configured or sheet_header_signature(sheet.get("headers") or []) != str(configured.get("header_signature") or ""):
            return {}, f"工作表或表头与样表“{template.get('name')} V{template.get('version')}”不一致"
        candidate=normalize_mapping_override({"sheet": configured.get("mapping")}).get("sheet",{})
        if candidate:
            mapping[str(sheet["sheet"])]=candidate
    if not mapping:
        return {}, "样表未保存可用字段映射"
    return mapping, ""


def get_defect_themes(include_inactive: bool = False) -> list[dict[str, Any]]:
    """读取受控主题及规则词；规则只辅助归类，绝不改写原问题描述。"""
    sql = "SELECT id, name, keywords_json, active, sort_order, updated_at FROM defect_themes"
    if not include_inactive:
        sql += " WHERE active=1"
    sql += " ORDER BY active DESC, sort_order, name"
    with db() as conn:
        rows = conn.execute(sql).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        item = row_to_dict(row) or {}
        try:
            keywords = json.loads(str(item.get("keywords_json") or "[]"))
        except json.JSONDecodeError:
            keywords = []
        item["keywords"] = [str(value).strip() for value in keywords if str(value).strip()][:30]
        item.pop("keywords_json", None)
        result.append(item)
    return result


def normalize_theme_keywords(values: Any) -> list[str]:
    """接收逗号或换行分隔规则词，限制长度以避免规则失控。"""
    if isinstance(values, list):
        raw_values = values
    else:
        raw_values = re.split(r"[,，\n\r]+", str(values or ""))
    result: list[str] = []
    for raw in raw_values:
        value = re.sub(r"\s+", "", str(raw or "")).strip()
        if not value or len(value) > 60 or value in result:
            continue
        result.append(value)
    return result[:30]


def suggest_defect_theme(values: dict[str, Any], themes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """按原问题描述命中规则词，返回可解释候选；低置信仅供人工确认。"""
    description = normalize_text(values.get("description") or "")
    if not description:
        return {"id": None, "name": "未归类", "source": "unclassified", "confidence": "none", "hits": []}
    candidates: list[dict[str, Any]] = []
    for theme in themes if themes is not None else get_defect_themes():
        hits = [word for word in theme.get("keywords", []) if normalize_text(word) and normalize_text(word) in description]
        if hits:
            candidates.append({"id": int(theme["id"]), "name": str(theme["name"]), "hits": hits})
    if not candidates:
        return {"id": None, "name": "未归类", "source": "unclassified", "confidence": "none", "hits": []}
    candidates.sort(key=lambda item: (-len(item["hits"]), -max(map(len, item["hits"])), item["name"]))
    chosen = candidates[0]
    confidence = "high" if len(chosen["hits"]) >= 2 else "medium"
    return {**chosen, "source": "rule_suggestion", "confidence": confidence, "candidates": candidates[:3]}


def effective_theme_for_row(row: dict[str, Any], themes: list[dict[str, Any]]) -> dict[str, Any]:
    """优先人工确认；未确认时仅返回规则建议，不把建议伪装成事实分类。"""
    if row.get("defect_theme_id") and row.get("defect_theme_name"):
        return {"id": int(row["defect_theme_id"]), "name": str(row["defect_theme_name"]), "source": str(row.get("theme_source") or "manual"), "confidence": "confirmed", "hits": []}
    return suggest_defect_theme(row, themes)


def build_query(filters: dict[str, Any], include_order: bool = True) -> tuple[str, list[Any]]:
    """兼容旧路由：查询规则在 ledger_query，主题由应用层提供。"""
    return build_ledger_query(
        filters,
        include_order=include_order,
        theme_provider=get_defect_themes,
    )


def apply_dashboard_scope(
    filters: dict[str, Any],
    scope: str,
    *,
    today: date | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """为总览统一应用“全部/本周/自定义”范围，避免各卡片口径不一致。"""
    requested = str(scope or "").strip()
    normalized = requested if requested in {"week", "custom"} else "all"
    scoped_filters = dict(filters)
    if normalized == "all":
        return scoped_filters, {
            "key": "all",
            "label": "全部记录",
            "overrides_manual_date": False,
        }
    if normalized == "custom":
        date_from = dashboard_date(scoped_filters.get("date_from"))
        date_to = dashboard_date(scoped_filters.get("date_to"))
        if date_from is None or date_to is None:
            raise ValueError("自定义统计范围需要同时填写开始日期和结束日期。")
        if date_from > date_to:
            raise ValueError("自定义结束日期不能早于开始日期。")
        scoped_filters["date_from"] = date_from.isoformat()
        scoped_filters["date_to"] = date_to.isoformat()
        return scoped_filters, {
            "key": "custom",
            "label": f"自定义（{date_from.isoformat()} 至 {date_to.isoformat()}）",
            "overrides_manual_date": False,
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
        }
    current = today or date.today()
    week_start = current - timedelta(days=current.weekday())
    has_manual_date = bool(scoped_filters.get("date_from") or scoped_filters.get("date_to"))
    # 本周范围是总览的主口径，明确覆盖下方的手工巡检日期，防止同页指标彼此矛盾。
    scoped_filters["date_from"] = week_start.isoformat()
    scoped_filters["date_to"] = current.isoformat()
    return scoped_filters, {
        "key": "week",
        "label": f"本周（{week_start.isoformat()} 至 {current.isoformat()}）",
        "overrides_manual_date": has_manual_date,
        "date_from": week_start.isoformat(),
        "date_to": current.isoformat(),
    }


def normalize_dashboard_keyword_text(value: Any) -> str:
    """保留工程构件全称；例如将“U 型卡”统一为“U型卡”，不输出无意义的“型卡”。"""
    return re.sub(r"(?i)u\s*型\s*卡", "U型卡", str(value or ""))


def dashboard_keywords(records: list[dict[str, Any]], limit: int = 10) -> list[dict[str, Any]]:
    """本地提取高频中文短语，按涉及记录数排序，不依赖在线分词服务。"""
    occurrences: dict[str, set[int]] = defaultdict(set)
    for row in records:
        defect_id = int(row["id"])
        description = normalize_dashboard_keyword_text(row.get("description") or "")
        # 构件完整词优先保留，例如“U型卡”；不让普通 n-gram 将其挤出展示范围。
        for component in DASHBOARD_PROTECTED_COMPONENT_PATTERN.findall(description):
            occurrences[component.upper()].add(defect_id)
        for chunk in re.findall(r"[一-鿿A-Za-z][一-鿿A-Za-z0-9]{1,24}", description):
            compact = chunk.strip()
            candidates = {compact} if 2 <= len(compact) <= 12 else set()
            chinese = "".join(re.findall(r"[一-鿿]", compact))
            for width in range(2, min(6, len(chinese)) + 1):
                candidates.update(chinese[index:index + width] for index in range(len(chinese) - width + 1))
            for candidate in candidates:
                if candidate in DASHBOARD_KEYWORD_STOPWORDS or candidate.isdigit() or len(candidate) < 2:
                    continue
                if any(stop in candidate for stop in {"整改", "缺失", "问题", "现场", "照片"}):
                    continue
                occurrences[candidate].add(defect_id)
    ranked = sorted(
        occurrences.items(),
        key=lambda item: (
            0 if DASHBOARD_PROTECTED_COMPONENT_PATTERN.fullmatch(item[0]) else 1,
            -len(item[1]), -len(item[0]), item[0],
        ),
    )
    return [{"label": label, "count": len(ids)} for label, ids in ranked[:limit] if len(ids) > 0]


def _insight_week_start(value: date) -> date:
    """统一以周一作为周度 Review 的统计起点。"""
    return value - timedelta(days=value.weekday())


def build_local_insights(
    records: list[dict[str, Any]],
    trend: dict[str, Any],
    *,
    today: date | None = None,
    limit: int = 5,
    scope: str = "all",
) -> list[dict[str, Any]]:
    """基于当前筛选范围生成只读、可解释的工程风险建议。

    规则只读取台账、日期和状态，不调用网络服务，也不会改变缺失状态。
    """
    today = today or date.today()
    open_rows = [row for row in records if str(row.get("normalized_status") or "") != "已关闭"]
    if not records or not open_rows:
        return []

    def effective_day(row: dict[str, Any]) -> date | None:
        return dashboard_date(row.get("inspection_date")) or dashboard_date(row.get("created_at"))

    def overdue(row: dict[str, Any]) -> bool:
        due = dashboard_date(row.get("due_date"))
        return bool(due and due < today and str(row.get("normalized_status") or "") != "已关闭")

    def weekly_counts(rows: list[dict[str, Any]]) -> tuple[list[date], list[int]]:
        dates = [day for row in rows if (day := effective_day(row))]
        if not dates:
            return [], []
        latest = _insight_week_start(max(dates))
        weeks = [latest - timedelta(days=7 * offset) for offset in (2, 1, 0)]
        counts = [sum(1 for row in rows if (day := effective_day(row)) and _insight_week_start(day) == week) for week in weeks]
        return weeks, counts

    insights: list[dict[str, Any]] = []
    open_total = len(open_rows)
    scope_name = "本周范围" if scope == "week" else "当前范围"
    # 不依赖三周趋势的基础风险规则：短周期范围也能给出可执行的人工 Review 建议。
    a_overdue_rows = [
        row for row in open_rows
        if str(row.get("defect_level") or "").upper() == "A" and overdue(row)
    ]
    if a_overdue_rows:
        insights.append({
            "rule_id": "a_overdue_open",
            "severity": "high",
            "title": f"{scope_name}存在 A 级逾期未关闭项",
            "summary": f"当前有 {len(a_overdue_rows)} 条 A 级缺失已超过计划完成日期且尚未关闭。",
            "evidence": [f"A级逾期 {len(a_overdue_rows)} 条", f"未关闭 {open_total} 条"],
            "action": "优先逐项核对现场整改照片和包商说明；不能按期关闭的，明确延期原因、责任人和新的计划日期。",
            "filter_key": "level",
            "filter_value": "A",
        })
    contractor_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in open_rows:
        label = str(row.get("contractor_name") or "").strip()
        if label:
            contractor_groups[label].append(row)
    for contractor, rows in sorted(contractor_groups.items(), key=lambda item: (-len(item[1]), item[0])):
        weeks, counts = weekly_counts(rows)
        share = len(rows) / open_total if open_total else 0
        if len(weeks) == 3 and counts[0] < counts[1] < counts[2] and len(rows) >= 3 and share >= 0.30:
            insights.append({
                "rule_id": "contractor_open_increasing",
                "severity": "high",
                "title": f"{contractor} 未关闭缺失占比较高且连续增加",
                "summary": f"当前未关闭 {len(rows)} 条，占全部未关闭 {share * 100:.1f}%；近三周新增未关闭为 {counts[0]}、{counts[1]}、{counts[2]} 条。",
                "evidence": [f"未关闭 {len(rows)} 条", f"占比 {share * 100:.1f}%", f"近三周 {counts[0]} → {counts[1]} → {counts[2]}"],
                "action": "本周 Review 明确包商责任人、逐项确认逾期原因与完成日期；对持续增加项安排专项排查。",
                "filter_key": "contractor_name",
                "filter_value": contractor,
            })
        elif scope == "week" and len(rows) >= 2 and share >= 0.50:
            insights.append({
                "rule_id": "weekly_contractor_open_concentrated",
                "severity": "medium",
                "title": f"本周未关闭缺失集中在 {contractor}",
                "summary": f"{contractor} 本周未关闭 {len(rows)} 条，占本周未关闭 {share * 100:.1f}%。",
                "evidence": [f"未关闭 {len(rows)} 条", f"占比 {share * 100:.1f}%"],
                "action": "本周 Review 优先与该包商核对责任人、整改资料和预计关闭节奏，必要时建立专项跟踪清单。",
                "filter_key": "contractor_name",
                "filter_value": contractor,
            })

    system_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in open_rows:
        label = str(row.get("system_name") or "").strip()
        if label:
            system_groups[label].append(row)
    for system, rows in sorted(system_groups.items(), key=lambda item: (-len(item[1]), item[0])):
        a_overdue_rows = [row for row in rows if str(row.get("defect_level") or "").upper() == "A" and overdue(row)]
        keywords = dashboard_keywords(rows, limit=1)
        keyword = keywords[0] if keywords else None
        _, a_counts = weekly_counts(a_overdue_rows)
        increasing = len(a_counts) == 3 and a_counts[0] < a_counts[1] < a_counts[2]
        concentrated = bool(keyword and keyword["count"] >= 2 and keyword["count"] / len(rows) >= 0.40)
        if len(a_overdue_rows) and (concentrated or increasing):
            evidence = [f"A级逾期 {len(a_overdue_rows)} 条"]
            if keyword:
                evidence.append(f"高频问题“{keyword['label']}”涉及 {keyword['count']} 条")
            if increasing:
                evidence.append(f"近三周A级逾期 {a_counts[0]} → {a_counts[1]} → {a_counts[2]}")
            insights.append({
                "rule_id": "system_a_overdue_concentrated",
                "severity": "high",
                "title": f"{system} 存在集中问题与 A 级逾期",
                "summary": "；".join(evidence) + "。",
                "evidence": evidence,
                "action": "优先核对 A 级逾期项的现场条件、整改资料和责任分工；针对重复问题补充专项检查点。",
                "filter_key": "system_name",
                "filter_value": system,
            })

    # 主题只使用确认值或可解释规则建议；不把自由词频伪装成工程结论。
    theme_groups: dict[tuple[str, int | None], list[dict[str, Any]]] = defaultdict(list)
    for row in open_rows:
        theme = row.get("theme") if isinstance(row.get("theme"), dict) else {}
        label = str(theme.get("name") or row.get("defect_theme_name") or "").strip()
        theme_id = theme.get("id") or row.get("defect_theme_id")
        if label and label != "未归类":
            theme_groups[(label, int(theme_id) if theme_id else None)].append(row)
    for (theme_name, theme_id), rows in sorted(theme_groups.items(), key=lambda item: (-len(item[1]), item[0][0])):
        if len(rows) < 3 or len(rows) / open_total < 0.25:
            continue
        a_rows = [row for row in rows if str(row.get("defect_level") or "").upper() == "A"]
        evidence = [f"未关闭 {len(rows)} 条", f"占未关闭 {len(rows) / open_total * 100:.1f}%"]
        if a_rows:
            evidence.append(f"A级 {len(a_rows)} 条")
        insights.append({
            "rule_id": "theme_open_concentrated",
            "severity": "high" if a_rows else "medium",
            "title": f"{theme_name} 缺失在当前范围集中",
            "summary": "；".join(evidence) + "。",
            "evidence": evidence,
            "action": "按该主题下钻台账，核对是否为同类施工或资料问题；必要时在本周 Review 中明确专项责任和验证方式。",
            "filter_key": "theme_id" if theme_id else "",
            "filter_value": str(theme_id or ""),
        })

    trend_items = list(trend.get("items") or [])
    if len(trend_items) >= 2:
        previous, current = trend_items[-2], trend_items[-1]
        if int(current.get("backlog") or 0) > int(previous.get("backlog") or 0) and sum(overdue(row) for row in open_rows):
            insights.append({
                "rule_id": "backlog_increasing_overdue",
                "severity": "medium",
                "title": "未关闭存量上升且存在逾期项",
                "summary": f"{previous.get('label')}期末未关闭 {previous.get('backlog')} 条，{current.get('label')}升至 {current.get('backlog')} 条；当前逾期 {sum(overdue(row) for row in open_rows)} 条。",
                "evidence": [f"存量 {previous.get('backlog')} → {current.get('backlog')}", f"逾期 {sum(overdue(row) for row in open_rows)} 条"],
                "action": "本周 Review 优先处理逾期和待复查项；对无法按期完成的记录明确延期原因、责任人和新的计划日期。",
                "filter_key": "",
                "filter_value": "",
            })

    severity_order = {"high": 0, "medium": 1, "low": 2}
    return sorted(insights, key=lambda item: (severity_order.get(str(item["severity"]), 9), item["title"]))[:limit]


def parse_summary_dimensions(query: dict[str, list[str]] | None = None, raw_value: str | None = None) -> list[str]:
    if raw_value is None and query is not None:
        raw_value = query.get("summary_dims", [""])[0]
    keys = [part.strip() for part in (raw_value or "").split(",") if part.strip()]
    result: list[str] = []
    for key in keys:
        if key in SUMMARY_DIMENSIONS and key not in result:
            result.append(key)
    return result[:3] or DEFAULT_SUMMARY_DIMENSIONS


def response_json(
    handler: SimpleHTTPRequestHandler,
    payload: Any,
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    for key, value in (headers or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    handler.wfile.write(data)


def _stream_file(handler: SimpleHTTPRequestHandler, path: Path) -> None:
    """分块发送文件，避免导出包或原图一次性占满内存。"""
    try:
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                handler.wfile.write(chunk)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        return


def response_file(handler: SimpleHTTPRequestHandler, path: Path, content_type: str, download_name: str) -> None:
    encoded_name = quote(download_name)
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(path.stat().st_size))
    handler.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded_name}")
    handler.end_headers()
    _stream_file(handler, path)


def response_inline_file(handler: SimpleHTTPRequestHandler, path: Path, content_type: str, display_name: str) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(path.stat().st_size))
    handler.send_header("Content-Disposition", f"inline; filename*=UTF-8''{quote(display_name)}")
    handler.end_headers()
    _stream_file(handler, path)


def response_error(handler: SimpleHTTPRequestHandler, message: str, status: int = 400) -> None:
    response_json(handler, {"error": message}, status)


class AppError(Exception):
    def __init__(self, message: str, status: int = HTTPStatus.BAD_REQUEST):
        super().__init__(message)
        self.status = int(status)


def handle_exception(handler: SimpleHTTPRequestHandler, exc: Exception) -> None:
    # 页面切换或关闭浏览器会主动断开回环连接；此时响应已无接收方，不应重复回写或污染错误日志。
    if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
        return
    if isinstance(exc, AppError):
        response_error(handler, str(exc), exc.status)
    elif isinstance(exc, PermissionError):
        response_error(handler, str(exc) or "无权执行此操作。", HTTPStatus.FORBIDDEN)
    elif isinstance(exc, ValueError):
        response_error(handler, str(exc), HTTPStatus.BAD_REQUEST)
    else:
        write_runtime_log(
            "runtime-error.log",
            f"{handler.command} {handler.path}\n{traceback.format_exc()}",
        )
        response_error(handler, "操作失败，请查看日志或联系管理员。", HTTPStatus.INTERNAL_SERVER_ERROR)


def validate_api_request_source(handler: SimpleHTTPRequestHandler) -> None:
    """仅接受当前回环服务来源，阻止外部网页向本机接口盲发请求。"""
    client_host = str(handler.client_address[0] or "")
    if client_host not in {"127.0.0.1", "::1"}:
        raise AppError("仅允许本机访问。", HTTPStatus.FORBIDDEN)
    host_header = str(handler.headers.get("Host") or "").strip()
    if not host_header:
        raise AppError("请求缺少本机地址。", HTTPStatus.FORBIDDEN)
    try:
        host_url = urlparse(f"//{host_header}")
        host_name = (host_url.hostname or "").lower()
        host_port = host_url.port
    except ValueError as exc:
        raise AppError("请求地址无效。", HTTPStatus.FORBIDDEN) from exc
    if host_name not in {"127.0.0.1", "localhost"}:
        raise AppError("请求地址不是本机回环地址。", HTTPStatus.FORBIDDEN)
    if host_port is not None and host_port != int(handler.server.server_port):
        raise AppError("请求端口与当前服务不一致。", HTTPStatus.FORBIDDEN)
    fetch_site = str(handler.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if fetch_site in {"cross-site", "same-site"}:
        raise AppError("已阻止来自其他网页的请求。", HTTPStatus.FORBIDDEN)
    origin = str(handler.headers.get("Origin") or "").strip()
    if origin:
        try:
            origin_url = urlparse(origin)
            origin_host = (origin_url.hostname or "").lower()
            origin_port = origin_url.port or (80 if origin_url.scheme == "http" else None)
        except ValueError as exc:
            raise AppError("请求来源无效。", HTTPStatus.FORBIDDEN) from exc
        if (
            origin_url.scheme != "http"
            or origin_host not in {"127.0.0.1", "localhost"}
            or origin_port != int(handler.server.server_port)
        ):
            raise AppError("已阻止来自其他网页的请求。", HTTPStatus.FORBIDDEN)


@contextmanager
def api_request_scope() -> Any:
    """登记活动接口请求；维护期间新请求等待，避免替换正在使用的数据文件。"""
    global ACTIVE_API_REQUESTS
    thread_id = threading.get_ident()
    with API_REQUEST_CONDITION:
        while MAINTENANCE_ACTIVE and MAINTENANCE_OWNER != thread_id:
            API_REQUEST_CONDITION.wait(timeout=1)
        ACTIVE_API_REQUESTS += 1
    try:
        yield
    finally:
        with API_REQUEST_CONDITION:
            ACTIVE_API_REQUESTS = max(0, ACTIVE_API_REQUESTS - 1)
            API_REQUEST_CONDITION.notify_all()


@contextmanager
def maintenance_scope() -> Any:
    """阻止新请求并等待其他请求结束，供备份、恢复和数据库维护使用。"""
    global MAINTENANCE_ACTIVE, MAINTENANCE_OWNER
    thread_id = threading.get_ident()
    with API_REQUEST_CONDITION:
        if MAINTENANCE_ACTIVE and MAINTENANCE_OWNER != thread_id:
            raise AppError("系统正在执行备份或维护，请稍后重试。", HTTPStatus.CONFLICT)
        nested = MAINTENANCE_ACTIVE and MAINTENANCE_OWNER == thread_id
        if not nested:
            MAINTENANCE_ACTIVE = True
            MAINTENANCE_OWNER = thread_id
            while ACTIVE_API_REQUESTS > 1:
                API_REQUEST_CONDITION.wait(timeout=1)
    try:
        yield
    finally:
        if not nested:
            with API_REQUEST_CONDITION:
                MAINTENANCE_ACTIVE = False
                MAINTENANCE_OWNER = None
                API_REQUEST_CONDITION.notify_all()


def setup_required() -> bool:
    with db() as conn:
        return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def public_user(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "active": bool(row["active"]),
    }


def current_session(handler: SimpleHTTPRequestHandler) -> tuple[dict[str, Any], str] | None:
    token = cookie_token(handler.headers)
    if not token:
        return None
    with db() as conn:
        row = conn.execute(
            """
            SELECT s.csrf_token, s.expires_at, u.*
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ? AND u.active = 1
            """,
            (token_hash(token), now_iso()),
        ).fetchone()
    if row:
        return public_user(row) or {}, row["csrf_token"]
    with db() as conn:
        guest = conn.execute(
            """
            SELECT csrf_token
            FROM guest_sessions
            WHERE token_hash = ? AND expires_at > ?
            """,
            (token_hash(token), now_iso()),
        ).fetchone()
    if not guest:
        return None
    return {
        "id": 0,
        "username": "",
        "display_name": "游客",
        "role": "guest",
        "active": True,
        "anonymous": True,
    }, guest["csrf_token"]


def create_local_admin_session() -> tuple[tuple[dict[str, Any], str], str] | None:
    """为单机免登录模式创建管理员会话；联机部署通过配置关闭此能力。"""
    if not LOCAL_AUTO_ADMIN or setup_required():
        return None
    token = random_token()
    csrf_token = random_token()
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE role = 'admin' AND active = 1 ORDER BY id LIMIT 1"
        ).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now_iso(),))
        conn.execute(
            "INSERT INTO sessions(token_hash, csrf_token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
            (token_hash(token), csrf_token, row["id"], now_iso(), expires_iso()),
        )
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_iso(), row["id"]))
        audit(conn, row["id"], "local_auto_login", "session", detail="单机模式自动进入管理员账号")
        user = public_user(row) or {}
    return (user, csrf_token), session_cookie_header(token)


def require_user(
    handler: SimpleHTTPRequestHandler,
    roles: tuple[str, ...] | None = None,
    *,
    csrf: bool = False,
) -> dict[str, Any]:
    session = current_session(handler)
    if not session:
        raise AppError("请先登录。", HTTPStatus.UNAUTHORIZED)
    user, csrf_token = session
    if roles and user["role"] not in roles:
        raise AppError("当前账号无权执行此操作。", HTTPStatus.FORBIDDEN)
    if csrf:
        supplied = handler.headers.get("X-CSRF-Token", "")
        if not supplied or not constant_time_equal(supplied, csrf_token):
            raise AppError("安全校验失败，请刷新页面后重试。", HTTPStatus.FORBIDDEN)
    return user


def audit(
    conn: sqlite3.Connection,
    user_id: int | None,
    action: str,
    entity_type: str,
    entity_id: Any = None,
    *,
    before: Any = None,
    after: Any = None,
    detail: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs(user_id, action, entity_type, entity_id, before_json, after_json, detail, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            action,
            entity_type,
            "" if entity_id is None else str(entity_id),
            json.dumps(before, ensure_ascii=False) if before is not None else None,
            json.dumps(after, ensure_ascii=False) if after is not None else None,
            detail,
            now_iso(),
        ),
    )


def closure_method_from_event_type(event_type: str) -> str:
    """将关闭事件转换为导出和详情使用的稳定业务名称。"""
    return {
        "approve": "复查通过",
        "复查通过": "复查通过",
        "force_close": "管理员强制关闭",
        "强制关闭": "管理员强制关闭",
        "无照片例外结案": "无照片例外结案",
        "导入": "历史导入关闭",
        "import": "历史导入关闭",
    }.get(str(event_type or ""), str(event_type or ""))


def defect_event_dict(row: sqlite3.Row) -> dict[str, Any]:
    """解析事件扩展信息；旧版本空值保持兼容。"""
    item = row_to_dict(row) or {}
    try:
        metadata = json.loads(str(item.get("metadata_json") or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError):
        metadata = {}
    item["metadata"] = metadata if isinstance(metadata, dict) else {}
    if item.get("to_status") == "已关闭":
        item["closure_method"] = closure_method_from_event_type(str(item.get("event_type") or ""))
    return item


def add_defect_event(
    conn: sqlite3.Connection,
    defect_id: int,
    user_id: int | None,
    event_type: str,
    from_status: str,
    to_status: str,
    note: str = "",
    *,
    metadata: dict[str, Any] | None = None,
) -> None:
    actor = None
    if user_id is not None:
        actor = conn.execute(
            "SELECT username, display_name, role FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    conn.execute(
        """
        INSERT INTO defect_events(
            defect_id, user_id, event_type, from_status, to_status, note, created_at,
            actor_username, actor_display_name, actor_role, metadata_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            defect_id, user_id, event_type, from_status, to_status, note, now_iso(),
            actor["username"] if actor else None,
            actor["display_name"] if actor else None,
            actor["role"] if actor else None,
            json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True),
        ),
    )

def validate_import_file(path: Path, suffix: str) -> None:
    size = path.stat().st_size
    if size <= 0 or size > MAX_IMPORT_BYTES:
        raise ValueError("导入文件为空或超过 50 MB 限制。")
    if suffix in {".xlsx", ".xlsm", ".pptx"}:
        with path.open("rb") as stream:
            signature = stream.read(8)
        if signature.startswith(b"\xd0\xcf\x11\xe0"):
            raise ValueError("文件可能设置了打开密码，或属于旧版 Office 二进制格式；请取消密码并另存为 XLSX、XLSM 或 PPTX。")
        if not signature.startswith(b"PK\x03\x04"):
            raise ValueError("文件扩展名与内容不一致；请在 Office 或 WPS 中重新另存为正确格式。")
        total_size = 0
        try:
            with zipfile.ZipFile(path) as archive:
                infos = archive.infolist()
                names = {info.filename.replace("\\", "/") for info in infos}
                required = {"[Content_Types].xml"}
                required.add("ppt/presentation.xml" if suffix == ".pptx" else "xl/workbook.xml")
                missing = required - names
                if missing:
                    raise ValueError("Office 文件内部结构不完整；请用 Office 或 WPS 打开后重新另存。")
                if len(infos) > 5000:
                    raise ValueError("Office 文档内部文件数量异常。")
                for info in infos:
                    normalized = Path(info.filename.replace("\\", "/"))
                    if normalized.is_absolute() or ".." in normalized.parts:
                        raise ValueError("Office 文档包含不安全路径。")
                    if info.flag_bits & 0x1:
                        raise ValueError("Office 文档内部内容已加密；请取消密码保护后重新导入。")
                    total_size += info.file_size
                    if info.compress_size and info.file_size / info.compress_size > 200:
                        raise ValueError("Office 文档压缩比例异常。")
                    normalized_name = info.filename.replace("\\", "/")
                    if suffix in {".xlsx", ".xlsm"} and re.fullmatch(
                        r"xl/worksheets/sheetd+.xml", normalized_name
                    ):
                        with archive.open(info) as worksheet:
                            prefix = worksheet.read(min(info.file_size, 512 * 1024))
                        dimension = re.search(rb'<dimension[^>]+ref="([^"]+)"', prefix)
                        if dimension:
                            last_cell = dimension.group(1).decode("ascii", errors="ignore").split(":")[-1].replace("$", "")
                            cell_match = re.fullmatch(r"([A-Za-z]+)(d+)", last_cell)
                            if cell_match:
                                column = 0
                                for character in cell_match.group(1).upper():
                                    column = column * 26 + ord(character) - 64
                                row = int(cell_match.group(2))
                                if (
                                    row > MAX_IMPORT_ROWS
                                    or column > MAX_IMPORT_COLUMNS
                                    or row * column > MAX_IMPORT_CELLS
                                ):
                                    raise ValueError(
                                        f"工作表范围超过 {MAX_IMPORT_ROWS} 行、{MAX_IMPORT_COLUMNS} 列或总单元格限制。"
                                    )
                if total_size > 200 * 1024 * 1024:
                    raise ValueError("Office 文档解压后内容超过 200 MB 限制。")
        except zipfile.BadZipFile as exc:
            raise ValueError("Office 文件压缩结构损坏；请用 Office 或 WPS 打开后重新另存，再重新导入。") from exc


def save_uploaded_photo(file_item: Any, defect_id: int, photo_type: str) -> tuple[Path, int, str]:
    raw = file_item.file.read(MAX_PHOTO_BYTES + 1)
    if not raw or len(raw) > MAX_PHOTO_BYTES:
        raise ValueError("照片为空或超过 10 MB 限制。")
    try:
        image = Image.open(io.BytesIO(raw))
        image.verify()
        image = Image.open(io.BytesIO(raw))
        width, height = image.size
        image_format = (image.format or "").upper()
    except Exception as exc:
        raise ValueError("上传内容不是有效图片。") from exc
    if width * height > 25_000_000:
        raise ValueError("照片像素过大，最大允许 2500 万像素。")
    suffix_by_format = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
    suffix = suffix_by_format.get(image_format)
    if not suffix:
        raise ValueError("仅支持 JPG、PNG、WEBP 图片。")
    digest = hashlib.sha256(raw).hexdigest()
    directory = ATTACHMENT_DIR / "manual" / str(defect_id)
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / f"{uuid.uuid4().hex}{suffix}"
    output.write_bytes(raw)
    return output, len(raw), digest


def validated_attachment_path(raw_path: str) -> Path:
    path = resolve_stored_path(raw_path)
    root = ATTACHMENT_DIR.resolve()
    if root not in path.parents or not path.is_file():
        raise ValueError("附件路径无效。")
    return path


def thumbnail_path(attachment_id: int) -> Path:
    return THUMBNAIL_DIR / f"{attachment_id}.jpg"


def ensure_thumbnail(attachment_id: int, source_path: Path) -> Path:
    """生成独立缩略图缓存，不修改原始图片。"""
    THUMBNAIL_DIR.mkdir(parents=True, exist_ok=True)
    output = thumbnail_path(attachment_id)
    if output.is_file() and output.stat().st_mtime >= source_path.stat().st_mtime:
        return output
    temp_path = THUMBNAIL_DIR / f".{attachment_id}-{uuid.uuid4().hex}.tmp"
    try:
        with Image.open(source_path) as image:
            image = ImageOps.exif_transpose(image)
            image.thumbnail((480, 480), Image.Resampling.LANCZOS)
            if image.mode not in {"RGB", "L"}:
                background = Image.new("RGB", image.size, "white")
                if "A" in image.getbands():
                    background.paste(image, mask=image.getchannel("A"))
                else:
                    background.paste(image)
                image = background
            elif image.mode == "L":
                image = image.convert("RGB")
            image.save(temp_path, format="JPEG", quality=78, optimize=True)
        os.replace(temp_path, output)
    finally:
        temp_path.unlink(missing_ok=True)
    return output


def staged_meta_path(token: str) -> Path:
    return STAGING_DIR / f"{safe_filename(token)}.json"


def read_staged(token: str) -> dict[str, Any]:
    path = staged_meta_path(token)
    if not path.exists():
        raise ValueError("导入预览已失效，请重新上传。")
    return json.loads(path.read_text(encoding="utf-8"))


def write_staged(token: str, payload: dict[str, Any]) -> None:
    staged_meta_path(token).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_user_id_by_name(conn: sqlite3.Connection, value: Any) -> int | None:
    name = str(value or "").strip()
    if not name:
        return None
    row = conn.execute(
        "SELECT id FROM users WHERE username = ? OR display_name = ? ORDER BY active DESC, id LIMIT 1",
        (name, name),
    ).fetchone()
    return int(row["id"]) if row else None


def _save_roundtrip_image(
    conn: sqlite3.Connection,
    *,
    image: Any,
    image_ref: dict[str, Any],
    batch_id: int,
    defect_id: int,
    user_id: int,
    created_files: list[Path],
) -> None:
    """保存包商回传图片；原图不压缩，路径不对外暴露。"""
    ext = ".png"
    if isinstance(image, dict) and image.get("ext"):
        ext = f".{str(image['ext']).lower().lstrip('.')}"
    else:
        image_format = getattr(image, "format", None)
        if image_format:
            ext = f".{str(image_format).lower().lstrip('.')}"
    photo_dir = ATTACHMENT_DIR / f"return-{batch_id}" / str(defect_id)
    photo_dir.mkdir(parents=True, exist_ok=True)
    photo_type = str(image_ref.get("photo_type") or "照片")
    file_path = photo_dir / f"{safe_filename(photo_type)}-{int(image_ref['image_index'])}-{uuid.uuid4().hex[:8]}{ext}"
    if not save_image_bytes(image, file_path):
        raise ValueError(f"图片 {image_ref.get('source_ref') or image_ref['image_index']} 保存失败，整批回传已回滚。")
    created_files.append(file_path)
    digest = sha256_file(file_path)
    duplicate = conn.execute(
        "SELECT id FROM attachments WHERE defect_id=? AND photo_type=? AND sha256=?",
        (defect_id, photo_type, digest),
    ).fetchone()
    if duplicate:
        file_path.unlink(missing_ok=True)
        created_files.remove(file_path)
        return
    conn.execute(
        """
        INSERT INTO attachments(
            defect_id, photo_type, source_ref, file_path, original_name,
            uploaded_by_user_id, size_bytes, sha256
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            defect_id,
            photo_type,
            image_ref.get("source_ref"),
            stored_data_path(file_path),
            file_path.name,
            user_id,
            file_path.stat().st_size,
            digest,
        ),
    )


def commit_contractor_return(
    *,
    payload: dict[str, Any],
    staged: dict[str, Any],
    token: str,
    source_path: Path,
    records: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    sheets: list[dict[str, Any]],
    workbook_images: dict[tuple[str, int], Any],
    package_type_id: int | None,
    package_type_label: str,
    user: dict[str, Any],
) -> dict[str, Any]:
    """将包商回传与下发基线比对后入库，空白永不覆盖现有整改证据。"""
    baseline_batch_id = int(staged.get("baseline_batch_id") or 0)
    if baseline_batch_id <= 0:
        raise ValueError("包商整改表缺少对应的原表记录。")
    baseline, global_rows = load_roundtrip_candidates(baseline_batch_id)
    global_by_id = {int(row["id"]): row for row in global_rows}
    decisions = payload.get("roundtrip_decisions") if isinstance(payload.get("roundtrip_decisions"), dict) else {}
    prepared: list[dict[str, Any]] = []
    selected_targets: set[int] = set()
    for record in records:
        match = match_return_record(record, baseline, global_rows)
        raw_decision = decisions.get(record["record_key"])
        if isinstance(raw_decision, dict):
            action = str(raw_decision.get("action") or "")
            requested_id = int(raw_decision.get("defect_id") or 0)
        else:
            action = str(raw_decision or "")
            requested_id = 0
        if not action:
            action = "update" if match["match_type"] in {"baseline_exact", "global_exact"} else "ignore"
        if action not in {"update", "ignore", "accept_new"}:
            raise ValueError(f"{record['sheet']} 第{record['row']}行处理方式无效。")
        target_id = requested_id or int(match.get("matched_defect_id") or 0)
        allowed_ids = {int(match.get("matched_defect_id") or 0)} | {
            int(item.get("defect_id") or 0) for item in match.get("candidates") or []
        }
        if action == "update":
            if target_id <= 0 or target_id not in allowed_ids or target_id not in global_by_id:
                raise ValueError(f"{record['sheet']} 第{record['row']}行没有有效的台账匹配项。")
            if target_id in selected_targets:
                raise ValueError(f"回传中有多行指向同一缺失 编号 {target_id}，请先在源表中合并后再导入。")
            selected_targets.add(target_id)
        elif action == "accept_new":
            target_id = 0
        photo_count = sum(
            1 for image_ref in record.get("images", [])
            if image_ref.get("photo_type") == "整改照片" and image_ref.get("valid", True)
        )
        prepared.append(
            {
                "record": record,
                "match": match,
                "action": action,
                "target_id": target_id,
                "completeness": rectification_completeness(record.get("values") or {}, photo_count),
            }
        )

    stored_file = unique_path(UPLOAD_DIR, staged["file_name"])
    shutil.copy2(source_path, stored_file)
    created_files: list[Path] = []
    applied = accepted_new = ignored = ready_review = incomplete = unrectified = 0
    try:
        with db() as conn:
            cursor = conn.execute(
                """
                INSERT INTO import_batches(
                    file_name, stored_file_path, package_type_id, total_rows, success_rows, issue_rows,
                    file_sha256, file_size, imported_by_user_id, import_mode, contractor_name, baseline_batch_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'return', ?, ?)
                """,
                (
                    staged["file_name"], str(stored_file), package_type_id, len(records),
                    sum(item["action"] != "ignore" for item in prepared), len(issues),
                    staged.get("file_sha256"), source_path.stat().st_size, user["id"],
                    staged.get("contractor_name") or "", baseline_batch_id,
                ),
            )
            batch_id = int(cursor.lastrowid)
            for item in prepared:
                record = item["record"]
                values = record["values"]
                match = item["match"]
                action = item["action"]
                target_id = int(item["target_id"] or 0)
                completeness = item["completeness"]
                state = completeness["completeness"]
                if state == "ready_review":
                    ready_review += 1
                elif state == "incomplete":
                    incomplete += 1
                else:
                    unrectified += 1
                before: dict[str, Any] | None = None
                changed_fields: list[dict[str, str]] = []
                actual_decision = action
                defect_id: int | None = None
                if action == "update":
                    current = conn.execute("SELECT * FROM defects WHERE id=? AND record_state='active'", (target_id,)).fetchone()
                    if not current:
                        raise ValueError(f"匹配的缺失 编号 {target_id} 已不存在，请重新预览。")
                    before = row_to_dict(current)
                    changed_fields = source_field_changes(values, before)
                    if current["normalized_status"] == "已关闭":
                        actual_decision = "ignored_closed"
                        ignored += 1
                    else:
                        updates: dict[str, Any] = {}
                        # 回传只补充 K:N；空白、占位符和错误公式都不能抹掉已有证据。
                        photo_note = str(values.get("rectification_photo") or "").strip()
                        if photo_note:
                            updates["rectification_photo"] = photo_note
                        if meaningful_text(values.get("measure")):
                            updates["measure"] = str(values.get("measure") or "").strip()
                        if meaningful_text(values.get("completion_time")):
                            updates["completion_time"] = str(values.get("completion_time") or "").strip()
                        if str(values.get("raw_status") or "").strip():
                            updates["raw_status"] = str(values.get("raw_status") or "").strip()
                        old_status = str(current["normalized_status"] or "新增")
                        new_status = old_status
                        if state == "ready_review":
                            new_status = "待复查"
                            updates["submitted_by_user_id"] = None
                        elif state == "incomplete" and old_status == "新增":
                            new_status = "整改中"
                        updates["normalized_status"] = new_status
                        updates["updated_at"] = now_iso()
                        conn.execute(
                            f"UPDATE defects SET {', '.join(f'{key}=?' for key in updates)} WHERE id=?",
                            [*updates.values(), target_id],
                        )
                        for image_ref in record.get("images", []):
                            if image_ref.get("photo_type") != "整改照片":
                                continue
                            image = workbook_images.get((record["sheet"], int(image_ref["image_index"])))
                            if image is None:
                                raise ValueError("提交时缺少预览中确认的整改图片。")
                            _save_roundtrip_image(
                                conn, image=image, image_ref=image_ref, batch_id=batch_id,
                                defect_id=target_id, user_id=user["id"], created_files=created_files,
                            )
                        defect_id = target_id
                        applied += 1
                        event_type = "包商回传提交复查" if state == "ready_review" else "导入包商整改表"
                        add_defect_event(
                            conn, target_id, user["id"], event_type, old_status, new_status,
                            f"{staged.get('contractor_name') or '包商'}；{staged['file_name']}；{completeness['evidence_summary']}",
                            metadata=evidence_event_metadata(
                                completeness, source="contractor_return", source_file=staged["file_name"],
                            ),
                        )
                elif action == "accept_new":
                    status = "待复查" if state == "ready_review" else ("整改中" if state == "incomplete" else "新增")
                    cursor = conn.execute(
                        """
                        INSERT INTO defects(
                            batch_id, package_type_id, source_file, source_sheet, source_row,
                            serial_no, inspection_date, inspector, building, floor, position, system_name,
                            description, defect_level, missing_photo, rectification_photo, measure,
                            completion_time, raw_status, normalized_status, record_fingerprint,
                            responsible_user_id, responsible_unit, contractor_name, liaison_name, rectifier_name, suggestion, due_date, source_baseline_json,
                            baseline_kind, submitted_by_user_id, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                        """,
                        (
                            batch_id, package_type_id, staged["file_name"], record["sheet"], record["row"],
                            values.get("serial_no"), values.get("inspection_date"), values.get("inspector"),
                            values.get("building"), values.get("floor"), values.get("position"), values.get("system_name"),
                            values.get("description"), values.get("defect_level"), values.get("missing_photo"),
                            values.get("rectification_photo"), values.get("measure"), values.get("completion_time"),
                            values.get("raw_status"), status, record.get("fingerprint") or record_fingerprint(values),
                            resolve_user_id_by_name(conn, values.get("responsible_user_name")),
                            values.get("responsible_unit"), values.get("contractor_name"),
                            values.get("liaison_name"), values.get("rectifier_name"), values.get("suggestion"),
                            values.get("due_date"),
                            json.dumps(build_defect_baseline(values, package_type_name=package_type_label,
                                responsible_name=values.get("responsible_user_name")), ensure_ascii=False, sort_keys=True),
                            "contractor_return_added", now_iso(),
                        ),
                    )
                    defect_id = int(cursor.lastrowid)
                    for image_ref in record.get("images", []):
                        image = workbook_images.get((record["sheet"], int(image_ref["image_index"])))
                        if image is None:
                            raise ValueError("提交时缺少预览中确认的图片。")
                        _save_roundtrip_image(
                            conn, image=image, image_ref=image_ref, batch_id=batch_id,
                            defect_id=defect_id, user_id=user["id"], created_files=created_files,
                        )
                    accepted_new += 1
                    event_type = "包商回传提交复查" if state == "ready_review" else "接纳包商新增缺失"
                    add_defect_event(
                        conn, defect_id, user["id"], event_type, "", status,
                        f"{staged['file_name']}；{completeness['evidence_summary']}",
                        metadata=evidence_event_metadata(completeness, source="contractor_return", source_file=staged["file_name"]),
                    )
                else:
                    ignored += 1

                conn.execute(
                    """
                    INSERT INTO contractor_return_items(
                        return_batch_id, baseline_batch_id, defect_id, source_sheet, source_row,
                        match_type, decision, completeness, before_json, returned_json,
                        changed_fields_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id, baseline_batch_id, defect_id, record["sheet"], record["row"],
                        match["match_type"], actual_decision, state,
                        json.dumps(before, ensure_ascii=False, sort_keys=True) if before else None,
                        json.dumps(values, ensure_ascii=False, sort_keys=True),
                        json.dumps(changed_fields, ensure_ascii=False, sort_keys=True), now_iso(),
                    ),
                )
            for issue in issues:
                conn.execute(
                    "INSERT INTO import_issues(batch_id,preview_token,source_sheet,source_row,issue_type,message) VALUES (?,?,?,?,?,?)",
                    (batch_id, token, issue.get("sheet"), issue.get("row"), issue["issue_type"], issue["message"]),
                )
            conn.execute("UPDATE import_batches SET success_rows=? WHERE id=?", (applied + accepted_new, batch_id))
            audit(
                conn, user["id"], "contractor_return_import", "import_batch", batch_id,
                after={"applied": applied, "accepted_new": accepted_new, "ignored": ignored,
                       "ready_review": ready_review, "incomplete": incomplete, "unrectified": unrectified},
                detail=f"原表记录 {baseline_batch_id}；{staged.get('contractor_name') or ''}",
            )
    except Exception:
        stored_file.unlink(missing_ok=True)
        for file_path in created_files:
            file_path.unlink(missing_ok=True)
        for directory in sorted({path.parent for path in created_files}, key=lambda path: len(path.parts), reverse=True):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
    return {
        "batch_id": batch_id,
        "import_mode": "return",
        "applied": applied,
        "accepted_new": accepted_new,
        "ignored": ignored,
        "ready_review": ready_review,
        "incomplete": incomplete,
        "unrectified": unrectified,
        "issues": len(issues),
        "sheets": sheets,
    }

def commit_import(payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    token = payload.get("preview_token")
    if not token:
        raise ValueError("缺少 preview_token。")
    staged = read_staged(token)
    import_mode = str(staged.get("import_mode") or "initial")
    submitted_mode = str(payload.get("import_mode") or import_mode)
    if submitted_mode != import_mode:
        raise ValueError("导入类型已变化，请重新解析预览。")
    if staged.get("previewed_by_user_id") not in {None, user["id"]}:
        raise PermissionError("该导入预览不属于当前用户。")
    staged_revision = int(staged.get("preview_revision") or 1)
    submitted_revision = payload.get("preview_revision")
    has_correction_work = bool(staged.get("invalid_records") or staged.get("ambiguous_image_ids") or staged.get("corrections"))
    if submitted_revision is None and not has_correction_work:
        submitted_revision = staged_revision
    if int(submitted_revision or 0) != staged_revision:
        raise AppError("导入预览版本已变化，请重新确认异常处理。", HTTPStatus.CONFLICT)
    staged_decisions = staged.get("invalid_decisions") or {}
    staged_corrections = staged.get("corrections") or {}
    correction_sheets = set(staged.get("correction_included_sheets") or [])
    unresolved = 0
    for invalid in staged.get("invalid_records") or []:
        key = str(invalid.get("record_key") or "")
        decision = staged_decisions.get(key, "")
        corrected_values = dict(invalid.get("values") or {})
        corrected_values.update(staged_corrections.get(key, {}))
        if invalid.get("sheet") in correction_sheets and (not decision or (decision == "include" and not str(corrected_values.get("description") or "").strip())):
            unresolved += 1
    staged_photo_assignments = staged.get("photo_assignments") or {}
    preview_image_by_id = {str(item.get("id")): item for item in staged.get("preview_images", [])}
    unresolved += sum(1 for image_id in staged.get("ambiguous_image_ids") or [] if preview_image_by_id.get(str(image_id), {}).get("sheet") in correction_sheets and str(image_id) not in staged_photo_assignments)
    if unresolved:
        raise ValueError(f"还有 {unresolved} 项导入异常未处理。")
    source_path = Path(staged["path"])
    if not source_path.exists():
        raise ValueError("源文件不存在，请重新上传。")
    with db() as conn:
        duplicate_batch = conn.execute(
            "SELECT id FROM import_batches WHERE file_sha256 = ?",
            (staged.get("file_sha256"),),
        ).fetchone()
    if duplicate_batch:
        if import_mode != "baseline":
            raise ValueError(f"该文件已在批次 {duplicate_batch['id']} 导入，禁止重复导入。")
        # 同一源表若已建台账，可直接登记原批次为下发基线，不复制数据也不制造重复记录。
        with db() as conn:
            batch_id = int(duplicate_batch["id"])
            rows = conn.execute(
                "SELECT id,source_sheet,source_row,record_fingerprint FROM defects WHERE batch_id=? AND record_state='active' ORDER BY id",
                (batch_id,),
            ).fetchall()
            if not rows:
                raise ValueError("这份已导入的原表没有可关联缺失，请重新导入并勾选“这份表将发给包商”。")
            conn.execute(
                "UPDATE import_batches SET import_mode='baseline', contractor_name=? WHERE id=?",
                (staged.get("contractor_name") or "", batch_id),
            )
            for row in rows:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO contractor_baseline_items(
                        baseline_batch_id,defect_id,source_sheet,source_row,record_fingerprint,created_at
                    ) VALUES (?,?,?,?,?,?)
                    """,
                    (batch_id,row["id"],row["source_sheet"],row["source_row"],row["record_fingerprint"],now_iso()),
                )
            audit(conn,user["id"],"register_existing_baseline","import_batch",batch_id,
                  after={"baseline_linked":len(rows),"contractor_name":staged.get("contractor_name") or ""},
                  detail=staged["file_name"])
        return {"batch_id":batch_id,"import_mode":"baseline","inserted":0,"baseline_linked":len(rows),
                "skipped_duplicates":len(rows),"merged_duplicates":0,"issues":0,"sheets":[]}
    package_type_id = payload.get("package_type_id") or staged.get("guessed_package_type_id")
    if str(payload.get("package_type_name") or "").strip():
        # 包案是受控字典，导入时临时创建会绕过管理员维护并产生同义项。
        raise ValueError("包案类型请先由管理员在系统管理中维护。")
    with db() as conn:
        if not package_type_id:
            row = conn.execute("SELECT id FROM package_types ORDER BY id LIMIT 1").fetchone()
            package_type_id = row["id"] if row else None
        package_row = conn.execute("SELECT name FROM package_types WHERE id = ?", (package_type_id,)).fetchone() if package_type_id else None
        package_type_label = str(package_row["name"] if package_row else "")

    mapping_override = payload.get("mapping_override") if isinstance(payload.get("mapping_override"), dict) else None
    if mapping_override is not None:
        submitted_mapping = normalize_mapping_override(mapping_override)
        preview_mapping = normalize_mapping_override(staged.get("effective_mapping") if isinstance(staged.get("effective_mapping"), dict) else {})
        if submitted_mapping != preview_mapping:
            raise ValueError("字段映射已变化，请先点击“应用映射并重新预览”。")
    sheets, records, issues = parse_source_file(source_path, mapping_override)
    for record in records:
        record["record_key"] = import_record_key(record["sheet"], record["row"])
    # 对正常预览行也应用人工修正；日期和必填项在事务开始前重新校验。
    for record in records:
        key = str(record.get("record_key") or "")
        if key not in staged_corrections:
            continue
        values = dict(record.get("values") or {})
        values.update(staged_corrections[key])
        if not str(values.get("description") or "").strip():
            raise ValueError(f"{record['sheet']} 第{record['row']}行缺少问题描述。")
        values["inspection_date"], ok_date = parse_date_text(values.get("inspection_date"))
        values["completion_time"], ok_completion = parse_date_text(values.get("completion_time"))
        values["due_date"], ok_due = parse_date_text(values.get("due_date"))
        if not (ok_date and ok_completion and ok_due):
            raise ValueError(f"{record['sheet']} 第{record['row']}行日期格式无效。")
        record["values"] = values
        record["normalized_status"] = normalize_status(values.get("raw_status"))
        record["fingerprint"] = record_fingerprint(values)
    parsed_invalid_records: list[dict[str, Any]] = []
    for sheet in sheets:
        parsed_invalid_records.extend(sheet.pop("invalid_records", []) or [])
    for invalid in parsed_invalid_records:
        key = import_record_key(invalid["sheet"], invalid["row"])
        decision = staged_decisions.get(key, "")
        if decision != "include":
            continue
        values = dict(invalid.get("values") or {})
        values.update(staged_corrections.get(key, {}))
        if not str(values.get("description") or "").strip():
            raise ValueError(f"{invalid['sheet']} 第{invalid['row']}行仍缺少问题描述。")
        values["inspection_date"], ok_date = parse_date_text(values.get("inspection_date"))
        values["completion_time"], ok_completion = parse_date_text(values.get("completion_time"))
        values["due_date"], ok_due = parse_date_text(values.get("due_date"))
        if not (ok_date and ok_completion and ok_due):
            raise ValueError(f"{invalid['sheet']} 第{invalid['row']}行日期格式无效。")
        records.append({
            "sheet": invalid["sheet"], "row": invalid["row"], "values": values,
            "normalized_status": normalize_status(values.get("raw_status")),
            "images": invalid.get("images", []), "fingerprint": record_fingerprint(values),
            "record_key": key,
        })
    assignment_by_identity = {
        str(entry.get("identity") or ""): staged_photo_assignments.get(str(entry.get("id")))
        for entry in staged.get("preview_images", [])
        if staged_photo_assignments.get(str(entry.get("id")))
    }
    for record in records:
        for image_ref in record.get("images", []):
            identity = import_image_identity(record["sheet"], record["row"], image_ref["image_index"])
            if assignment_by_identity.get(identity):
                image_ref["photo_type"] = assignment_by_identity[identity]
                image_ref["ambiguous"] = False
    included_value = payload.get("included_sheets")
    included_sheets = None
    if isinstance(included_value, list):
        included_sheets = {str(item) for item in included_value if str(item).strip()}
        if not included_sheets:
            raise ValueError("请至少选择一个需要导入的工作表。")
        if has_correction_work and included_sheets != correction_sheets:
            raise ValueError("工作表选择已变化，请重新保存异常处理。")
        available_sheets = {sheet["sheet"] for sheet in sheets}
        unknown_sheets = included_sheets - available_sheets
        if unknown_sheets:
            raise ValueError(f"选择的工作表不存在：{', '.join(sorted(unknown_sheets))}")
        for sheet in sheets:
            if sheet["sheet"] in included_sheets and sheet.get("mapping_confidence") in {"suspected", "none"}:
                raise ValueError(f"工作表“{sheet['sheet']}”的字段映射尚未人工确认。")
        sheets = [sheet for sheet in sheets if sheet["sheet"] in included_sheets]
        records = [record for record in records if record["sheet"] in included_sheets]
        issues = [issue for issue in issues if issue.get("sheet") in included_sheets]
    selected_names = included_sheets or {sheet["sheet"] for sheet in sheets}
    included_invalid_keys = {
        key for key, decision in staged_decisions.items()
        if decision == "include"
    }
    preview_entries = [
        entry for entry in staged.get("preview_images", [])
        if entry.get("sheet") in selected_names
        and (not entry.get("invalid_record") or entry.get("record_key") in included_invalid_keys)
    ]
    invalid_preview_images = [entry for entry in preview_entries if not entry.get("valid")]
    if invalid_preview_images:
        raise ValueError("所选工作表含有无法读取的图片，请取消选择该工作表或修复源文件后重试。")
    actual_manifest = {
        import_image_identity(record["sheet"], record["row"], image_ref["image_index"])
        for record in records
        for image_ref in record.get("images", [])
    }
    if "preview_images" in staged:
        expected_manifest = {str(entry.get("identity") or "") for entry in preview_entries}
        if expected_manifest != actual_manifest:
            raise ValueError("图片清单与预览结果不一致，请重新解析预览后再入库。")
    workbook_images = extract_images_for_commit(source_path)
    missing_source_images = [
        identity
        for identity in actual_manifest
        if (lambda parts: (parts[0], int(parts[2])) not in workbook_images)(identity.split("\x1f"))
    ]
    if missing_source_images:
        raise ValueError("源文件图片在提交时缺失，请重新上传文件。")
    if import_mode == "return":
        return commit_contractor_return(
            payload=payload,
            staged=staged,
            token=token,
            source_path=source_path,
            records=records,
            issues=issues,
            sheets=sheets,
            workbook_images=workbook_images,
            package_type_id=package_type_id,
            package_type_label=package_type_label,
            user=user,
        )
    duplicate_decisions = payload.get("duplicate_decisions")
    duplicate_decisions = duplicate_decisions if isinstance(duplicate_decisions, dict) else {}
    with db() as conn:
        existing_by_fingerprint = {
            row["record_fingerprint"]: int(row["id"])
            for row in conn.execute(
                "SELECT id, record_fingerprint FROM defects WHERE record_state = 'active' AND record_fingerprint IS NOT NULL AND record_fingerprint <> '' ORDER BY id"
            )
        }
    accepted_records = []
    baseline_links: list[tuple[dict[str, Any], int]] = []
    skipped_duplicates = 0
    merged_duplicates = 0
    for record in records:
        fingerprint = record.get("fingerprint") or record_fingerprint(record["values"])
        existing_id = existing_by_fingerprint.get(fingerprint)
        decision = str(duplicate_decisions.get(fingerprint) or "skip")
        if existing_id:
            if decision == "import":
                pass
            elif decision == f"merge:{existing_id}":
                record["merge_target_id"] = existing_id
                merged_duplicates += 1
            else:
                if import_mode == "baseline":
                    baseline_links.append((record, existing_id))
                skipped_duplicates += 1
                continue
        accepted_records.append(record)

    stored_file = unique_path(UPLOAD_DIR, staged["file_name"])
    shutil.copy2(source_path, stored_file)
    created_attachment_files: list[Path] = []

    try:
        with db() as conn:
            cursor = conn.execute(
                """
                INSERT INTO import_batches(
                    file_name, stored_file_path, package_type_id, total_rows, success_rows, issue_rows,
                    file_sha256, file_size, imported_by_user_id, import_mode, contractor_name, baseline_batch_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    staged["file_name"],
                    str(stored_file),
                    package_type_id,
                    len(records),
                    len(accepted_records) + len(baseline_links),
                    len(issues),
                    staged.get("file_sha256"),
                    source_path.stat().st_size,
                    user["id"],
                    import_mode,
                    staged.get("contractor_name") or "",
                    staged.get("baseline_batch_id"),
                ),
            )
            batch_id = int(cursor.lastrowid)

            inserted = 0
            for record in accepted_records:
                values = record["values"]
                status = "新增" if import_mode == "baseline" else record["normalized_status"]
                cursor = conn.execute(
                    """
                    INSERT INTO defects(
                        batch_id, package_type_id, source_file, source_sheet, source_row,
                        serial_no, inspection_date, inspector, building, floor, position, system_name,
                        description, defect_level, missing_photo, rectification_photo, measure,
                        completion_time, raw_status, normalized_status, record_fingerprint,
                        responsible_user_id, responsible_unit, contractor_name, liaison_name, rectifier_name, suggestion, due_date, source_baseline_json,
                        baseline_kind, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        package_type_id,
                        staged["file_name"],
                        record["sheet"],
                        record["row"],
                        values.get("serial_no"),
                        values.get("inspection_date"),
                        values.get("inspector"),
                        values.get("building"),
                        values.get("floor"),
                        values.get("position"),
                        values.get("system_name"),
                        values.get("description"),
                        values.get("defect_level"),
                        values.get("missing_photo"),
                        values.get("rectification_photo"),
                        values.get("measure"),
                        values.get("completion_time"),
                        values.get("raw_status"),
                        status,
                        record.get("fingerprint") or record_fingerprint(values),
                        resolve_user_id_by_name(conn, values.get("responsible_user_name")),
                        values.get("responsible_unit"),
                        values.get("contractor_name"),
                        values.get("liaison_name"),
                        values.get("rectifier_name"),
                        values.get("suggestion"),
                        values.get("due_date"),
                        json.dumps(
                            build_defect_baseline(
                                values,
                                package_type_name=package_type_label,
                                responsible_name=values.get("responsible_user_name"),
                            ),
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                        "import",
                        now_iso(),
                    ),
                )
                defect_id = int(cursor.lastrowid)
                inserted += 1
                if import_mode == "baseline":
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO contractor_baseline_items(
                            baseline_batch_id, defect_id, source_sheet, source_row, record_fingerprint, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (batch_id, defect_id, record["sheet"], record["row"],
                         record.get("fingerprint") or record_fingerprint(values), now_iso()),
                    )
                add_defect_event(conn, defect_id, user["id"], "导入", "", status, f"来源：{staged['file_name']}")
                if record.get("merge_target_id"):
                    target_id = int(record["merge_target_id"])
                    conn.execute(
                        "UPDATE defects SET record_state='merged', merged_into_id=?, merge_reason=?, merged_by_user_id=?, merged_at=? WHERE id=?",
                        (target_id, "导入预览确认疑似重复", user["id"], now_iso(), defect_id),
                    )
                    add_defect_event(conn, defect_id, user["id"], "导入后软合并", status, status, f"主记录 编号 {target_id}")

                for image_ref in record.get("images", []):
                    image = workbook_images.get((record["sheet"], int(image_ref["image_index"])))
                    ext = ".png"
                    if image is not None:
                        if isinstance(image, dict) and image.get("ext"):
                            ext = f".{str(image['ext']).lower().lstrip('.')}"
                        else:
                            image_format = getattr(image, "format", None)
                            if image_format:
                                ext = f".{str(image_format).lower().lstrip('.')}"
                    photo_dir = ATTACHMENT_DIR / str(batch_id) / str(defect_id)
                    photo_name = f"{image_ref.get('field_key') or 'photo'}-{image_ref['image_index']}{ext}"
                    file_path = photo_dir / photo_name
                    saved = False
                    if image is not None:
                        photo_dir.mkdir(parents=True, exist_ok=True)
                        saved = save_image_bytes(image, file_path)
                        if not saved:
                            raise ValueError(f"图片 {image_ref.get('source_ref') or image_ref['image_index']} 保存失败，整批导入已回滚。")
                        created_attachment_files.append(file_path)
                    conn.execute(
                        """
                        INSERT INTO attachments(
                            defect_id, photo_type, source_ref, file_path, original_name,
                            uploaded_by_user_id, size_bytes, sha256
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            defect_id,
                            image_ref.get("photo_type") or "照片",
                            image_ref.get("source_ref"),
                            stored_data_path(file_path) if saved else "",
                            photo_name,
                            user["id"],
                            file_path.stat().st_size if saved else 0,
                            sha256_file(file_path) if saved else "",
                        ),
                    )

            if import_mode == "baseline":
                for linked_record, linked_defect_id in baseline_links:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO contractor_baseline_items(
                            baseline_batch_id, defect_id, source_sheet, source_row, record_fingerprint, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (batch_id, linked_defect_id, linked_record["sheet"], linked_record["row"],
                         linked_record.get("fingerprint") or record_fingerprint(linked_record["values"]), now_iso()),
                    )
            for issue in issues:
                conn.execute(
                    """
                    INSERT INTO import_issues(batch_id, preview_token, source_sheet, source_row, issue_type, message)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (batch_id, token, issue.get("sheet"), issue.get("row"), issue["issue_type"], issue["message"]),
                )
            if staged.get("mapping_override_applied"):
                effective_mapping = normalize_mapping_override(staged.get("effective_mapping") if isinstance(staged.get("effective_mapping"), dict) else {})
                save_import_mapping_profiles(conn, user["id"], sheets, effective_mapping)
            audit(
                conn,
                user["id"],
                "import",
                "import_batch",
                batch_id,
                after={"inserted": inserted, "skipped_duplicates": skipped_duplicates, "issues": len(issues)},
                detail=staged["file_name"],
            )
    except Exception:
        stored_file.unlink(missing_ok=True)
        for file_path in created_attachment_files:
            file_path.unlink(missing_ok=True)
        for directory in sorted({path.parent for path in created_attachment_files}, key=lambda item: len(item.parts), reverse=True):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
    return {
        "batch_id": batch_id,
        "import_mode": import_mode,
        "baseline_linked": len(baseline_links),
        "inserted": inserted,
        "skipped_duplicates": skipped_duplicates,
        "merged_duplicates": merged_duplicates,
        "issues": len(issues),
        "sheets": sheets,
    }


def make_import_check_report(staged: dict[str, Any]) -> Path:
    """生成可离线审计的Excel导入检查报告。"""
    report = staged.get("report_payload") if isinstance(staged.get("report_payload"), dict) else {}
    wb = openpyxl.Workbook()
    overview = wb.active
    overview.title = "检查概览"
    overview.append(["项目", "结果"])
    overview_rows = [
        ("来源文件", report.get("file_name") or staged.get("file_name") or ""),
        ("文件SHA-256", report.get("file_sha256") or staged.get("file_sha256") or ""),
        ("预览时间", report.get("created_at") or staged.get("created_at") or ""),
        ("有效记录", report.get("total_rows") or 0),
        ("疑似重复", report.get("duplicate_count") or 0),
        ("默认导入工作表", "、".join(report.get("included_sheets") or [])),
        ("问题数量", len(report.get("issues") or [])),
        ("预览图片", len(staged.get("preview_images") or [])),
    ]
    for row in overview_rows:
        overview.append(list(row))

    mapping_sheet = wb.create_sheet("字段映射")
    mapping_sheet.append(["工作表", "置信等级", "业务字段", "源列", "源表头", "是否冲突"])
    for sheet in report.get("sheets") or []:
        headers = sheet.get("headers") or []
        reverse_mapping = {int(column): key for key, column in (sheet.get("mapping") or {}).items()}
        for column, header in enumerate(headers, start=1):
            key = reverse_mapping.get(column, "")
            mapping_sheet.append([
                sheet.get("sheet") or "",
                sheet.get("mapping_confidence") or "",
                FIELD_BY_KEY.get(key, {}).get("label", ""),
                column,
                header,
                "是" if key in (sheet.get("mapping_conflicts") or []) else "否",
            ])

    issue_sheet = wb.create_sheet("问题明细")
    issue_sheet.append(["工作表", "行号", "问题类型", "说明"])
    for issue in report.get("issues") or []:
        issue_sheet.append([issue.get("sheet") or "", issue.get("row") or "", issue.get("issue_type") or "", issue.get("message") or ""])

    preview_sheet = wb.create_sheet("预览记录")
    preview_headers = ["工作表", "行号", "序号", "日期", "栋号", "楼层", "系统", "问题描述", "状态", "图片数", "重复记录ID"]
    preview_sheet.append(preview_headers)
    for record in report.get("preview_rows") or []:
        values = record.get("values") or {}
        preview_sheet.append([
            record.get("sheet") or "", record.get("row") or "", values.get("serial_no") or "",
            values.get("inspection_date") or "", values.get("building") or "", values.get("floor") or "",
            values.get("system_name") or "", values.get("description") or "", record.get("normalized_status") or "",
            record.get("image_count") or 0, record.get("duplicate_id") or "",
        ])

    correction_sheet = wb.create_sheet("异常处理")
    correction_sheet.append(["工作表", "行号", "字段", "原始值", "修正值", "处理决定"])
    for item in report.get("corrections") or []:
        correction_sheet.append([
            item.get("sheet") or "", item.get("row") or "", item.get("field") or "",
            item.get("original") or "", item.get("current") or "", item.get("decision") or "",
        ])

    for sheet in wb.worksheets:
        for cell in sheet[1]:
            cell.font = openpyxl.styles.Font(bold=True, color="FFFFFF")
            cell.fill = openpyxl.styles.PatternFill("solid", fgColor="173845")
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for column_cells in sheet.columns:
            width = min(48, max(10, max(len(str(cell.value or "")) for cell in column_cells) + 2))
            sheet.column_dimensions[openpyxl.utils.get_column_letter(column_cells[0].column)].width = width
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = openpyxl.styles.Alignment(vertical="top", wrap_text=True)
                if isinstance(cell.value, str) and cell.value.startswith(("=", "+", "-", "@")):
                    cell.value = "'" + cell.value
    output = unique_path(EXPORT_DIR, f"导入检查报告-{safe_filename(Path(str(report.get('file_name') or staged.get('file_name') or '文件')).stem)}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.xlsx")
    wb.save(output)
    return output


def build_management_summary(
    records: list[dict[str, Any]],
    trend: dict[str, Any],
    insights: list[dict[str, Any]],
    *,
    today: date | None = None,
    scope_label: str = "当前筛选范围",
) -> dict[str, Any]:
    """将统计事实归纳为管理层可读结论；不推断未经台账记录支持的根因。"""
    current_day = today or date.today()
    open_rows = [row for row in records if str(row.get("normalized_status") or "") != "已关闭"]

    def overdue(row: dict[str, Any]) -> bool:
        due = dashboard_date(row.get("due_date"))
        return bool(due and due < current_day and str(row.get("normalized_status") or "") != "已关闭")

    def entry(title: str, detail: str, evidence: list[str], *, severity: str = "medium", filter_key: str = "", filter_value: str = "") -> dict[str, Any]:
        return {
            "title": title,
            "detail": detail,
            "evidence": evidence,
            "severity": severity,
            "filter_key": filter_key,
            "filter_value": filter_value,
        }

    if not records:
        return {
            "scope_label": scope_label,
            "headline": "",
            "trend_note": "暂无数据形成趋势判断。",
            "focus_items": [],
            "recommendations": [],
        }

    trend_items = list(trend.get("items") or [])
    if len(trend_items) >= 2:
        previous, latest = trend_items[-2], trend_items[-1]
        backlog_delta = int(latest.get("backlog") or 0) - int(previous.get("backlog") or 0)
        direction = "增加" if backlog_delta > 0 else "减少" if backlog_delta < 0 else "持平"
        headline = (
            f"{latest.get('label')}新增 {int(latest.get('created') or 0)} 条、结案（销项） "
            f"{int(latest.get('closed') or 0)} 条，未关闭存量{direction} "
            f"{abs(backlog_delta)} 条。"
        )
        trend_note = f"与上一周期相比，期末未关闭 {int(previous.get('backlog') or 0)} → {int(latest.get('backlog') or 0)}。"
    else:
        # 单一周期不能说明变化，保留元信息但不在管理摘要堆叠显而易见的总数结论。
        headline = ""
        trend_note = "当前仅有一个有效周期，暂不判断变化趋势。"

    focus_items: list[dict[str, Any]] = []
    a_overdue = [row for row in open_rows if str(row.get("defect_level") or "").upper() == "A" and overdue(row)]
    if a_overdue:
        focus_items.append(entry(
            "A级逾期未关闭需要优先确认",
            f"当前有 {len(a_overdue)} 条 A级缺失超过计划完成日期且尚未关闭。",
            [f"A级逾期 {len(a_overdue)} 条", f"未关闭 {len(open_rows)} 条"],
            severity="high", filter_key="quick_filter", filter_value="overdue",
        ))
    review_rows = [row for row in open_rows if str(row.get("normalized_status") or "") == "待复查"]
    if review_rows:
        focus_items.append(entry(
            "待复查资料需要尽快完成审核",
            f"当前有 {len(review_rows)} 条已进入待复查，尚未形成复查结案。",
            [f"待复查 {len(review_rows)} 条"],
            severity="medium", filter_key="status", filter_value="待复查",
        ))
    missing_assignment = [row for row in open_rows if not row.get("responsible_user_id") or not row.get("due_date")]
    if missing_assignment:
        focus_items.append(entry(
            "部分未关闭缺失缺少责任或期限信息",
            f"当前有 {len(missing_assignment)} 条未关闭缺失尚未完整明确责任人或计划完成日期。",
            [f"待补责任信息 {len(missing_assignment)} 条"],
            severity="medium",
        ))

    contractor_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    system_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in open_rows:
        contractor = str(row.get("contractor_name") or "").strip()
        system_name = str(row.get("system_name") or "").strip()
        if contractor:
            contractor_groups[contractor].append(row)
        if system_name:
            system_groups[system_name].append(row)
    if open_rows and contractor_groups:
        contractor, rows = max(contractor_groups.items(), key=lambda item: (len(item[1]), item[0]))
        share = len(rows) / len(open_rows) * 100
        if len(rows) >= 2 and share >= 30:
            focus_items.append(entry(
                f"未关闭缺失集中在{contractor}",
                f"该包商当前未关闭 {len(rows)} 条，占全部未关闭 {share:.1f}%。",
                [f"未关闭 {len(rows)} 条", f"占比 {share:.1f}%"],
                filter_key="contractor_name", filter_value=contractor,
            ))
    if open_rows and system_groups:
        system_name, rows = max(system_groups.items(), key=lambda item: (len(item[1]), item[0]))
        if len(rows) >= 3:
            keywords = dashboard_keywords(rows, limit=1)
            keyword_note = f"；高频问题“{keywords[0]['label']}”涉及 {keywords[0]['count']} 条" if keywords else ""
            focus_items.append(entry(
                f"{system_name}缺失需要专项关注",
                f"该系统当前未关闭 {len(rows)} 条{keyword_note}。",
                [f"未关闭 {len(rows)} 条"],
                filter_key="system_name", filter_value=system_name,
            ))

    recommendations: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for insight in insights:
        key = (str(insight.get("filter_key") or ""), str(insight.get("filter_value") or ""), str(insight.get("action") or ""))
        if key in seen:
            continue
        seen.add(key)
        recommendations.append({
            "title": str(insight.get("title") or "重点缺失需要跟进"),
            "action": str(insight.get("action") or "请在本周 Review 中确认下一步。"),
            "evidence": list(insight.get("evidence") or []),
            "severity": str(insight.get("severity") or "medium"),
            "filter_key": str(insight.get("filter_key") or ""),
            "filter_value": str(insight.get("filter_value") or ""),
        })
        if len(recommendations) >= 3:
            break
    # 只返回由规则命中的可追溯建议；不以通用口号填充管理摘要。
    return {
        "scope_label": scope_label,
        "headline": headline,
        "trend_note": trend_note,
        "focus_items": focus_items[:3],
        "recommendations": recommendations[:3],
    }



def build_local_engineering_support(
    records: list[dict[str, Any]],
    *,
    limit: int = 4,
) -> dict[str, Any]:
    """生成只读的工程核查项与相似已关闭记录参考。

    不调用网络、不访问图片，也不把关键词相似误称为技术结论。相似记录仅供工程师
    回看既往处理方式，不能作为本次复查通过或结案的依据。
    """
    open_rows = [row for row in records if str(row.get("normalized_status") or "") != "已关闭"]
    closed_rows = [row for row in records if str(row.get("normalized_status") or "") == "已关闭"]

    def item(
        title: str,
        detail: str,
        action: str,
        evidence: list[str],
        *,
        severity: str = "medium",
        filter_key: str = "",
        filter_value: str = "",
    ) -> dict[str, Any]:
        return {
            "title": title,
            "detail": detail,
            "action": action,
            "evidence": evidence,
            "severity": severity,
            "filter_key": filter_key,
            "filter_value": filter_value,
        }

    checks: list[dict[str, Any]] = []
    if not records:
        return {
            "mode": "本地核查：仅基于当前筛选范围的台账字段与关键词，不调用 AI 或外部服务。",
            "checks": [],
            "similar_closed_cases": [],
        }

    review_rows = [row for row in open_rows if str(row.get("normalized_status") or "") == "待复查"]
    if review_rows:
        checks.append(item(
            "先完成待复查资料的人工核对",
            f"当前有 {len(review_rows)} 条已具备整改资料、尚待工程师核对的缺失。",
            "逐项比对缺失照片、整改照片和整改说明；确认一致后审核通过并结案。",
            [f"待复查 {len(review_rows)} 条"],
            filter_key="status", filter_value="待复查",
        ))

    missing_assignment = [
        row for row in open_rows
        if not str(row.get("responsible_name") or row.get("responsible_user_id") or "").strip()
        or not str(row.get("due_date") or "").strip()
    ]
    if missing_assignment:
        checks.append(item(
            "补齐责任人或计划完成日期",
            f"有 {len(missing_assignment)} 条未关闭缺失缺少责任人或计划完成日期。",
            "在台账详情补充责任、计划日期后，再纳入包商周度跟踪。",
            [f"待补信息 {len(missing_assignment)} 条"],
        ))

    missing_location = [
        row for row in open_rows
        if not str(row.get("system_name") or "").strip()
        or not str(row.get("building") or "").strip()
        or not str(row.get("position") or "").strip()
    ]
    if missing_location:
        checks.append(item(
            "补充系统或位置定位信息",
            f"有 {len(missing_location)} 条未关闭缺失的系统、栋号或位置描述不完整。",
            "补充最小定位信息后再做系统专项统计，避免把不同位置的问题混为一类。",
            [f"定位信息不完整 {len(missing_location)} 条"],
        ))

    system_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in open_rows:
        system_name = str(row.get("system_name") or "").strip()
        if system_name:
            system_groups[system_name].append(row)
    if open_rows and system_groups:
        system_name, rows = max(system_groups.items(), key=lambda pair: (len(pair[1]), pair[0]))
        share = len(rows) / len(open_rows)
        if len(rows) >= 3 and share >= 0.30:
            keywords = dashboard_keywords(rows, limit=1)
            keyword_note = f"；高频词“{keywords[0]['label']}”涉及 {keywords[0]['count']} 条" if keywords else ""
            checks.append(item(
                f"对 {system_name} 开展专项核查",
                f"该系统未关闭 {len(rows)} 条，占当前未关闭 {share * 100:.1f}%{keyword_note}。",
                "对照设计、施工与调试资料核对共性问题；专项核查结论仍需由工程师现场确认。",
                [f"未关闭 {len(rows)} 条", f"占比 {share * 100:.1f}%"],
                filter_key="system_name", filter_value=system_name,
            ))

    # 相似性只采用可解释的“同系统 + 文本关键词/相似度”，避免把模型猜测写入工程判断。
    def score_case(source: dict[str, Any], reference: dict[str, Any]) -> tuple[float, list[str]]:
        source_system = str(source.get("system_name") or "").strip()
        reference_system = str(reference.get("system_name") or "").strip()
        source_text = normalize_text(source.get("description") or "")
        reference_text = normalize_text(reference.get("description") or "")
        source_terms = {entry["label"] for entry in dashboard_keywords([source], limit=24)}
        reference_terms = {entry["label"] for entry in dashboard_keywords([reference], limit=24)}
        overlap = sorted(source_terms & reference_terms, key=lambda value: (-len(value), value))[:2]
        ratio = SequenceMatcher(None, source_text, reference_text).ratio() if source_text and reference_text else 0.0
        same_system = bool(source_system and source_system == reference_system)
        same_building = bool(source.get("building") and source.get("building") == reference.get("building"))
        score = (0.42 if same_system else 0.0) + min(0.36, len(overlap) * 0.18) + ratio * 0.18 + (0.04 if same_building else 0.0)
        evidence: list[str] = []
        if same_system:
            evidence.append(f"同系统：{source_system}")
        if overlap:
            evidence.append(f"共同关键词：{'、'.join(overlap)}")
        elif ratio >= 0.62:
            evidence.append("问题描述文本相近")
        if same_building:
            evidence.append(f"同栋号：{source.get('building')}")
        return score, evidence

    priorities = sorted(
        open_rows,
        key=lambda row: (
            0 if str(row.get("defect_level") or "").upper() == "A" else 1,
            0 if str(row.get("normalized_status") or "") == "待复查" else 1,
            int(row.get("id") or 0),
        ),
    )[:18]
    similar_cases: list[dict[str, Any]] = []
    used_references: set[int] = set()
    for source in priorities:
        candidates: list[tuple[float, list[str], dict[str, Any]]] = []
        for reference in closed_rows:
            reference_id = int(reference.get("id") or 0)
            if reference_id in used_references:
                continue
            score, evidence = score_case(source, reference)
            if score >= 0.58 and evidence:
                candidates.append((score, evidence, reference))
        if not candidates:
            continue
        score, evidence, reference = max(candidates, key=lambda value: (value[0], int(value[2].get("id") or 0)))
        reference_id = int(reference.get("id") or 0)
        used_references.add(reference_id)
        similar_cases.append({
            "source_id": int(source.get("id") or 0),
            "reference_id": reference_id,
            "source_description": str(source.get("description") or "")[:72],
            "reference_description": str(reference.get("description") or "")[:72],
            "evidence": evidence,
            "score": round(score, 2),
        })
        if len(similar_cases) >= limit:
            break

    severity_order = {"high": 0, "medium": 1, "low": 2}
    checks.sort(key=lambda value: (severity_order.get(str(value.get("severity")), 9), value["title"]))
    return {
        "mode": "本地核查：仅基于当前筛选范围的台账字段与关键词，不调用 AI 或外部服务。",
        "checks": checks[:limit],
        "similar_closed_cases": similar_cases,
    }


def make_weekly_review_ppt(
    filters: dict[str, Any],
    trend_window: str = "auto",
    scope_info: dict[str, Any] | None = None,
    trend_granularity: str = "auto",
) -> Path:
    """生成可直接用于周度Review的四页PPT；只读取台账，不写入业务数据。"""
    sql_tail, params = build_query(filters, include_order=False)
    with db() as conn:
        source_rows = conn.execute(
            """
            SELECT d.id, d.inspection_date, d.created_at, d.due_date, d.normalized_status,
                   d.defect_level, d.building, d.floor, d.position, d.system_name,
                   d.description, d.contractor_name, d.responsible_user_id,
                   d.defect_theme_id, d.theme_source, t.name AS defect_theme_name,
                   (SELECT display_name FROM users WHERE id = d.responsible_user_id) AS responsible_name
            """ + sql_tail,
            params,
        ).fetchall()
        event_rows = conn.execute(
            "SELECT defect_id, event_type, from_status, to_status, created_at FROM defect_events ORDER BY id"
        ).fetchall()
    rows = [row_to_dict(row) or {} for row in source_rows]
    themes = get_defect_themes()
    for row in rows:
        row["theme"] = effective_theme_for_row(row, themes)
    today = date.today()
    trend = build_dashboard_trend(rows, event_rows, trend_window, trend_granularity)
    scope = dict(scope_info or {})
    scope_label = str(scope.get("label") or ("当前筛选范围" if filters else "全部有效台账"))
    insights = build_local_insights(rows, trend, today=today, scope=str(scope.get("key") or "all"))
    management_summary = build_management_summary(rows, trend, insights, today=today, scope_label=scope_label)

    def is_overdue(row: dict[str, Any]) -> bool:
        due = dashboard_date(row.get("due_date"))
        return bool(due and due < today and row.get("normalized_status") != "已关闭")

    open_rows = [row for row in rows if row.get("normalized_status") != "已关闭"]
    overdue_count = sum(is_overdue(row) for row in open_rows)
    a_open = sum(str(row.get("defect_level") or "").upper() == "A" for row in open_rows)
    review_count = sum(row.get("normalized_status") == "待复查" for row in rows)
    closed_count = sum(row.get("normalized_status") == "已关闭" for row in rows)
    priority_rows = sorted(
        open_rows,
        key=lambda row: (
            0 if str(row.get("defect_level") or "").upper() == "A" and is_overdue(row)
            else 1 if is_overdue(row)
            else 2 if str(row.get("defect_level") or "").upper() == "A"
            else 3 if row.get("normalized_status") == "待复查" else 4,
            dashboard_date(row.get("due_date")) or date.max,
            int(row.get("id") or 0),
        ),
    )[:6]

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    purple = RGBColor(108, 65, 130)
    dark_purple = RGBColor(63, 41, 72)
    ink = RGBColor(48, 42, 55)
    muted = RGBColor(103, 94, 113)
    pale = RGBColor(247, 243, 248)
    lavender = RGBColor(235, 225, 240)
    teal = RGBColor(50, 140, 128)
    amber = RGBColor(183, 134, 45)
    risk = RGBColor(177, 60, 67)

    def short(value: Any, limit: int) -> str:
        raw = re.sub(r"\s+", " ", str(value or "")).strip()
        return raw if len(raw) <= limit else raw[: max(1, limit - 1)] + "…"

    def add_text(
        slide: Any,
        text_value: str,
        left: float,
        top: float,
        width: float,
        height: float,
        *,
        size: int = 16,
        bold: bool = False,
        color: Any = None,
        align: Any = PP_ALIGN.LEFT,
    ) -> Any:
        box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
        frame = box.text_frame
        frame.clear()
        frame.word_wrap = True
        frame.margin_left = frame.margin_right = Inches(0)
        frame.margin_top = frame.margin_bottom = Inches(0)
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        paragraph = frame.paragraphs[0]
        paragraph.alignment = align
        paragraph.text = text_value
        paragraph.font.name = "Microsoft YaHei"
        paragraph.font.size = Pt(size)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = color or ink
        return box

    def add_rule(slide: Any, left: float, top: float, width: float, *, color: Any = purple) -> None:
        rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(0.035))
        rule.fill.solid(); rule.fill.fore_color.rgb = color
        rule.line.fill.background()

    def add_header(slide: Any, title: str, subtitle: str, page_no: int) -> None:
        add_rule(slide, 0.0, 0.0, 13.333, color=purple)
        add_text(slide, title, 0.72, 0.42, 11.55, 0.52, size=36, bold=True, color=dark_purple)
        add_text(slide, subtitle, 0.75, 1.05, 11.2, 0.28, size=12, color=muted)
        add_rule(slide, 0.72, 1.43, 11.9, color=lavender)
        add_text(slide, f"消防缺失闭环台账  ·  周度 Review  ·  {page_no} / 4", 0.75, 7.06, 8.4, 0.18, size=10, color=muted)
        add_text(slide, datetime.now().strftime("生成于 %Y-%m-%d %H:%M"), 9.7, 7.06, 2.9, 0.18, size=10, color=muted, align=PP_ALIGN.RIGHT)

    def add_metric(slide: Any, label: str, value: int, left: float, color: Any) -> None:
        add_text(slide, str(value), left, 5.68, 1.0, 0.44, size=28, bold=True, color=color)
        add_text(slide, label, left + 1.05, 5.77, 1.2, 0.24, size=14, color=muted)

    # 1. 本周管理结论：用结论驱动，而不是堆叠仪表盘卡片。
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(slide, "本周管理结论", scope_label, 1)
    add_text(slide, management_summary["headline"], 0.76, 1.78, 11.65, 0.58, size=24, bold=True, color=dark_purple)
    add_text(slide, management_summary["trend_note"], 0.76, 2.43, 11.3, 0.34, size=16, color=muted)
    focus_items = management_summary.get("focus_items") or []
    add_text(slide, "需重点关注", 0.76, 3.05, 3.0, 0.3, size=18, bold=True, color=purple)
    if focus_items:
        for index, item in enumerate(focus_items[:3]):
            top = 3.48 + index * 0.63
            tone = risk if item.get("severity") == "high" else amber
            add_rule(slide, 0.78, top + 0.12, 0.18, color=tone)
            add_text(slide, item["title"], 1.08, top, 4.85, 0.25, size=16, bold=True, color=ink)
            add_text(slide, short(item["detail"], 49), 6.15, top, 6.0, 0.28, size=16, color=muted)
    else:
        add_text(slide, "当前范围未发现需要特别升级处理的风险项。", 0.78, 3.54, 11.0, 0.32, size=16, color=muted)
    add_metric(slide, "未关闭", len(open_rows), 0.78, risk if overdue_count else dark_purple)
    add_metric(slide, "A级未关闭", a_open, 3.15, amber if a_open else dark_purple)
    add_metric(slide, "逾期", overdue_count, 5.52, risk if overdue_count else dark_purple)
    add_metric(slide, "待复查", review_count, 7.89, teal if review_count else dark_purple)
    add_metric(slide, "已关闭", closed_count, 10.26, teal)

    # 2. 变化趋势：使用原生PowerPoint折线图，确保Office/WPS可编辑。
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    trend_title = management_summary["headline"] if trend.get("items") else "暂无足够日期数据形成趋势判断"
    add_header(slide, "缺失变化趋势", short(trend_title, 52), 2)
    trend_items = list(trend.get("items") or [])[-8:]
    if trend_items:
        chart_data = CategoryChartData()
        chart_data.categories = [str(item.get("label") or "") for item in trend_items]
        chart_data.add_series("新增", [int(item.get("created") or 0) for item in trend_items])
        chart_data.add_series("结案（销项）", [int(item.get("closed") or 0) for item in trend_items])
        chart_data.add_series("期末未关闭", [int(item.get("backlog") or 0) for item in trend_items])
        chart_frame = slide.shapes.add_chart(XL_CHART_TYPE.LINE_MARKERS, Inches(0.82), Inches(1.78), Inches(11.72), Inches(4.65), chart_data)
        chart = chart_frame.chart
        chart.has_legend = True
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.has_title = False
        chart.value_axis.has_major_gridlines = True
        chart.value_axis.major_gridlines.format.line.color.rgb = RGBColor(231, 224, 234)
        chart.value_axis.tick_labels.font.name = "Microsoft YaHei"
        chart.value_axis.tick_labels.font.size = Pt(11)
        chart.category_axis.tick_labels.font.name = "Microsoft YaHei"
        chart.category_axis.tick_labels.font.size = Pt(11)
        for series, color in zip(chart.series, (purple, teal, amber)):
            series.format.line.color.rgb = color
            series.format.line.width = Pt(2.5)
            series.marker.format.fill.solid(); series.marker.format.fill.fore_color.rgb = color
            series.marker.format.line.color.rgb = RGBColor(255, 255, 255)
        add_text(slide, "新增与结案反映当期活动；期末未关闭用于观察存量压力。", 0.84, 6.52, 11.5, 0.24, size=12, color=muted)
    else:
        add_text(slide, "当前范围缺少有效日期数据，暂不生成趋势图。", 0.82, 3.15, 11.2, 0.5, size=24, bold=True, color=muted, align=PP_ALIGN.CENTER)

    # 3. 风险集中与建议：左右两栏为事实和建议，避免内容重复。
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(slide, "风险集中与建议动作", "所有建议均来自当前范围内的台账事实，可回到总览和台账复核。", 3)
    add_text(slide, "风险集中", 0.82, 1.82, 4.6, 0.3, size=20, bold=True, color=purple)
    add_text(slide, "建议动作", 6.85, 1.82, 4.6, 0.3, size=20, bold=True, color=purple)
    add_rule(slide, 6.42, 1.78, 0.035, color=lavender)
    focus_items = management_summary.get("focus_items") or []
    recommendations = management_summary.get("recommendations") or []
    for index in range(3):
        top = 2.35 + index * 1.33
        if index < len(focus_items):
            item = focus_items[index]
            tone = risk if item.get("severity") == "high" else amber
            add_text(slide, f"{index + 1:02d}", 0.82, top, 0.45, 0.3, size=16, bold=True, color=tone)
            add_text(slide, short(item["title"], 27), 1.35, top, 4.7, 0.28, size=17, bold=True, color=ink)
            add_text(slide, short(item["detail"], 50), 1.35, top + 0.37, 4.7, 0.56, size=16, color=muted)
        if index < len(recommendations):
            item = recommendations[index]
            add_text(slide, f"{index + 1:02d}", 6.85, top, 0.45, 0.3, size=16, bold=True, color=teal)
            add_text(slide, short(item["title"], 27), 7.38, top, 4.7, 0.28, size=17, bold=True, color=ink)
            add_text(slide, short(item["action"], 58), 7.38, top + 0.37, 4.7, 0.56, size=16, color=muted)
    if not focus_items and not recommendations:
        add_text(slide, "当前范围暂无需要升级处理的风险和建议。", 0.82, 3.2, 11.5, 0.45, size=20, color=muted, align=PP_ALIGN.CENTER)

    # 4. 待办明细：只保留六条最优先记录，避免把台账整页复制进PPT。
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(slide, "Review 待办与决策点", "按A级逾期、逾期、A级未关闭、待复查和责任信息缺失排序。", 4)
    if priority_rows:
        columns = [0.58, 0.88, 1.17, 1.72, 3.86, 1.55, 1.62]
        table_shape = slide.shapes.add_table(len(priority_rows) + 1, len(columns), Inches(0.7), Inches(1.78), Inches(11.92), Inches(4.93))
        table = table_shape.table
        for column, width in zip(table.columns, columns):
            column.width = Inches(width)
        headers = ["编号", "等级", "状态", "位置", "问题描述", "责任 / 期限", "本周确认"]
        for col_index, title in enumerate(headers):
            cell = table.cell(0, col_index)
            cell.fill.solid(); cell.fill.fore_color.rgb = dark_purple
            cell.text = title
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            paragraph = cell.text_frame.paragraphs[0]
            paragraph.alignment = PP_ALIGN.CENTER
            paragraph.font.name = "Microsoft YaHei"; paragraph.font.size = Pt(16); paragraph.font.bold = True; paragraph.font.color.rgb = RGBColor(255, 255, 255)
        for row_index, row in enumerate(priority_rows, 1):
            location = " / ".join(value for value in [row.get("building"), row.get("floor"), row.get("position")] if value) or "—"
            if str(row.get("defect_level") or "").upper() == "A" and is_overdue(row):
                decision = "确认资源与关闭计划"
            elif is_overdue(row):
                decision = "确认延期原因"
            elif row.get("normalized_status") == "待复查":
                decision = "确认通过或驳回"
            else:
                decision = "确认责任与期限"
            values = [
                str(row.get("id") or "—"),
                str(row.get("defect_level") or "—"),
                str(row.get("normalized_status") or "—"),
                short(location, 16),
                short(row.get("description"), 30),
                short(f"{row.get('responsible_name') or '未分派'} / {row.get('due_date') or '未定'}", 19),
                decision,
            ]
            for col_index, value in enumerate(values):
                cell = table.cell(row_index, col_index)
                cell.fill.solid(); cell.fill.fore_color.rgb = RGBColor(255, 255, 255) if row_index % 2 else pale
                cell.text = value
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.margin_left = cell.margin_right = Inches(0.06)
                paragraph = cell.text_frame.paragraphs[0]
                paragraph.alignment = PP_ALIGN.CENTER if col_index in {0, 1, 2} else PP_ALIGN.LEFT
                paragraph.font.name = "Microsoft YaHei"; paragraph.font.size = Pt(16); paragraph.font.color.rgb = ink
        add_text(slide, "本页用于 Review 决策与跟踪；完整照片和历史记录请回到台账详情核对。", 0.74, 6.75, 11.5, 0.2, size=11, color=muted)
    else:
        add_text(slide, "当前范围暂无需要优先 Review 的未关闭记录。", 0.82, 3.15, 11.2, 0.5, size=24, bold=True, color=muted, align=PP_ALIGN.CENTER)

    output = unique_path(EXPORT_DIR, f"周度缺失Review-{datetime.now().strftime('%Y%m%d-%H%M%S')}.pptx")
    prs.save(output)
    return output

def make_export(filters: dict[str, Any], summary_dimensions: list[str] | None = None) -> Path:
    summary_dimensions = summary_dimensions or DEFAULT_SUMMARY_DIMENSIONS
    sql_tail, params = build_query(filters)
    with db() as conn:
        rows = conn.execute(
            """
            SELECT d.*, p.name AS package_type_name, t.name AS defect_theme_name, dt.name AS defect_term_name, dt.name AS defect_term_name,
                   (SELECT display_name FROM users WHERE id = d.responsible_user_id) AS responsible_name,
                   (SELECT display_name FROM users WHERE id = d.reviewer_user_id) AS reviewer_name,
                   (SELECT COUNT(*) FROM attachments a WHERE a.defect_id = d.id) AS attachment_count,
                   (SELECT GROUP_CONCAT(NULLIF(a.file_path, ''), CHAR(10))
                    FROM attachments a WHERE a.defect_id = d.id) AS attachment_paths
            """
            + sql_tail,
            params,
        ).fetchall()
        closure_events: dict[int, dict[str, Any]] = {}
        defect_ids = [int(row["id"]) for row in rows]
        # 分块查询避免旧版SQLite的绑定变量数量上限影响1万条台账导出。
        for offset in range(0, len(defect_ids), 500):
            chunk = defect_ids[offset:offset + 500]
            placeholders = ",".join("?" for _ in chunk)
            event_rows = conn.execute(
                f"""
                SELECT e.*,
                       COALESCE(e.actor_username, u.username) AS login_username
                FROM defect_events e
                JOIN (
                    SELECT defect_id, MAX(id) AS event_id
                    FROM defect_events
                    WHERE to_status = '已关闭' AND defect_id IN ({placeholders})
                    GROUP BY defect_id
                ) latest ON latest.event_id = e.id
                LEFT JOIN users u ON u.id = e.user_id
                """,
                chunk,
            ).fetchall()
            closure_events.update({int(entry["defect_id"]): row_to_dict(entry) or {} for entry in event_rows})

    themes = get_defect_themes()
    terms = get_defect_terms()
    rows = [row_to_dict(row) or {} for row in rows]
    for row in rows:
        row["theme"] = effective_theme_for_row(row, themes)
        row["term"] = effective_term_for_row(row, terms)
        row["defect_theme_name"] = row["theme"]["name"]
        row["defect_term_name"] = row["term"]["name"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "统计汇总"
    ws.append(["缺失汇总导出"])
    ws.append(["导出时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
    ws.append(["导出行数", len(rows)])
    ws.append([])
    ws.append(["维度", "项目", "数量"])
    row_keys = {
        "status": "normalized_status",
        "level": "defect_level",
        "package": "package_type_name",
        "building": "building",
        "floor": "floor",
        "system": "system_name",
        "inspector": "inspector",
        "date": "inspection_date",
        "source": "source_file",
        "theme": "defect_theme_name",
    }
    for dimension_key in summary_dimensions:
        title = SUMMARY_DIMENSIONS[dimension_key]["label"]
        key = row_keys[dimension_key]
        counts: dict[str, int] = {}
        for row in rows:
            label = row[key] or "未填写"
            counts[label] = counts.get(label, 0) + 1
        for label, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
            ws.append([title, label, count])
    ws["A1"].font = openpyxl.styles.Font(bold=True, size=16, color="2F3A4A")
    for cell in ws[5]:
        cell.font = openpyxl.styles.Font(bold=True, color="FFFFFF")
        cell.fill = openpyxl.styles.PatternFill("solid", fgColor="2F3A4A")
    ws.freeze_panes = "A6"
    ws.auto_filter.ref = f"A5:C{max(5, ws.max_row)}"
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 24
    ws.column_dimensions["C"].width = 10

    detail = wb.create_sheet("缺失明细")
    headers = [
        "ID",
        "记录状态",
        "合并目标ID",
        "原始资料来源",
        "字段变化数",
        "包案类型",
        "缺失主题",
        "主题来源",
        "规范缺失词",
        "规范词确认来源",
        *[FIELD_BY_KEY[key]["label"] for key in EXPORT_FIELD_KEYS],
        "归一状态",
        "责任人",
        "责任单位",
        "计划完成日期",
        "复查人",
        "复查时间",
        "审核备注",
        "关闭方式",
        "登录账号",
        "来源文件",
        "Sheet",
        "来源行",
        "照片数",
        "照片本地路径",
    ]
    detail.append(headers)
    for row in rows:
        closure_event = closure_events.get(int(row["id"])) if row["normalized_status"] == "已关闭" else None
        closure_method = (
            closure_method_from_event_type(str(closure_event.get("event_type") or ""))
            if closure_event else ("历史导入关闭" if row["normalized_status"] == "已关闭" else "")
        )
        closure_username = str(closure_event.get("login_username") or "") if closure_event else ""
        detail.append(
            [
                row["id"],
                row["record_state"] or "active",
                row["merged_into_id"] or "",
                row["baseline_kind"] or "",
                len(defect_field_differences(row_to_dict(row) or {})),
                row["package_type_name"] or "",
                row["defect_theme_name"] or "未归类",
                row["theme"].get("source") or "unclassified",
                row["defect_term_name"] or "未归类",
                row["term"].get("source") or "unclassified",
                *[row[key] or "" for key in EXPORT_FIELD_KEYS],
                row["normalized_status"],
                row["responsible_name"] or "",
                row["responsible_unit"] or "",
                row["due_date"] or "",
                row["reviewer_name"] or "",
                row["reviewed_at"] or "",
                row["review_note"] or "",
                closure_method,
                closure_username,
                row["source_file"],
                row["source_sheet"],
                row["source_row"],
                row["attachment_count"],
                row["attachment_paths"] or "",
            ]
        )
    for cell in detail[1]:
        cell.font = openpyxl.styles.Font(bold=True, color="FFFFFF")
        cell.fill = openpyxl.styles.PatternFill("solid", fgColor="2F3A4A")
    detail.freeze_panes = "A2"
    detail.auto_filter.ref = detail.dimensions
    widths = [8, 16, 10, 14, 12, 12, 12, 22, 14, 28, 12, 16, 16, 18, 16, 14, 18, 14, 14, 16, 14, 18, 24, 18, 12, 10, 10, 36]
    widths.extend([16] * max(0, len(headers) - len(widths)))
    for index, width in enumerate(widths, start=1):
        detail.column_dimensions[openpyxl.utils.get_column_letter(index)].width = width
    for row in detail.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = openpyxl.styles.Alignment(vertical="top", wrap_text=True)

    # 所有业务文本按普通字符串导出，防止表格内容被解释为公式。
    for worksheet in wb.worksheets:
        for row in worksheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith(("=", "+", "-", "@")):
                    cell.value = "'" + cell.value
    output = unique_path(EXPORT_DIR, f"缺失汇总导出-{datetime.now().strftime('%Y%m%d-%H%M%S')}.xlsx")
    wb.save(output)
    return output


def make_photo_zip(filters: dict[str, Any]) -> Path:
    sql_tail, params = build_query(filters, include_order=False)
    with db() as conn:
        rows = conn.execute(
            """
            SELECT a.*, d.id AS defect_id, d.source_file, d.source_row, d.description
            FROM attachments a
            JOIN defects d ON d.id = a.defect_id
            LEFT JOIN package_types p ON p.id = d.package_type_id
            """
            + sql_tail.replace(" FROM defects d LEFT JOIN package_types p ON p.id = d.package_type_id", ""),
            params,
        ).fetchall()

    output = unique_path(EXPORT_DIR, f"缺失照片-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip")
    manifest = []
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for row in rows:
            file_path = try_resolve_stored_path(str(row["file_path"] or ""))
            if file_path is None or ATTACHMENT_DIR.resolve() not in file_path.parents:
                continue
            manifest.append(
                {
                    "defect_id": row["defect_id"],
                    "photo_type": row["photo_type"],
                    "source_ref": row["source_ref"],
                    "file_path": str(file_path),
                    "description": row["description"],
                }
            )
            if file_path.exists():
                arcname = f"{row['defect_id']}/{safe_filename(row['photo_type'])}-{file_path.name}"
                zf.write(file_path, arcname)
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return output


def preview_review_results(path: Path, file_name: str, user: dict[str, Any]) -> dict[str, Any]:
    """校验审核结果包，并建立只属于当前账号的提交预览。"""
    parsed = read_result_package(path)
    task_id = str(parsed["meta"].get("task_id") or "")
    source_ledger_id = str(parsed["meta"].get("source_ledger_id") or "")
    items = []
    with db() as conn:
        current_ledger_id = ledger_instance_id(conn)
        if source_ledger_id != current_ledger_id:
            raise ReviewPackageError("审核结果包不属于当前台账。")
        for result in parsed["items"]:
            defect_id = int(result["source_defect_id"])
            defect = conn.execute(
                "SELECT id,description,record_state,updated_at,created_at FROM defects WHERE id=?",
                (defect_id,),
            ).fetchone()
            status = "matched"
            message = "可以导入"
            if defect is None:
                status, message = "missing", "原台账中不存在该记录"
            elif defect["record_state"] != "active":
                status, message = "inactive", "原记录已作废或合并"
            elif (defect["updated_at"] or defect["created_at"] or "") != result["record_version"]:
                status, message = "conflict", "原记录在任务导出后已发生变化"
            existing = conn.execute(
                "SELECT * FROM external_review_feedback WHERE task_id=? AND defect_id=?",
                (task_id, defect_id),
            ).fetchone()
            if status == "matched" and existing:
                same = all(
                    str(existing[key] or "") == str(result[key] or "")
                    for key in ("conclusion", "comment", "reviewer_name", "reviewed_at")
                )
                status, message = ("unchanged", "相同结果已导入") if same else ("update", "将更新同一任务的审核结果")
            items.append({
                **result,
                "description": defect["description"] if defect else "",
                "match_status": status,
                "message": message,
            })
    token = uuid.uuid4().hex
    write_staged(token, {
        "kind": "review_result",
        "path": str(path),
        "file_name": file_name,
        "task_id": task_id,
        "source_ledger_id": source_ledger_id,
        "previewed_by_user_id": user["id"],
        "created_at": now_iso(),
    })
    return {
        "preview_token": token,
        "task_id": task_id,
        "file_name": file_name,
        "items": items,
        "matched_count": sum(item["match_status"] in {"matched", "update"} for item in items),
        "unchanged_count": sum(item["match_status"] == "unchanged" for item in items),
        "conflict_count": sum(item["match_status"] not in {"matched", "update", "unchanged"} for item in items),
    }


def commit_review_results(token: str, user: dict[str, Any]) -> dict[str, int]:
    staged = read_staged(token)
    if staged.get("kind") != "review_result" or staged.get("previewed_by_user_id") != user["id"]:
        raise PermissionError("审核结果预览无效或不属于当前账号。")
    path = Path(str(staged.get("path") or "")).resolve()
    if STAGING_DIR.resolve() not in path.parents or not path.is_file():
        raise ReviewPackageError("审核结果预览文件已失效。")
    parsed = read_result_package(path)
    task_id = str(parsed["meta"].get("task_id") or "")
    imported = updated = unchanged = conflicts = 0
    with db() as conn:
        if str(parsed["meta"].get("source_ledger_id") or "") != ledger_instance_id(conn):
            raise ReviewPackageError("审核结果包不属于当前台账。")
        for result in parsed["items"]:
            defect_id = int(result["source_defect_id"])
            defect = conn.execute("SELECT * FROM defects WHERE id=?", (defect_id,)).fetchone()
            if not defect or defect["record_state"] != "active" or (defect["updated_at"] or defect["created_at"] or "") != result["record_version"]:
                conflicts += 1
                continue
            before_row = conn.execute(
                "SELECT * FROM external_review_feedback WHERE task_id=? AND defect_id=?",
                (task_id, defect_id),
            ).fetchone()
            before = row_to_dict(before_row)
            after_fields = {key: str(result.get(key) or "") for key in ("conclusion", "comment", "reviewer_name", "reviewed_at")}
            if before and all(str(before.get(key) or "") == value for key, value in after_fields.items()):
                unchanged += 1
                continue
            conn.execute(
                """
                INSERT INTO external_review_feedback(
                    task_id,defect_id,conclusion,comment,reviewer_name,reviewed_at,source_record_version,
                    result_saved_at,imported_by_user_id,imported_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(task_id,defect_id) DO UPDATE SET
                    conclusion=excluded.conclusion,comment=excluded.comment,reviewer_name=excluded.reviewer_name,
                    reviewed_at=excluded.reviewed_at,source_record_version=excluded.source_record_version,
                    result_saved_at=excluded.result_saved_at,imported_by_user_id=excluded.imported_by_user_id,
                    imported_at=excluded.imported_at
                """,
                (
                    task_id, defect_id, result["conclusion"], result.get("comment") or "", result["reviewer_name"],
                    result["reviewed_at"], result["record_version"], result.get("saved_at") or "", user["id"], now_iso(),
                ),
            )
            after_row = conn.execute(
                "SELECT * FROM external_review_feedback WHERE task_id=? AND defect_id=?",
                (task_id, defect_id),
            ).fetchone()
            audit(
                conn, user["id"], "import_external_review", "defect", defect_id,
                before=before, after=row_to_dict(after_row), detail=f"任务 {task_id[:8]}",
            )
            note = f"{result['conclusion']}：{str(result.get('comment') or '').strip()}".rstrip("：")
            add_defect_event(
                conn, defect_id, user["id"], "外部审核回传",
                defect["normalized_status"], defect["normalized_status"], note[:500],
            )
            if before:
                updated += 1
            else:
                imported += 1
        audit(conn, user["id"], "import_review_result_package", "review_task", task_id, detail=staged.get("file_name") or "")
    path.unlink(missing_ok=True)
    staged_meta_path(token).unlink(missing_ok=True)
    return {"imported": imported, "updated": updated, "unchanged": unchanged, "conflicts": conflicts}


class AppHandler(SimpleHTTPRequestHandler):
    server_version = "MissingSummary"

    def end_headers(self) -> None:
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        # 访问日志不能影响页面响应；云桌面或杀毒占用日志文件时降级跳过。
        try:
            line = f"{now_iso()} {self.client_address[0]} {format % args}\n"
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with ACCESS_LOG_LOCK:
                with (LOG_DIR / "access.log").open("a", encoding="utf-8") as stream:
                    stream.write(line)
        except Exception as exc:
            write_runtime_log("access-error.log", f"访问日志写入失败：{exc}")

    def translate_path(self, path: str) -> str:
        route = unquote(urlparse(path).path)
        if route == "/" or not route.startswith("/static/"):
            return str(RESOURCE_STATIC_DIR / "index.html")
        relative = route.removeprefix("/static/").replace("\\", "/")
        candidate = (RESOURCE_STATIC_DIR / relative).resolve()
        root = RESOURCE_STATIC_DIR.resolve()
        if candidate != root and root not in candidate.parents:
            return str(RESOURCE_STATIC_DIR / "index.html")
        return str(candidate)

    def _dispatch_api(self, parsed: Any, handler: Any) -> None:
        try:
            validate_api_request_source(self)
            with api_request_scope():
                handler(parsed)
        except Exception as exc:
            handle_exception(self, exc)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/"):
            self._dispatch_api(parsed, self.handle_api_get)
            return
        super().do_GET()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/"):
            self._dispatch_api(parsed, self.handle_api_post)
            return
        response_error(self, "请求的资源不存在。", HTTPStatus.NOT_FOUND)

    def do_PUT(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/"):
            self._dispatch_api(parsed, self.handle_api_put)
            return
        response_error(self, "请求的资源不存在。", HTTPStatus.NOT_FOUND)

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/"):
            self._dispatch_api(parsed, self.handle_api_delete)
            return
        response_error(self, "请求的资源不存在。", HTTPStatus.NOT_FOUND)

    def do_OPTIONS(self) -> None:
        response_error(self, "不支持跨域请求。", HTTPStatus.METHOD_NOT_ALLOWED)

    def handle_api_get(self, parsed: Any) -> None:
        query = parse_qs(parsed.query)
        try:
            if parsed.path == "/api/meta":
                setup = setup_required()
                session = current_session(self)
                response_headers: dict[str, str] = {}
                manual_login_requested = self.headers.get("X-Local-Login-Mode", "").strip().lower() == "manual"
                if not session and LOCAL_AUTO_ADMIN and not setup and not manual_login_requested:
                    automatic = create_local_admin_session()
                    if automatic:
                        session, cookie_header = automatic
                        response_headers["Set-Cookie"] = cookie_header
                response_json(
                    self,
                    {
                        "version": APP_VERSION,
                        "author": APP_AUTHOR,
                        "ai_collaborator": APP_AI_COLLABORATOR,
                        "setup_required": setup,
                        "current_user": session[0] if session else None,
                        "local_auto_admin": LOCAL_AUTO_ADMIN,
                        "csrf_token": session[1] if session else "",
                        "fields": STANDARD_FIELDS,
                        "statuses": list(WORKFLOW_STATUSES),
                        "build": runtime_build_info(),
                        "deployment": {
                            "mode": DEPLOYMENT_MODE,
                            "database": DATABASE_BACKEND,
                            "listen_scope": "localhost",
                            "multi_user_api_reserved": True,
                        },
                    },
                    headers=response_headers,
                )
                return
            user = require_user(self)
            if parsed.path == "/api/auth/me":
                session = current_session(self)
                response_json(self, {"user": user, "csrf_token": session[1] if session else ""})
            elif parsed.path == "/api/package-types":
                response_json(self, {"items": get_package_types()})
            elif parsed.path == "/api/defect-themes":
                response_json(self, {"items": get_defect_themes()})
            elif parsed.path == "/api/defect-terms":
                response_json(self, {"items": get_defect_terms()})
            elif parsed.path == "/api/import-templates":
                require_user(self, ("admin", "engineer"))
                response_json(self, {"items": get_import_templates()})
            elif match := re.match(r"^/api/import-templates/(\d+)/download$", parsed.path):
                require_user(self, ("admin",))
                self.api_import_template_download(int(match.group(1)), user)
            elif parsed.path == "/api/admin/defect-themes":
                require_user(self, ("admin",))
                response_json(self, {"items": get_defect_themes(include_inactive=True), "rule_version": THEME_RULE_VERSION})
            elif parsed.path == "/api/admin/defect-terms":
                require_user(self, ("admin",))
                response_json(self, {"items": get_defect_terms(include_inactive=True)})
            elif parsed.path == "/api/admin/import-templates":
                require_user(self, ("admin",))
                response_json(self, {"items": get_import_templates(include_inactive=True)})
            elif parsed.path == "/api/users":
                self.api_users(public_only=True)
            elif parsed.path == "/api/admin/users":
                require_user(self, ("admin",))
                self.api_users()
            elif parsed.path == "/api/admin/local-ai":
                require_user(self, ("admin",))
                response_json(self, local_ai_public_config(get_local_ai_settings()))
            elif parsed.path == "/api/admin/authentication":
                require_user(self, ("admin",))
                response_json(self, AUTHENTICATION.enterprise_status())
            elif parsed.path == "/api/dictionaries":
                include_inactive = user["role"] == "admin" and query.get("include_inactive") == ["1"]
                response_json(self, {"categories": LOOKUP_CATEGORIES, "items": get_lookup_values(include_inactive)})
            elif parsed.path == "/api/quick-entry/preferences":
                response_json(self, get_user_preferences(user["id"]))
            elif parsed.path == "/api/defect-views":
                require_user(self, ("admin", "engineer"))
                response_json(self, {"items": get_saved_defect_views(user["id"])})
            elif parsed.path == "/api/efficiency-settings":
                require_user(self, ("admin", "engineer"))
                response_json(self, get_efficiency_settings())
            elif parsed.path == "/api/defects":
                self.api_defects(query, user)
            elif match := re.match(r"^/api/defects/(\d+)$", parsed.path):
                self.api_defect_detail(int(match.group(1)), user)
            elif parsed.path == "/api/reviews":
                require_user(self, ("admin", "engineer"))
                review_query = dict(query)
                review_query["status"] = ["待复查"]
                self.api_defects(review_query, user)
            elif parsed.path == "/api/reviews/evidence-candidates":
                require_user(self, ("admin", "engineer"))
                self.api_evidence_candidates(query, user)
            elif parsed.path == "/api/stats":
                self.api_stats(query, user)
            elif parsed.path == "/api/summary":
                self.api_summary(query, user)
            elif parsed.path == "/api/batches":
                require_user(self, ("admin", "engineer"))
                self.api_batches()
            elif parsed.path == "/api/imports/baselines":
                require_user(self, ("admin", "engineer"))
                self.api_import_baselines()
            elif match := re.match(r"^/api/imports/preview-images/([a-f0-9]{32})/(\d+)$", parsed.path):
                require_user(self, ("admin", "engineer"))
                self.api_import_preview_image(match.group(1), int(match.group(2)), user)
            elif match := re.match(r"^/api/imports/([a-f0-9]{32})/report$", parsed.path):
                require_user(self, ("admin", "engineer"))
                self.api_import_check_report(match.group(1), user)
            elif parsed.path == "/api/audit-logs":
                require_user(self, ("admin",))
                self.api_audit_logs(query)
            elif parsed.path == "/api/backups":
                require_user(self, ("admin",))
                self.api_backups()
            elif parsed.path == "/api/system-tools":
                # 工程师需要查看迁移前后的本机数据摘要；修改型维护操作仍在各自接口单独鉴权。
                require_user(self, ("admin", "engineer"))
                self.api_system_tools()
            elif parsed.path == "/api/system-tools/diagnostics-export":
                require_user(self, ("admin",))
                output = make_diagnostics_zip(f"127.0.0.1:{self.server.server_port}")
                with db() as conn:
                    audit(conn, user["id"], "export_diagnostics", "system_tool", output.name)
                response_file(self, output, "application/zip", output.name)
            elif parsed.path == "/api/system-tools/it-review":
                require_user(self, ("admin",))
                output = make_it_review_report(f"127.0.0.1:{self.server.server_port}")
                with db() as conn:
                    audit(conn, user["id"], "export_it_review", "system_tool", output.name)
                response_file(self, output, "text/plain; charset=utf-8", output.name)
            elif parsed.path == "/api/system-tools/maintenance-scan":
                require_user(self, ("admin",))
                response_json(self, scan_local_storage())
            elif match := re.match(r"^/api/backups/([^/]+)/download$", parsed.path):
                download_user = require_user(self, ("admin", "engineer"))
                backup_name = unquote(match.group(1))
                # 工程师只能下载迁移接口刚生成的接力包，不能借此读取普通备份或恢复前快照。
                if download_user["role"] != "admin" and not (
                    backup_name.startswith("migration-") and backup_name.endswith(".zip")
                ):
                    raise AppError("工程师只能下载迁移包。", HTTPStatus.FORBIDDEN)
                self.api_backup_download(backup_name)
            elif match := re.match(r"^/api/attachments/(\d+)/content$", parsed.path):
                self.api_attachment_content(int(match.group(1)), user)
            elif match := re.match(r"^/api/attachments/(\d+)/thumbnail$", parsed.path):
                self.api_attachment_thumbnail(int(match.group(1)), user)
            elif parsed.path == "/api/review-exchange/tasks":
                require_user(self, ("admin", "engineer"))
                response_json(self, {"items": list_tasks(REVIEW_TASK_DIR), "conclusions": list(REVIEW_CONCLUSIONS)})
            elif match := re.match(r"^/api/review-exchange/tasks/([a-f0-9]{32})/result$", parsed.path):
                require_user(self, ("admin", "engineer"))
                self.api_review_result_export(match.group(1), user)
            elif match := re.match(r"^/api/review-exchange/tasks/([a-f0-9]{32})/items/(\d+)$", parsed.path):
                require_user(self, ("admin", "engineer"))
                response_json(self, task_item(REVIEW_TASK_DIR, match.group(1), int(match.group(2))))
            elif match := re.match(r"^/api/review-exchange/tasks/([a-f0-9]{32})/attachments/(\d+)$", parsed.path):
                require_user(self, ("admin", "engineer"))
                path, name = task_attachment_path(REVIEW_TASK_DIR, match.group(1), int(match.group(2)))
                content_types = {
                    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                    ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
                }
                response_inline_file(self, path, content_types.get(path.suffix.lower(), "application/octet-stream"), name)
            elif match := re.match(r"^/api/review-exchange/tasks/([a-f0-9]{32})$", parsed.path):
                require_user(self, ("admin", "engineer"))
                response_json(self, task_detail(REVIEW_TASK_DIR, match.group(1)))
            elif match := re.match(r"^/api/review-exchange/packages/([^/]+)$", parsed.path):
                require_user(self, ("admin", "engineer"))
                name = safe_filename(unquote(match.group(1)))
                if not name.endswith(".zip") or not name.startswith(("审核任务包-", "审核结果包-")):
                    raise AppError("审核交换包名称无效。", HTTPStatus.BAD_REQUEST)
                path = (EXPORT_DIR / name).resolve()
                if EXPORT_DIR.resolve() not in path.parents or not path.is_file():
                    raise AppError("审核交换包不存在。", HTTPStatus.NOT_FOUND)
                response_file(self, path, "application/zip", name)
            elif parsed.path == "/api/exports/weekly-review-ppt":
                require_user(self, ("admin", "engineer"))
                filters = parse_filters(query)
                requested_scope = str(query.get("dashboard_scope", ["all"])[0] or "all").strip()
                filters, _scope_info = apply_dashboard_scope(filters, requested_scope)
                if user["role"] != "admin":
                    filters["record_state"] = "active"
                trend_window = str(query.get("trend_window", ["auto"])[0] or "auto").strip()
                trend_granularity = str(query.get("trend_granularity", ["auto"])[0] or "auto").strip()
                output = make_weekly_review_ppt(
                    filters, trend_window, scope_info=_scope_info, trend_granularity=trend_granularity
                )
                with db() as conn:
                    audit(conn, user["id"], "export_weekly_review_ppt", "export", output.name, detail=str(filters))
                response_file(self, output, "application/vnd.openxmlformats-officedocument.presentationml.presentation", output.name)
            elif parsed.path == "/api/exports/excel":
                require_user(self, ("admin", "engineer"))
                filters = parse_filters(query)
                # 工程师可导出日常台账，但不能借由查询参数读取作废或合并记录。
                if user["role"] != "admin":
                    filters["record_state"] = "active"
                output = make_export(filters, parse_summary_dimensions(query))
                with db() as conn:
                    audit(conn, user["id"], "export_excel", "export", output.name, detail=str(filters))
                response_file(self, output, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", output.name)
            elif parsed.path == "/api/exports/photos":
                require_user(self, ("admin", "engineer"))
                filters = parse_filters(query)
                if user["role"] != "admin":
                    filters["record_state"] = "active"
                output = make_photo_zip(filters)
                with db() as conn:
                    audit(conn, user["id"], "export_photos", "export", output.name, detail=str(filters))
                response_file(self, output, "application/zip", output.name)
            else:
                raise AppError("请求的资源不存在。", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            handle_exception(self, exc)

    def handle_api_post(self, parsed: Any) -> None:
        try:
            if parsed.path == "/api/setup":
                self.api_setup()
                return
            if parsed.path == "/api/auth/login":
                self.api_login()
                return
            if parsed.path == "/api/auth/register":
                self.api_register()
                return
            if parsed.path == "/api/auth/guest":
                self.api_guest_login()
                return
            if parsed.path == "/api/auth/change-password":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_change_password(user)
                return
            if parsed.path == "/api/auth/logout":
                user = require_user(self, csrf=True)
                token = cookie_token(self.headers)
                with db() as conn:
                    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))
                    conn.execute("DELETE FROM guest_sessions WHERE token_hash = ?", (token_hash(token),))
                    audit(conn, user["id"] or None, "logout", "session")
                response_json(self, {"ok": True}, headers={"Set-Cookie": clear_session_cookie_header()})
                return
            if parsed.path == "/api/imports/preview":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_import_preview(user)
            elif match := re.match(r"^/api/imports/([a-f0-9]{32})/save-template$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_save_import_template_from_preview(match.group(1), user)
            elif parsed.path == "/api/imports/commit":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                response_json(self, commit_import(load_json_body(self), user))
            elif parsed.path == "/api/reviews/evidence-candidates/submit":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_submit_evidence_candidates(user)
            elif parsed.path == "/api/review-exchange/export-task":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_review_task_export(user)
            elif parsed.path == "/api/review-exchange/import-task":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_review_task_import(user)
            elif parsed.path == "/api/review-exchange/result-preview":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_review_result_preview(user)
            elif parsed.path == "/api/review-exchange/result-commit":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                payload = load_json_body(self)
                response_json(self, commit_review_results(str(payload.get("preview_token") or ""), user))
            elif parsed.path == "/api/admin/import-templates":
                user = require_user(self, ("admin",), csrf=True)
                self.api_create_import_template(user)
            elif parsed.path == "/api/admin/defect-terms":
                user = require_user(self, ("admin",), csrf=True)
                self.api_create_defect_term(user)
            elif match := re.match(r"^/api/defects/(\d+)/term$", parsed.path):
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_confirm_defect_term(int(match.group(1)), user)
            elif parsed.path == "/api/package-types":
                user = require_user(self, ("admin",), csrf=True)
                self.api_create_package(user)
            elif parsed.path == "/api/defects":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_create_defect(user)
            elif parsed.path == "/api/quick-entry/duplicate-check":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_quick_duplicate_check(user)
            elif parsed.path == "/api/quick-entry":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_quick_entry(user)
            elif parsed.path == "/api/defects/bulk-preview":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_bulk_update_preview(user)
            elif parsed.path == "/api/defects/bulk-update":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_bulk_update_defects(user)
            elif parsed.path == "/api/defects/duplicate-check":
                user = require_user(self, ("admin",), csrf=True)
                self.api_duplicate_check(user)
            elif parsed.path == "/api/defects/bulk-void-preview":
                user = require_user(self, ("admin",), csrf=True)
                self.api_bulk_void_preview(user)
            elif parsed.path == "/api/defects/bulk-void":
                user = require_user(self, ("admin",), csrf=True)
                self.api_bulk_void_defects(user)
            elif parsed.path == "/api/defects/grid-update":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_grid_update_defects(user)
            elif match := re.match(r"^/api/defects/(\d+)/transitions$", parsed.path):
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_transition(int(match.group(1)), user)
            elif match := re.match(r"^/api/defects/(\d+)/disposition$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_defect_disposition(int(match.group(1)), user)
            elif match := re.match(r"^/api/defects/(\d+)/attachments$", parsed.path):
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_upload_attachment(int(match.group(1)), user)
            elif parsed.path == "/api/admin/users":
                user = require_user(self, ("admin",), csrf=True)
                self.api_create_user(user)
            elif parsed.path == "/api/admin/dictionaries":
                user = require_user(self, ("admin",), csrf=True)
                self.api_create_dictionary(user)
            elif parsed.path == "/api/admin/defect-themes":
                user = require_user(self, ("admin",), csrf=True)
                self.api_create_defect_theme(user)
            elif match := re.match(r"^/api/defects/(\d+)/theme$", parsed.path):
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_confirm_defect_theme(int(match.group(1)), user)
            elif parsed.path == "/api/admin/local-ai/test":
                user = require_user(self, ("admin",), csrf=True)
                self.api_local_ai_test(user)
            elif parsed.path == "/api/backups":
                user = require_user(self, ("admin",), csrf=True)
                self.api_create_backup(user)
            elif parsed.path == "/api/system-tools/open-data-dir":
                user = require_user(self, ("admin",), csrf=True)
                self.api_open_system_directory(DATA_DIR, "data", user)
            elif parsed.path == "/api/system-tools/open-backup-dir":
                user = require_user(self, ("admin",), csrf=True)
                self.api_open_system_directory(BACKUP_DIR, "backups", user)
            elif parsed.path == "/api/system-tools/migration-package":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_create_migration_package(user)
            elif parsed.path == "/api/system-tools/migration-preview":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_migration_preview(user)
            elif parsed.path == "/api/system-tools/migration-restore":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_migration_restore(user)
            elif parsed.path == "/api/system-tools/database-maintenance":
                user = require_user(self, ("admin",), csrf=True)
                self.api_database_maintenance(user)
            elif parsed.path == "/api/system-tools/repair-storage":
                user = require_user(self, ("admin",), csrf=True)
                self.api_repair_storage(user)
            elif match := re.match(r"^/api/backups/([^/]+)/restore$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_restore_backup(unquote(match.group(1)), user)
            else:
                raise AppError("请求的资源不存在。", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            handle_exception(self, exc)

    def handle_api_delete(self, parsed: Any) -> None:
        try:
            if match := re.match(r"^/api/package-types/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_delete_package(int(match.group(1)), user)
            elif match := re.match(r"^/api/admin/users/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_delete_user(int(match.group(1)), user)
            elif match := re.match(r"^/api/admin/dictionaries/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_delete_dictionary(int(match.group(1)), user)
            elif match := re.match(r"^/api/admin/defect-themes/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_delete_defect_theme(int(match.group(1)), user)
            elif match := re.match(r"^/api/admin/defect-terms/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_delete_defect_term(int(match.group(1)), user)
            elif match := re.match(r"^/api/attachments/(\d+)$", parsed.path):
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_delete_attachment(int(match.group(1)), user)
            else:
                raise AppError("请求的资源不存在。", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            handle_exception(self, exc)

    def handle_api_put(self, parsed: Any) -> None:
        try:
            if match := re.match(r"^/api/package-types/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_update_package(int(match.group(1)), user)
            elif match := re.match(r"^/api/defects/(\d+)$", parsed.path):
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_update_defect(int(match.group(1)), user)
            elif match := re.match(r"^/api/admin/users/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_update_user(int(match.group(1)), user)
            elif match := re.match(r"^/api/admin/dictionaries/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_update_dictionary(int(match.group(1)), user)
            elif match := re.match(r"^/api/admin/defect-themes/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_update_defect_theme(int(match.group(1)), user)
            elif match := re.match(r"^/api/admin/defect-terms/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_update_defect_term(int(match.group(1)), user)
            elif match := re.match(r"^/api/admin/import-templates/(\d+)$", parsed.path):
                user = require_user(self, ("admin",), csrf=True)
                self.api_update_import_template(int(match.group(1)), user)
            elif match := re.match(r"^/api/imports/([a-f0-9]{32})/corrections$", parsed.path):
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_import_corrections(match.group(1), user)
            elif parsed.path == "/api/quick-entry/preferences":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_quick_preferences(user)
            elif parsed.path == "/api/defect-views":
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_defect_views(user)
            elif parsed.path == "/api/efficiency-settings":
                user = require_user(self, ("admin",), csrf=True)
                self.api_efficiency_settings(user)
            elif parsed.path == "/api/admin/local-ai":
                user = require_user(self, ("admin",), csrf=True)
                self.api_local_ai_settings(user)
            elif match := re.match(r"^/api/review-exchange/tasks/([a-f0-9]{32})/items/(\d+)$", parsed.path):
                user = require_user(self, ("admin", "engineer"), csrf=True)
                self.api_review_feedback(match.group(1), int(match.group(2)), user)
            else:
                raise AppError("请求的资源不存在。", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            handle_exception(self, exc)

    def _receive_review_package(self, prefix: str) -> tuple[Path, str]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_REVIEW_PACKAGE_BYTES + 1024 * 1024:
            raise AppError("审核交换包为空或超过 1 GB 限制。", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            raise ValueError("请使用 multipart/form-data 上传审核交换包。")
        form = cgi.FieldStorage(
            fp=self.rfile,
            headers=self.headers,
            environ={"REQUEST_METHOD": "POST", "CONTENT_TYPE": content_type},
        )
        file_item = form["file"] if "file" in form else None
        if file_item is None or not getattr(file_item, "filename", ""):
            raise ValueError("请选择审核交换包。")
        original_name = safe_filename(Path(file_item.filename).name)
        if Path(original_name).suffix.lower() != ".zip":
            raise ValueError("审核交换包必须是 ZIP 文件。")
        path = STAGING_DIR / f"{prefix}-{uuid.uuid4().hex}.zip"
        with path.open("wb") as output:
            shutil.copyfileobj(file_item.file, output)
        if path.stat().st_size <= 0 or path.stat().st_size > MAX_REVIEW_PACKAGE_BYTES:
            path.unlink(missing_ok=True)
            raise AppError("审核交换包为空或超过 1 GB 限制。", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        return path, original_name

    def api_review_task_export(self, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        ids = payload.get("ids")
        if not isinstance(ids, list) or not ids:
            raise ValueError("请先选择需要审核的缺失记录。")
        clean_ids = [int(item) for item in ids if str(item).isdigit()]
        with db() as conn:
            source_ledger_id = ledger_instance_id(conn)
        output = create_task_package(
            DB_PATH, ATTACHMENT_DIR, EXPORT_DIR, clean_ids,
            source_ledger_id=source_ledger_id,
            created_by=user["display_name"],
            app_version=APP_VERSION,
        )
        with db() as conn:
            audit(conn, user["id"], "export_review_task", "review_task", output.name, detail=f"{len(clean_ids)} 条")
        response_json(self, {"name": output.name, "download_url": f"/api/review-exchange/packages/{quote(output.name)}"})

    def api_review_task_import(self, user: dict[str, Any]) -> None:
        path, original_name = self._receive_review_package("review-task")
        try:
            result = install_task_package(path, REVIEW_TASK_DIR)
            with db() as conn:
                audit(conn, user["id"], "import_review_task", "review_task", result["task_id"], detail=original_name)
            response_json(self, result, HTTPStatus.CREATED if not result["already_exists"] else HTTPStatus.OK)
        finally:
            path.unlink(missing_ok=True)

    def api_review_result_preview(self, user: dict[str, Any]) -> None:
        path, original_name = self._receive_review_package("review-result")
        try:
            response_json(self, preview_review_results(path, original_name, user))
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def api_review_result_export(self, task_id: str, user: dict[str, Any]) -> None:
        output = create_result_package(REVIEW_TASK_DIR, task_id, EXPORT_DIR)
        with db() as conn:
            audit(conn, user["id"], "export_review_result", "review_task", task_id, detail=output.name)
        response_file(self, output, "application/zip", output.name)

    def api_review_feedback(self, task_id: str, defect_id: int, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        result = save_task_feedback(
            REVIEW_TASK_DIR,
            task_id,
            defect_id,
            conclusion=str(payload.get("conclusion") or ""),
            comment=str(payload.get("comment") or ""),
            reviewer_name=user["display_name"],
            reviewed_at=str(payload.get("reviewed_at") or date.today().isoformat()),
        )
        with db() as conn:
            audit(
                conn, user["id"], "save_review_task_feedback", "review_task_item",
                f"{task_id}:{defect_id}", after=result,
            )
        response_json(self, {"item": result})

    def api_setup(self) -> None:
        if not setup_required():
            raise AppError("系统已经完成初始化。", HTTPStatus.CONFLICT)
        payload = load_json_body(self)
        username = str(payload.get("username") or "").strip()
        display_name = str(payload.get("display_name") or username).strip()
        password = str(payload.get("password") or "")
        if not re.fullmatch(r"[\w.-]{2,40}", username, flags=re.UNICODE):
            raise ValueError("用户名需为 2-40 位字母、数字、中文、点、横线或下划线。")
        validate_password(password)
        if not display_name or len(display_name) > 100:
            raise ValueError("显示名称不能为空且不能超过 100 个字符。")
        password_hash = hash_password(password)
        now = now_iso()
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None:
                raise AppError("系统已经完成初始化。", HTTPStatus.CONFLICT)
            cursor = conn.execute(
                "INSERT INTO users(username, display_name, password_hash, role, active, created_at, updated_at) VALUES (?, ?, ?, 'admin', 1, ?, ?)",
                (username, display_name, password_hash, now, now),
            )
            user_id = int(cursor.lastrowid)
            audit(conn, user_id, "setup", "user", user_id, after={"username": username, "role": "admin"})
        response_json(self, {"ok": True}, HTTPStatus.CREATED)

    def api_register(self) -> None:
        """创建待管理员启用的工程师账号，禁止未登录用户自行取得业务权限。"""
        if setup_required():
            raise AppError("请先完成管理员初始化。", HTTPStatus.CONFLICT)
        payload = load_json_body(self)
        username = str(payload.get("username") or "").strip()
        display_name = str(payload.get("display_name") or "").strip()
        password = str(payload.get("password") or "")
        key = self.client_address[0]
        now_mono = time.monotonic()
        attempts = [stamp for stamp in REGISTRATION_ATTEMPTS.get(key, []) if now_mono - stamp < 3600]
        REGISTRATION_ATTEMPTS[key] = attempts
        if len(attempts) >= 5:
            raise AppError("注册申请次数过多，请1小时后再试。", HTTPStatus.TOO_MANY_REQUESTS)
        attempts.append(now_mono)
        if not re.fullmatch(r"[\w.-]{2,40}", username, flags=re.UNICODE):
            raise ValueError("用户名需为2—40位字母、数字、中文、点、横线或下划线。")
        if not display_name or len(display_name) > 100:
            raise ValueError("姓名不能为空且不能超过100个字符。")
        if len(password) > 256:
            raise ValueError("密码不能超过256个字符。")
        validate_password(password)
        now = now_iso()
        with db() as conn:
            try:
                cursor = conn.execute(
                    """
                    INSERT INTO users(
                        username, display_name, password_hash, role, active,
                        registration_requested_at, created_at, updated_at
                    ) VALUES (?, ?, ?, 'engineer', 0, ?, ?, ?)
                    """,
                    (username, display_name, hash_password(password), now, now, now),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("用户名已经存在或已提交申请。") from exc
            user_id = int(cursor.lastrowid)
            audit(
                conn, None, "registration_request", "user", user_id,
                after={"username": username, "display_name": display_name, "role": "engineer", "active": False},
                detail="登录页提交注册申请，等待管理员启用",
            )
        response_json(self, {"ok": True, "status": "pending"}, HTTPStatus.CREATED)

    def api_login(self) -> None:
        payload = load_json_body(self)
        username = str(payload.get("username") or "").strip()
        password = str(payload.get("password") or "")
        login_mode = str(payload.get("login_mode") or "account").strip().lower()
        if len(username) > 40 or len(password) > 256:
            raise AppError("用户名或密码错误。", HTTPStatus.UNAUTHORIZED)
        if login_mode not in {"account", "guest"}:
            raise ValueError("登录方式无效。")
        key = self.client_address[0]
        now_mono = time.monotonic()
        attempts = [stamp for stamp in LOGIN_ATTEMPTS.get(key, []) if now_mono - stamp < 300]
        LOGIN_ATTEMPTS[key] = attempts
        if len(attempts) >= 5:
            raise AppError("登录失败次数过多，请 5 分钟后再试。", HTTPStatus.TOO_MANY_REQUESTS)
        with db() as conn:
            row = AUTHENTICATION.local.authenticate_account(
                username,
                password,
                lambda account: conn.execute(
                    "SELECT * FROM users WHERE username = ? COLLATE NOCASE AND active = 1",
                    (account,),
                ).fetchone(),
                verify_password,
            )
            if not row:
                attempts.append(now_mono)
                raise AppError("用户名或密码错误。", HTTPStatus.UNAUTHORIZED)
            role_is_guest = row["role"] == "guest"
            if (login_mode == "guest") != role_is_guest:
                attempts.append(now_mono)
                raise AppError("登录入口与账号身份不匹配。", HTTPStatus.FORBIDDEN)
            LOGIN_ATTEMPTS.pop(key, None)
            if password_needs_rehash(row["password_hash"]):
                conn.execute("UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?", (hash_password(password), now_iso(), row["id"]))
            token = random_token()
            csrf_token = random_token()
            conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now_iso(),))
            conn.execute(
                "INSERT INTO sessions(token_hash, csrf_token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
                (token_hash(token), csrf_token, row["id"], now_iso(), expires_iso()),
            )
            conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_iso(), row["id"]))
            audit(conn, row["id"], "login", "session", detail=f"登录方式：{login_mode}")
            user = public_user(row)
        response_json(
            self,
            {"user": user, "csrf_token": csrf_token},
            headers={"Set-Cookie": session_cookie_header(token)},
        )

    def api_guest_login(self) -> None:
        """创建不关联正式账号的只读游客会话。"""
        if setup_required():
            raise AppError("请先完成管理员初始化。", HTTPStatus.CONFLICT)
        token = random_token()
        csrf_token = random_token()
        with db() as conn:
            conn.execute("DELETE FROM guest_sessions WHERE expires_at <= ?", (now_iso(),))
            conn.execute(
                "INSERT INTO guest_sessions(token_hash, csrf_token, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token_hash(token), csrf_token, now_iso(), expires_iso()),
            )
            audit(conn, None, "guest_login", "session", detail="匿名游客快速进入")
        user = {
            "id": 0,
            "username": "",
            "display_name": "游客",
            "role": "guest",
            "active": True,
            "anonymous": True,
        }
        response_json(
            self,
            {"user": user, "csrf_token": csrf_token},
            headers={"Set-Cookie": session_cookie_header(token)},
        )

    def api_change_password(self, user: dict[str, Any]) -> None:
        """修改当前本地账号密码，并使该账号的其他会话失效。"""
        payload = load_json_body(self)
        current_password = str(payload.get("current_password") or "")
        new_password = str(payload.get("new_password") or "")
        if len(current_password) > 256 or len(new_password) > 256:
            raise ValueError("密码不能超过 256 个字符。")

        now_mono = time.monotonic()
        attempts = [stamp for stamp in PASSWORD_CHANGE_ATTEMPTS.get(user["id"], []) if now_mono - stamp < 300]
        PASSWORD_CHANGE_ATTEMPTS[user["id"]] = attempts
        if len(attempts) >= 5:
            raise AppError("当前密码验证失败次数过多，请 5 分钟后再试。", HTTPStatus.TOO_MANY_REQUESTS)

        current_token_hash = token_hash(cookie_token(self.headers))
        with db() as conn:
            row = conn.execute("SELECT password_hash FROM users WHERE id = ? AND active = 1", (user["id"],)).fetchone()
            if not row or not verify_password(row["password_hash"], current_password):
                attempts.append(now_mono)
                raise AppError("当前密码不正确。", HTTPStatus.BAD_REQUEST)
            if current_password == new_password:
                raise ValueError("新密码不能与当前密码相同。")
            validate_password(new_password)
            PASSWORD_CHANGE_ATTEMPTS.pop(user["id"], None)
            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                (hash_password(new_password), now_iso(), user["id"]),
            )
            cursor = conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?",
                (user["id"], current_token_hash),
            )
            audit(
                conn,
                user["id"],
                "change_password",
                "user",
                user["id"],
                detail=f"修改本人密码；注销其他会话 {cursor.rowcount} 个",
            )
        response_json(self, {"ok": True, "revoked_sessions": cursor.rowcount})

    def api_users(self, *, public_only: bool = False) -> None:
        """普通用户仅获取责任分派所需的最小在职人员信息。"""
        with db() as conn:
            if public_only:
                rows = conn.execute(
                    "SELECT id, display_name, role, active FROM users WHERE active = 1 AND role IN ('admin', 'engineer') ORDER BY display_name, id"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, username, display_name, role, active, registration_requested_at, created_at, last_login_at FROM users ORDER BY active DESC, id"
                ).fetchall()
        payload: dict[str, Any] = {"items": [row_to_dict(row) for row in rows]}
        if not public_only:
            payload["roles"] = list(ROLES)
        response_json(self, payload)

    def api_create_user(self, actor: dict[str, Any]) -> None:
        payload = load_json_body(self)
        username = str(payload.get("username") or "").strip()
        display_name = str(payload.get("display_name") or username).strip()
        password = str(payload.get("password") or "")
        role = str(payload.get("role") or "guest")
        if role not in ROLES:
            raise ValueError("无效角色。")
        if not re.fullmatch(r"[\w.-]{2,40}", username, flags=re.UNICODE):
            raise ValueError("用户名格式无效。")
        if not display_name or len(display_name) > 100:
            raise ValueError("显示名称不能为空且不能超过 100 个字符。")
        validate_password(password)
        now = now_iso()
        with db() as conn:
            try:
                cursor = conn.execute(
                    "INSERT INTO users(username, display_name, password_hash, role, active, created_at, updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
                    (username, display_name, hash_password(password), role, now, now),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("用户名已经存在。") from exc
            user_id = int(cursor.lastrowid)
            audit(conn, actor["id"], "create", "user", user_id, after={"username": username, "role": role})
            row = conn.execute("SELECT id, username, display_name, role, active FROM users WHERE id = ?", (user_id,)).fetchone()
        response_json(self, {"item": row_to_dict(row)}, HTTPStatus.CREATED)

    def api_update_user(self, user_id: int, actor: dict[str, Any]) -> None:
        payload = load_json_body(self)
        with db() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                raise AppError("用户不存在。", HTTPStatus.NOT_FOUND)
            before = public_user(row)
            display_name = str(payload.get("display_name", row["display_name"])).strip()
            if not display_name or len(display_name) > 100:
                raise ValueError("显示名称不能为空且不能超过 100 个字符。")
            role = str(payload.get("role", row["role"]))
            active = 1 if bool(payload.get("active", row["active"])) else 0
            if role not in ROLES:
                raise ValueError("无效角色。")
            if user_id == actor["id"] and (not active or role != "admin"):
                raise ValueError("不能停用当前管理员或移除自己的管理员角色。")
            password_hash = row["password_hash"]
            if payload.get("password"):
                validate_password(str(payload["password"]))
                password_hash = hash_password(str(payload["password"]))
            registration_requested_at = None if active else row["registration_requested_at"]
            conn.execute(
                """
                UPDATE users
                SET display_name = ?, role = ?, active = ?, password_hash = ?,
                    registration_requested_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (display_name, role, active, password_hash, registration_requested_at, now_iso(), user_id),
            )
            after_row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            audit(conn, actor["id"], "update", "user", user_id, before=before, after=public_user(after_row))
        response_json(self, {"item": public_user(after_row)})

    def _user_business_reference_count(self, conn: sqlite3.Connection, user_id: int) -> int:
        """统计用户是否已参与业务数据，决定能否物理删除。"""
        checks = [
            ("import_batches", "imported_by_user_id"),
            ("defects", "responsible_user_id"),
            ("defects", "submitted_by_user_id"),
            ("defects", "reviewer_user_id"),
            ("attachments", "uploaded_by_user_id"),
            ("defect_events", "user_id"),
            ("audit_logs", "user_id"),
        ]
        total = 0
        for table, column in checks:
            total += int(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} = ?", (user_id,)).fetchone()[0])
        return total

    def api_delete_user(self, user_id: int, actor: dict[str, Any]) -> None:
        if user_id == actor["id"]:
            raise ValueError("不能删除或停用当前登录管理员。")
        with db() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                raise AppError("用户不存在。", HTTPStatus.NOT_FOUND)
            before = public_user(row)
            references = self._user_business_reference_count(conn, user_id)
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            if references:
                conn.execute("UPDATE users SET active = 0, updated_at = ? WHERE id = ?", (now_iso(), user_id))
                after_row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                audit(conn, actor["id"], "deactivate", "user", user_id, before=before, after=public_user(after_row), detail=f"已有 {references} 条业务引用，执行停用")
                response_json(self, {"mode": "deactivated", "item": public_user(after_row), "references": references})
                return
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            audit(conn, actor["id"], "delete", "user", user_id, before=before, detail="无业务引用，已删除")
        response_json(self, {"mode": "deleted", "id": user_id})

    def api_quick_preferences(self, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        with db() as conn:
            if "draft" in payload:
                set_user_preference(conn, user["id"], "quick_draft", payload["draft"])
            if "recent" in payload:
                set_user_preference(conn, user["id"], "quick_recent", payload["recent"])
        response_json(self, get_user_preferences(user["id"]))

    def api_defect_views(self, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        before = get_saved_defect_views(user["id"])
        with db() as conn:
            items = save_saved_defect_views(conn, user["id"], payload.get("items"))
            audit(conn, user["id"], "save_defect_views", "user_preference", user["id"], before=before, after=items)
        response_json(self, {"items": items})

    def api_efficiency_settings(self, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        before = get_efficiency_settings()
        with db() as conn:
            settings = save_efficiency_settings(conn, payload)
            audit(conn, user["id"], "update_efficiency_settings", "app_setting", EFFICIENCY_SETTINGS_KEY, before=before, after=settings)
        response_json(self, settings)
    def api_local_ai_settings(self, user: dict[str, Any]) -> None:
        before = get_local_ai_settings()
        with db() as conn:
            settings = save_local_ai_settings(conn, load_json_body(self))
            audit(
                conn, user["id"], "update_local_ai_settings", "app_setting", LOCAL_AI_SETTINGS_KEY,
                before=before, after=settings,
                detail=f"接入类型：{settings['adapter']}；启用：{settings['enabled']}",
            )
        response_json(self, local_ai_public_config(settings))

    def api_local_ai_test(self, user: dict[str, Any]) -> None:
        result = test_local_ai_connection(get_local_ai_settings(), app_version=APP_VERSION)
        with db() as conn:
            audit(
                conn, user["id"], "test_local_ai_connection", "app_setting", LOCAL_AI_SETTINGS_KEY,
                after={key: result[key] for key in ("ok", "adapter", "status", "latency_ms")},
                detail="仅发送固定连接测试内容，未发送业务数据",
            )
        response_json(self, result)

    def _clean_dictionary_payload(self, payload: dict[str, Any]) -> tuple[str, str, int, int]:
        category = str(payload.get("category") or "").strip()
        value = str(payload.get("value") or "").strip()
        if category not in LOOKUP_CATEGORIES:
            raise ValueError("字典类别无效。")
        if not value or len(value) > 200:
            raise ValueError("字典内容不能为空且不能超过 200 字。")
        active = 1 if bool(payload.get("active", True)) else 0
        try:
            sort_order = max(-9999, min(9999, int(payload.get("sort_order", 0))))
        except (TypeError, ValueError) as exc:
            raise ValueError("排序值必须是整数。") from exc
        return category, value, active, sort_order

    def api_create_dictionary(self, user: dict[str, Any]) -> None:
        category, value, active, sort_order = self._clean_dictionary_payload(load_json_body(self))
        with db() as conn:
            try:
                cursor = conn.execute(
                    "INSERT INTO lookup_values(category, value, active, sort_order, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (category, value, active, sort_order, now_iso(), now_iso()),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("该类别中已存在相同内容。") from exc
            item_id = int(cursor.lastrowid)
            row = conn.execute("SELECT * FROM lookup_values WHERE id = ?", (item_id,)).fetchone()
            audit(conn, user["id"], "create", "dictionary", item_id, after=row_to_dict(row))
        response_json(self, {"item": row_to_dict(row)}, HTTPStatus.CREATED)

    def api_update_dictionary(self, item_id: int, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        with db() as conn:
            row = conn.execute("SELECT * FROM lookup_values WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise AppError("字典项不存在。", HTTPStatus.NOT_FOUND)
            merged = {
                "category": payload.get("category", row["category"]),
                "value": payload.get("value", row["value"]),
                "active": payload.get("active", bool(row["active"])),
                "sort_order": payload.get("sort_order", row["sort_order"]),
            }
            category, value, active, sort_order = self._clean_dictionary_payload(merged)
            before = row_to_dict(row)
            try:
                conn.execute(
                    "UPDATE lookup_values SET category = ?, value = ?, active = ?, sort_order = ?, updated_at = ? WHERE id = ?",
                    (category, value, active, sort_order, now_iso(), item_id),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("该类别中已存在相同内容。") from exc
            after = conn.execute("SELECT * FROM lookup_values WHERE id = ?", (item_id,)).fetchone()
            audit(conn, user["id"], "update", "dictionary", item_id, before=before, after=row_to_dict(after))
        response_json(self, {"item": row_to_dict(after)})

    def api_delete_dictionary(self, item_id: int, user: dict[str, Any]) -> None:
        with db() as conn:
            row = conn.execute("SELECT * FROM lookup_values WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise AppError("字典项不存在。", HTTPStatus.NOT_FOUND)
            before = row_to_dict(row)
            conn.execute("DELETE FROM lookup_values WHERE id = ?", (item_id,))
            audit(conn, user["id"], "delete", "dictionary", item_id, before=before)
        response_json(self, {"id": item_id, "mode": "deleted"})

    def api_create_package(self, user: dict[str, Any]) -> None:
        name = str(load_json_body(self).get("name") or "").strip()
        if not name:
            raise ValueError("包案类型名称不能为空。")
        with db() as conn:
            conn.execute("INSERT OR IGNORE INTO package_types(name, active) VALUES (?, 1)", (name,))
            conn.execute("UPDATE package_types SET active = 1 WHERE name = ?", (name,))
            row = conn.execute("SELECT id, name, active FROM package_types WHERE name = ?", (name,)).fetchone()
            audit(conn, user["id"], "create", "package_type", row["id"], after={"name": name})
        response_json(self, {"item": row_to_dict(row)}, HTTPStatus.CREATED)

    def api_update_package(self, package_id: int, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("包案类型名称不能为空。")
        with db() as conn:
            before = conn.execute("SELECT id, name, active FROM package_types WHERE id = ?", (package_id,)).fetchone()
            if not before:
                raise AppError("包案类型不存在。", HTTPStatus.NOT_FOUND)
            active = before["active"]
            if "active" in payload:
                active = 1 if bool(payload.get("active")) else 0
            try:
                conn.execute("UPDATE package_types SET name = ?, active = ? WHERE id = ?", (name, active, package_id))
            except sqlite3.IntegrityError as exc:
                raise ValueError("包案类型名称已存在。") from exc
            row = conn.execute("SELECT id, name, active FROM package_types WHERE id = ?", (package_id,)).fetchone()
            audit(conn, user["id"], "update", "package_type", package_id, before=row_to_dict(before), after=row_to_dict(row))
        response_json(self, {"item": row_to_dict(row)})

    def api_delete_package(self, package_id: int, user: dict[str, Any]) -> None:
        with db() as conn:
            before = conn.execute("SELECT id, name, active FROM package_types WHERE id = ?", (package_id,)).fetchone()
            if not before:
                raise AppError("包案类型不存在。", HTTPStatus.NOT_FOUND)
            defect_refs = int(conn.execute("SELECT COUNT(*) FROM defects WHERE package_type_id = ?", (package_id,)).fetchone()[0])
            batch_refs = int(conn.execute("SELECT COUNT(*) FROM import_batches WHERE package_type_id = ?", (package_id,)).fetchone()[0])
            references = defect_refs + batch_refs
            if references:
                conn.execute("UPDATE package_types SET active = 0 WHERE id = ?", (package_id,))
                after = conn.execute("SELECT id, name, active FROM package_types WHERE id = ?", (package_id,)).fetchone()
                audit(conn, user["id"], "deactivate", "package_type", package_id, before=row_to_dict(before), after=row_to_dict(after), detail=f"已有 {references} 条业务引用，执行停用")
                response_json(self, {"mode": "deactivated", "item": row_to_dict(after), "references": references})
                return
            conn.execute("DELETE FROM package_types WHERE id = ?", (package_id,))
            audit(conn, user["id"], "delete", "package_type", package_id, before=row_to_dict(before), detail="无业务引用，已删除")
        response_json(self, {"mode": "deleted", "id": package_id})

    def api_import_check_report(self, token: str, user: dict[str, Any]) -> None:
        staged = read_staged(token)
        if staged.get("previewed_by_user_id") not in {None, user["id"]}:
            raise PermissionError("该导入预览不属于当前用户。")
        output = make_import_check_report(staged)
        with db() as conn:
            audit(conn, user["id"], "export_import_report", "import_preview", token, detail=staged.get("file_name") or "")
        response_file(self, output, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", output.name)

    def api_import_preview_image(self, token: str, image_id: int, user: dict[str, Any]) -> None:
        """返回当前用户导入预览中的暂存缩略图，不公开实际文件路径。"""
        staged = read_staged(token)
        if staged.get("previewed_by_user_id") not in {None, user["id"]}:
            raise PermissionError("该导入预览不属于当前用户。")
        entry = next((item for item in staged.get("preview_images", []) if int(item.get("id", 0)) == image_id), None)
        if not entry or not entry.get("valid") or not entry.get("preview_path"):
            raise AppError("预览图片不存在或无法读取。", HTTPStatus.NOT_FOUND)
        output = Path(str(entry["preview_path"])).resolve()
        staging_root = STAGING_DIR.resolve()
        if staging_root not in output.parents or not output.is_file():
            raise AppError("预览图片路径无效。", HTTPStatus.NOT_FOUND)
        data = output.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, no-store")
        self.end_headers()
        self.wfile.write(data)

    def api_import_corrections(self, token: str, user: dict[str, Any]) -> None:
        """保存预览期逐条修正；修正只写入当前预览令牌，确认入库前不修改台账。"""
        staged = read_staged(token)
        if staged.get("previewed_by_user_id") not in {None, user["id"]}:
            raise PermissionError("该导入预览不属于当前用户。")
        payload = load_json_body(self)
        revision = int(payload.get("preview_revision") or 0)
        if revision != int(staged.get("preview_revision") or 1):
            raise AppError("导入预览已更新，请刷新后重新处理。", HTTPStatus.CONFLICT)
        invalid_records = staged.get("invalid_records") or []
        preview_records = staged.get("preview_records") or []
        requested_sheets = payload.get("included_sheets")
        included_sheets = {str(item) for item in requested_sheets} if isinstance(requested_sheets, list) else set(staged.get("correction_included_sheets") or [])
        invalid_keys = {str(item.get("record_key") or "") for item in invalid_records}
        record_by_key = {
            str(item.get("record_key") or ""): item
            for item in [*preview_records, *invalid_records]
            if str(item.get("record_key") or "")
        }
        valid_keys = set(record_by_key)
        decisions = payload.get("decisions") if isinstance(payload.get("decisions"), dict) else {}
        corrections = payload.get("corrections") if isinstance(payload.get("corrections"), dict) else {}
        save_ppt_layout_profile = bool(payload.get("save_ppt_layout_profile"))
        clean_decisions: dict[str, str] = {}
        clean_corrections: dict[str, dict[str, str]] = {}
        allowed_fields = set(TEXT_FIELD_KEYS)
        long_fields = {"description", "position", "measure", "suggestion"}
        for key, decision in decisions.items():
            key = str(key)
            if key in invalid_keys and decision in {"include", "ignore"}:
                clean_decisions[key] = str(decision)
        for key, values in corrections.items():
            key = str(key)
            if key not in valid_keys or not isinstance(values, dict):
                continue
            clean_values: dict[str, str] = {}
            for field, value in values.items():
                if field not in allowed_fields:
                    continue
                text = str(value or "").strip()
                limit = 4000 if field in long_fields else 500
                if len(text) > limit:
                    raise ValueError(f"{FIELD_BY_KEY[field]['label']}超过{limit}字限制。")
                clean_values[field] = text
            clean_corrections[key] = clean_values
        preview_image_by_id = {str(item.get("id")): item for item in staged.get("preview_images", [])}
        photo_assignments = payload.get("photo_assignments") if isinstance(payload.get("photo_assignments"), dict) else {}
        clean_photo_assignments: dict[str, str] = {}
        for image_id, photo_type in photo_assignments.items():
            image_id = str(image_id)
            if image_id in preview_image_by_id and photo_type in {"缺失照片", "整改照片"}:
                clean_photo_assignments[image_id] = str(photo_type)
        unresolved = 0
        correction_log: list[dict[str, Any]] = []
        invalid_rows: list[dict[str, Any]] = []
        for key, changed_values in clean_corrections.items():
            source = record_by_key[key]
            for field, current in changed_values.items():
                original = str((source.get("values") or {}).get(field) or "")
                if original != current:
                    correction_log.append({"record_key": key, "sheet": source.get("sheet"), "row": source.get("row"), "field": field, "original": original, "current": current, "decision": clean_decisions.get(key, "edit")})
        for record in invalid_records:
            key = str(record.get("record_key") or "")
            decision = clean_decisions.get(key, "")
            merged_values = dict(record.get("values") or {})
            merged_values.update(clean_corrections.get(key, {}))
            if record.get("sheet") in included_sheets and (not decision or (decision == "include" and not str(merged_values.get("description") or "").strip())):
                unresolved += 1
            invalid_rows.append({"record_key": key, "sheet": record.get("sheet"), "row": record.get("row"), "values": merged_values, "decision": decision})
        for image_id in staged.get("ambiguous_image_ids") or []:
            entry = preview_image_by_id.get(str(image_id))
            if entry and entry.get("sheet") in included_sheets and str(image_id) not in clean_photo_assignments:
                unresolved += 1
        corrected_rows: list[dict[str, Any]] = []
        for record in preview_records:
            key = str(record.get("record_key") or "")
            if key not in clean_corrections:
                continue
            merged_values = dict(record.get("values") or {})
            merged_values.update(clean_corrections[key])
            corrected_rows.append({
                "record_key": key,
                "values": merged_values,
                "normalized_status": normalize_status(merged_values.get("raw_status")),
            })
        if staged.get("import_mode") == "return":
            # 人工确认图片归属或文字后立即重算回传完整性，避免页面仍显示旧判断。
            assignment_by_id = {str(key): value for key, value in clean_photo_assignments.items()}
            updated_roundtrip_rows = []
            for item in staged.get("roundtrip_rows") or []:
                images = []
                for image in item.get("images") or []:
                    current = dict(image)
                    assigned = assignment_by_id.get(str(current.get("id")))
                    if assigned:
                        current["photo_type"] = assigned
                        current["ambiguous"] = False
                    images.append(current)
                item = dict(item)
                values = dict(item.get("values") or {})
                values.update(clean_corrections.get(str(item.get("record_key") or ""), {}))
                item["values"] = values
                item["images"] = images
                item["completeness"] = rectification_completeness(
                    values,
                    sum(1 for image in images if image.get("valid") and image.get("photo_type") == "整改照片"),
                )
                updated_roundtrip_rows.append(item)
            staged["roundtrip_rows"] = updated_roundtrip_rows
        staged["correction_included_sheets"] = sorted(included_sheets)
        staged["invalid_decisions"] = clean_decisions
        staged["corrections"] = clean_corrections
        staged["photo_assignments"] = clean_photo_assignments
        saved_ppt_layout_profiles = 0
        if save_ppt_layout_profile and str(staged.get("path") or "").lower().endswith(".pptx"):
            profiles = staged.get("ppt_layout_profiles") if isinstance(staged.get("ppt_layout_profiles"), list) else []
            with db() as conn:
                saved_ppt_layout_profiles = save_ppt_layout_profiles(conn, int(user["id"]), profiles)
                if saved_ppt_layout_profiles:
                    audit(conn, int(user["id"]), "confirm_ppt_layout_profile", "import_preview", token, after={"count": saved_ppt_layout_profiles})
        staged["preview_revision"] = revision + 1
        report = staged.get("report_payload") or {}
        report["corrections"] = correction_log
        staged["report_payload"] = report
        write_staged(token, staged)
        response_json(self, {
            "preview_revision": staged["preview_revision"],
            "unresolved_count": unresolved,
            "invalid_rows": invalid_rows,
            "corrected_rows": corrected_rows,
            "confirmed_photo_count": len(clean_photo_assignments),
            "saved_ppt_layout_profiles": saved_ppt_layout_profiles,
            "roundtrip_rows": staged.get("roundtrip_rows") or [],
        })

    def api_import_preview(self, user: dict[str, Any]) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_IMPORT_BYTES + 1024 * 1024:
            raise AppError("导入请求为空或超过 51 MB 限制。", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            raise ValueError("请使用 multipart/form-data 上传文件。")
        form = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ={"REQUEST_METHOD": "POST", "CONTENT_TYPE": content_type})
        file_item = form["file"] if "file" in form else None
        if file_item is None or not getattr(file_item, "filename", ""):
            raise ValueError("缺少上传文件。")
        file_name = safe_filename(Path(file_item.filename).name)
        suffix = Path(file_name).suffix.lower()
        if suffix not in {".xlsx", ".xlsm", ".csv", ".pptx"}:
            raise ValueError("仅支持 .xlsx、.xlsm、.csv、.pptx 文件。")
        mapping_override = None
        raw_template_id = str(form.getvalue("template_id") or "").strip()
        template_id = int(raw_template_id) if raw_template_id.isdigit() else None
        if raw_template_id and template_id is None:
            raise ValueError("导入样表选择无效。")
        if "mapping_override" in form:
            raw_mapping = str(form.getvalue("mapping_override") or "")
            if len(raw_mapping) > 100_000:
                raise ValueError("字段映射内容过大。")
            if raw_mapping:
                parsed_mapping = json.loads(raw_mapping)
                if not isinstance(parsed_mapping, dict):
                    raise ValueError("字段映射格式无效。")
                mapping_override = parsed_mapping
        import_mode = str(form.getvalue("import_mode") or "initial").strip()
        if import_mode not in {"initial", "baseline", "return"}:
            raise ValueError("导入类型无效。")
        contractor_name = str(form.getvalue("contractor_name") or "").strip()[:100]
        baseline_batch_id: int | None = None
        if import_mode in {"baseline", "return"} and suffix == ".pptx":
            raise ValueError("发给包商和包商回传的文件请使用 Excel 或 CSV。")
        if import_mode == "return":
            try:
                baseline_batch_id = int(form.getvalue("baseline_batch_id") or 0)
            except (TypeError, ValueError):
                baseline_batch_id = 0
            if baseline_batch_id <= 0:
                raise ValueError("请先选择当初发给包商的原表。")
            with db() as conn:
                baseline_row = conn.execute(
                    "SELECT id, contractor_name FROM import_batches WHERE id=? AND import_mode='baseline'",
                    (baseline_batch_id,),
                ).fetchone()
            if not baseline_row:
                raise ValueError("选择的原表不存在，请重新选择。")
            contractor_name = contractor_name or str(baseline_row["contractor_name"] or "")
        token = uuid.uuid4().hex
        staged_path = STAGING_DIR / f"{token}{suffix}"
        with staged_path.open("wb") as output:
            shutil.copyfileobj(file_item.file, output)
        try:
            validate_import_file(staged_path, suffix)
            digest = sha256_file(staged_path)
            # 首次解析只读取原表头；样表必须精确匹配后才允许作为映射来源。
            sheets, records, issues = parse_source_file(staged_path, mapping_override)
            selected_template: dict[str, Any] | None = None
            template_mapping: dict[str, dict[str, int]] = {}
            template_message = ""
            mapping_source = "manual" if mapping_override else "automatic"
            if template_id is not None:
                with db() as conn:
                    row = conn.execute("SELECT * FROM import_templates WHERE id=? AND active=1", (template_id,)).fetchone()
                if not row:
                    raise ValueError("所选导入样表不存在或已停用，请重新选择。")
                selected_template = row_to_dict(row) or {}
                try:
                    selected_template["definition"] = json.loads(str(selected_template.get("definition_json") or "{}"))
                except json.JSONDecodeError:
                    selected_template["definition"] = {}
                if not mapping_override:
                    template_mapping, template_message = template_mapping_for_sheets(selected_template, sheets)
                    if template_mapping:
                        sheets, records, issues = parse_source_file(staged_path, template_mapping)
                        mapping_source = "template"
                else:
                    template_message = "本次已使用人工映射，优先级高于样表。"
            ppt_profiles = get_ppt_layout_profiles(user["id"]) if suffix == ".pptx" else {}
            if ppt_profiles:
                for record in records:
                    recognition = record.get("recognition") if isinstance(record.get("recognition"), dict) else {}
                    signature = str(recognition.get("layout_signature") or "")
                    profile = ppt_profiles.get(signature)
                    recognition["profile_matched"] = bool(profile)
                    recognition["profile_updated_at"] = str(profile.get("updated_at") or "") if profile else ""
                    record["recognition"] = recognition
                for sheet in sheets:
                    profile = ppt_profiles.get(str(sheet.get("layout_signature") or ""))
                    if profile:
                        sheet["ppt_profile_matched"] = True
                        sheet["ppt_profile_updated_at"] = str(profile.get("updated_at") or "")
            invalid_records: list[dict[str, Any]] = []
            for sheet in sheets:
                invalid_records.extend(sheet.pop("invalid_records", []) or [])
            for record in [*records, *invalid_records]:
                record["record_key"] = import_record_key(record["sheet"], record["row"])
                record["invalid"] = record in invalid_records
            for sheet in sheets:
                if suffix == ".pptx":
                    sheet.setdefault("mapping_confidence", "not_applicable")
                    sheet.setdefault("included_default", True)
                else:
                    sheet.setdefault("mapping_confidence", "certain" if sheet.get("header_row") else "none")
                    sheet.setdefault("included_default", bool(sheet.get("header_row")) and not sheet.get("hidden"))
                sheet.setdefault("mapping_candidates", [])
                sheet.setdefault("mapping_conflicts", [])
                sheet.setdefault("hidden", False)
            included_sheets = [sheet["sheet"] for sheet in sheets if sheet.get("included_default")]
            # 映射优先级：本次人工 > 精确命中的管理员样表 > 同用户历史映射 > 评分建议。
            suggested_mapping = {} if (mapping_override or template_mapping) else suggested_import_mappings(user["id"], sheets)
            if suggested_mapping and not mapping_override and not template_mapping:
                mapping_source = "personal_profile"
            guessed = guess_package_type(file_name)
            source_images = extract_images_for_commit(staged_path)
            preview_images: list[dict[str, Any]] = []
            preview_id = 0
            for record in [*records, *invalid_records]:
                row_preview_images: list[dict[str, Any]] = []
                for image_ref in record.get("images", []):
                    preview_id += 1
                    image_index = int(image_ref["image_index"])
                    identity = import_image_identity(record["sheet"], record["row"], image_index)
                    entry = {
                        "id": preview_id,
                        "identity": identity,
                        "sheet": record["sheet"],
                        "row": record["row"],
                        "image_index": image_index,
                        "photo_type": image_ref.get("photo_type") or "缺失照片",
                        "source_ref": image_ref.get("source_ref") or "",
                        "ambiguous": bool(image_ref.get("ambiguous")),
                        "record_key": record["record_key"],
                        "invalid_record": bool(record.get("invalid")),
                        "preview_path": "",
                        "valid": False,
                    }
                    image = source_images.get((record["sheet"], image_index))
                    if image is None:
                        entry["error"] = "源文件中未找到对应图片。"
                        issues.append({"sheet": record["sheet"], "row": record["row"], "issue_type": "PHOTO_MISSING", "message": entry["error"]})
                    else:
                        output = STAGING_DIR / f"{token}-image-{preview_id}.jpg"
                        try:
                            entry.update(create_import_preview_thumbnail(image, output))
                            entry["preview_path"] = str(output)
                            entry["valid"] = True
                        except ValueError as exc:
                            entry["error"] = str(exc)
                            issues.append({"sheet": record["sheet"], "row": record["row"], "issue_type": "PHOTO_INVALID", "message": f"图片{image_index}：{exc}"})
                    preview_images.append(entry)
                    row_preview_images.append({key: entry.get(key) for key in ("id", "photo_type", "source_ref", "ambiguous", "valid", "error", "width", "height")})
                record["preview_images"] = row_preview_images
            roundtrip_rows: list[dict[str, Any]] = []
            if import_mode == "return":
                roundtrip_rows = build_roundtrip_preview(records, int(baseline_batch_id or 0))
                for item in roundtrip_rows:
                    item["images"] = [
                        {
                            **image,
                            "url": f"/api/imports/preview-images/{token}/{image['id']}" if image.get("valid") else "",
                        }
                        for image in item.get("images", [])
                    ]
            fingerprints = [record.get("fingerprint") or record_fingerprint(record["values"]) for record in records]
            with db() as conn:
                duplicate_batch = conn.execute(
                    "SELECT id, file_name, imported_at FROM import_batches WHERE file_sha256 = ?",
                    (digest,),
                ).fetchone()
                duplicate_rows = {
                    row["record_fingerprint"]: row["id"]
                    for row in conn.execute(
                        f"SELECT id, record_fingerprint FROM defects WHERE record_state = 'active' AND record_fingerprint IN ({','.join('?' for _ in fingerprints)})",
                        fingerprints,
                    )
                } if fingerprints else {}
            preview_rows = []
            # 全量保留预览记录，前端按页渲染；不能因大表只让用户看到前100行。
            for record in records:
                fingerprint = record.get("fingerprint") or record_fingerprint(record["values"])
                preview_rows.append(
                    {
                        "sheet": record["sheet"],
                        "row": record["row"],
                        "record_key": record["record_key"],
                        "values": record["values"],
                        "normalized_status": record["normalized_status"],
                        "image_count": len(record.get("images", [])),
                        "images": [
                            {**image, "url": f"/api/imports/preview-images/{token}/{image['id']}" if image.get("valid") else ""}
                            for image in record.get("preview_images", [])
                        ],
                        "fingerprint": fingerprint,
                        "duplicate_id": duplicate_rows.get(fingerprint),
                        "recognition": record.get("recognition") or {},
                    }
                )
            invalid_rows = []
            for record in invalid_records:
                invalid_rows.append({
                    "sheet": record["sheet"],
                    "row": record["row"],
                    "record_key": record["record_key"],
                    "values": record["values"],
                    "images": [
                        {**image, "url": f"/api/imports/preview-images/{token}/{image['id']}" if image.get("valid") else ""}
                        for image in record.get("preview_images", [])
                    ],
                    "decision": "",
                })
            ambiguous_image_ids = [entry["id"] for entry in preview_images if entry.get("ambiguous")]
            write_staged(
                token,
                {
                    "path": str(staged_path),
                    "import_mode": import_mode,
                    "contractor_name": contractor_name,
                    "baseline_batch_id": baseline_batch_id,
                    "roundtrip_rows": roundtrip_rows,
                    "file_name": file_name,
                    "file_sha256": digest,
                    "guessed_package_type_id": guessed["id"] if guessed else None,
                    "created_at": now_iso(),
                    "previewed_by_user_id": user["id"],
                    "preview_images": preview_images,
                    "preview_image_manifest": [entry["identity"] for entry in preview_images],
                    "effective_mapping": {sheet["sheet"]: sheet.get("mapping", {}) for sheet in sheets if sheet.get("mapping")},
                    "mapping_override_applied": bool(mapping_override),
                    "preview_revision": 1,
                    "invalid_records": invalid_records,
                    "preview_records": [
                        {"record_key": record["record_key"], "sheet": record["sheet"], "row": record["row"], "values": record["values"], "recognition": record.get("recognition") or {}}
                        for record in records
                    ],
                    "invalid_decisions": {},
                    "corrections": {},
                    "photo_assignments": {},
                    "ambiguous_image_ids": ambiguous_image_ids,
                    "correction_included_sheets": included_sheets,
                    "sheet_signatures": {sheet["sheet"]: sheet_header_signature(sheet.get("headers") or []) for sheet in sheets if sheet.get("headers")},
                    "ppt_layout_profiles": [
                        {
                            "signature": record.get("recognition", {}).get("layout_signature"),
                            "fields": record.get("recognition", {}).get("fields", {}),
                        }
                        for record in records
                        if record.get("recognition", {}).get("layout_signature")
                    ],
                    "report_payload": {
                        "file_name": file_name,
                        "file_sha256": digest,
                        "created_at": now_iso(),
                        "total_rows": len(records),
                        "duplicate_count": len(duplicate_rows),
                        "included_sheets": included_sheets,
                        "sheets": sheets,
                        "issues": issues[:500],
                        "preview_rows": preview_rows,
                        "invalid_rows": invalid_rows,
                        "corrections": [],
                    },
                },
            )
            response_json(
                self,
                {
                    "preview_token": token,
                    "import_mode": import_mode,
                    "contractor_name": contractor_name,
                    "baseline_batch_id": baseline_batch_id,
                    "roundtrip_rows": roundtrip_rows,
                    "file_name": file_name,
                    "file_sha256": digest,
                    "exact_duplicate": row_to_dict(duplicate_batch),
                    "duplicate_count": len(duplicate_rows),
                    "guessed_package_type": guessed,
                    "suggested_mapping": suggested_mapping,
                    "selected_template": {key: selected_template.get(key) for key in ("id", "name", "version")} if selected_template else None,
                    "template_mapping_matched": bool(template_mapping),
                    "template_message": template_message,
                    "mapping_source": mapping_source,
                    "ppt_profile_match_count": sum(1 for record in records if record.get("recognition", {}).get("profile_matched")),
                    "sheets": sheets,
                    "included_sheets": included_sheets,
                    "total_rows": len(records),
                    "preview_page": 1,
                    "preview_page_size": 100,
                    "preview_revision": 1,
                    "invalid_rows": invalid_rows,
                    "unresolved_count": len([row for row in invalid_rows if row["sheet"] in included_sheets]) + len([entry for entry in preview_images if entry.get("ambiguous") and entry.get("sheet") in included_sheets]),
                    "issues": issues[:200],
                    "issue_groups": group_import_issues(issues),
                    "issue_count": len(issues),
                    "preview_rows": preview_rows,
                    "fields": STANDARD_FIELDS,
                    "package_types": get_package_types(),
                },
            )
        except Exception:
            staged_path.unlink(missing_ok=True)
            raise

    def _clean_theme_payload(self, payload: dict[str, Any]) -> tuple[str, list[str], int, int]:
        name = str(payload.get("name") or "").strip()
        if not name or len(name) > 100:
            raise ValueError("缺失主题不能为空，且不能超过100个字符。")
        keywords = normalize_theme_keywords(payload.get("keywords"))
        if not keywords:
            raise ValueError("请至少填写一个规则词，用逗号或换行分隔。")
        active = 1 if payload.get("active", True) not in {False, 0, "0"} else 0
        try:
            sort_order = max(-9999, min(9999, int(payload.get("sort_order") or 0)))
        except (TypeError, ValueError):
            raise ValueError("排序必须是数字。")
        return name, keywords, active, sort_order

    def api_create_defect_theme(self, user: dict[str, Any]) -> None:
        name, keywords, active, sort_order = self._clean_theme_payload(load_json_body(self))
        with db() as conn:
            cursor = conn.execute(
                "INSERT INTO defect_themes(name, keywords_json, active, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (name, json.dumps(keywords, ensure_ascii=False), active, sort_order, now_iso(), now_iso()),
            )
            theme_id = int(cursor.lastrowid)
            audit(conn, user["id"], "create_defect_theme", "defect_theme", theme_id, after={"name": name, "keywords": keywords})
        response_json(self, {"id": theme_id}, HTTPStatus.CREATED)

    def api_update_defect_theme(self, theme_id: int, user: dict[str, Any]) -> None:
        name, keywords, active, sort_order = self._clean_theme_payload(load_json_body(self))
        with db() as conn:
            before = conn.execute("SELECT * FROM defect_themes WHERE id=?", (theme_id,)).fetchone()
            if not before:
                raise AppError("缺失主题不存在。", HTTPStatus.NOT_FOUND)
            conn.execute(
                "UPDATE defect_themes SET name=?, keywords_json=?, active=?, sort_order=?, updated_at=? WHERE id=?",
                (name, json.dumps(keywords, ensure_ascii=False), active, sort_order, now_iso(), theme_id),
            )
            after = conn.execute("SELECT * FROM defect_themes WHERE id=?", (theme_id,)).fetchone()
            audit(conn, user["id"], "update_defect_theme", "defect_theme", theme_id, before=row_to_dict(before), after=row_to_dict(after))
        response_json(self, {"ok": True})

    def api_delete_defect_theme(self, theme_id: int, user: dict[str, Any]) -> None:
        with db() as conn:
            row = conn.execute("SELECT * FROM defect_themes WHERE id=?", (theme_id,)).fetchone()
            if not row:
                raise AppError("缺失主题不存在。", HTTPStatus.NOT_FOUND)
            used = int(conn.execute("SELECT COUNT(*) FROM defects WHERE defect_theme_id=?", (theme_id,)).fetchone()[0])
            if used:
                raise ValueError(f"该主题已被 {used} 条台账人工确认使用，请先停用，不能删除。")
            conn.execute("DELETE FROM defect_themes WHERE id=?", (theme_id,))
            audit(conn, user["id"], "delete_defect_theme", "defect_theme", theme_id, before=row_to_dict(row))
        response_json(self, {"ok": True})

    def api_confirm_defect_theme(self, defect_id: int, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        raw_theme_id = str(payload.get("theme_id") or "").strip()
        theme_id = int(raw_theme_id) if raw_theme_id.isdigit() else None
        with db() as conn:
            before = conn.execute("SELECT * FROM defects WHERE id=?", (defect_id,)).fetchone()
            if not before:
                raise AppError("缺失记录不存在。", HTTPStatus.NOT_FOUND)
            if before["record_state"] != "active":
                raise ValueError("作废或已合并记录不能确认主题。")
            theme_name = "未归类"
            if theme_id is not None:
                theme = conn.execute("SELECT id, name FROM defect_themes WHERE id=? AND active=1", (theme_id,)).fetchone()
                if not theme:
                    raise ValueError("主题不存在或已停用，请刷新后重试。")
                theme_name = str(theme["name"])
            conn.execute(
                "UPDATE defects SET defect_theme_id=?, theme_source=?, theme_confirmed_at=?, theme_rule_version=?, updated_at=? WHERE id=?",
                (theme_id, "manual" if theme_id else "unclassified", now_iso(), THEME_RULE_VERSION, now_iso(), defect_id),
            )
            after = conn.execute("SELECT * FROM defects WHERE id=?", (defect_id,)).fetchone()
            add_defect_event(conn, defect_id, user["id"], "主题确认", "", "", theme_name, metadata={"theme_id": theme_id, "theme_name": theme_name, "source": "manual" if theme_id else "unclassified"})
            audit(conn, user["id"], "confirm_defect_theme", "defect", defect_id, before=row_to_dict(before), after=row_to_dict(after), detail=f"缺失主题：{theme_name}")
        response_json(self, {"item": row_to_dict(after), "theme_name": theme_name})

    def api_save_import_template_from_preview(self, token: str, user: dict[str, Any]) -> None:
        """将管理员已在导入预览确认的空白 XLSX 映射保存为样表版本。"""
        staged = read_staged(token)
        if staged.get("previewed_by_user_id") not in {None, user["id"]}:
            raise PermissionError("该导入预览不属于当前用户。")
        source = Path(str(staged.get("path") or "")).resolve()
        if source.suffix.lower() != ".xlsx" or STAGING_DIR.resolve() not in source.parents or not source.is_file():
            raise ValueError("只有当前空白 XLSX 导入预览可以保存为样表。")
        if staged.get("preview_records") or staged.get("invalid_records"):
            raise ValueError("样表必须为空白格式，不能包含缺失记录或待处理异常。")
        payload = load_json_body(self)
        name = str(payload.get("name") or Path(str(staged.get("file_name") or "")).stem).strip()[:100]
        if not name:
            raise ValueError("请填写样表名称。")
        sheets, records, _issues = parse_source_file(source, staged.get("effective_mapping") or None)
        if records:
            raise ValueError("样表预览出现记录，请使用空白原表。")
        effective_mapping = staged.get("effective_mapping") if isinstance(staged.get("effective_mapping"), dict) else {}
        signatures = staged.get("sheet_signatures") if isinstance(staged.get("sheet_signatures"), dict) else {}
        definition_sheets = [
            {"sheet": sheet.get("sheet"), "header_signature": signatures.get(sheet.get("sheet")) or sheet_header_signature(sheet.get("headers") or []), "mapping": effective_mapping.get(sheet.get("sheet"), sheet.get("mapping") or {}), "photo_columns": sheet.get("photo_columns") or [], "ignored_columns": sheet.get("ignored_columns") or []}
            for sheet in sheets if sheet.get("headers") and (effective_mapping.get(sheet.get("sheet")) or sheet.get("mapping"))
        ]
        if not definition_sheets:
            raise ValueError("请先在预览中确认字段映射，再保存为样表。")
        digest = str(staged.get("file_sha256") or sha256_file(source))
        with db() as conn:
            if conn.execute("SELECT id FROM import_templates WHERE file_sha256=?", (digest,)).fetchone():
                raise ValueError("相同样表已经保存，无需重复上传。")
            version = int(conn.execute("SELECT COALESCE(MAX(version),0) FROM import_templates WHERE name=? COLLATE NOCASE", (name,)).fetchone()[0]) + 1
            target = IMPORT_TEMPLATE_DIR / f"{digest}.xlsx"
            shutil.copy2(source, target)
            cursor = conn.execute("INSERT INTO import_templates(name,version,active,file_name,file_path,file_sha256,definition_json,created_by_user_id,created_at,updated_at) VALUES (?,?,1,?,?,?,?,?,?,?)", (name, version, safe_filename(str(staged.get("file_name") or "导入样表.xlsx")), stored_data_path(target), digest, json.dumps({"sheets": definition_sheets}, ensure_ascii=False), user["id"], now_iso(), now_iso()))
            template_id = int(cursor.lastrowid)
            audit(conn, user["id"], "save_import_template_from_preview", "import_template", template_id, after={"name": name, "version": version, "source_preview": token})
        response_json(self, {"id": template_id, "version": version})

    def _clean_term_payload(self, payload: dict[str, Any]) -> tuple[int, str, list[str], int, int]:
        """规范词独立于原描述，只允许管理员维护并由工程师确认使用。"""
        raw_theme_id = str(payload.get("theme_id") or "").strip()
        if not raw_theme_id.isdigit():
            raise ValueError("请选择归属缺失主题。")
        name = re.sub(r"\s+", "", str(payload.get("name") or "")).strip()
        if not name or len(name) > 80:
            raise ValueError("规范缺失词不能为空，且不能超过80个字符。")
        aliases = [value for value in normalize_term_aliases(payload.get("aliases")) if value != name]
        active = 1 if payload.get("active", True) not in {False, 0, "0"} else 0
        try:
            sort_order = max(-9999, min(9999, int(payload.get("sort_order") or 0)))
        except (TypeError, ValueError) as exc:
            raise ValueError("排序必须是数字。") from exc
        return int(raw_theme_id), name, aliases, active, sort_order

    def api_create_defect_term(self, user: dict[str, Any]) -> None:
        theme_id, name, aliases, active, sort_order = self._clean_term_payload(load_json_body(self))
        with db() as conn:
            theme = conn.execute("SELECT name FROM defect_themes WHERE id=?", (theme_id,)).fetchone()
            if not theme:
                raise ValueError("归属缺失主题不存在。")
            cursor = conn.execute(
                "INSERT INTO defect_terms(theme_id, name, aliases_json, active, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (theme_id, name, json.dumps(aliases, ensure_ascii=False), active, sort_order, now_iso(), now_iso()),
            )
            term_id = int(cursor.lastrowid)
            audit(conn, user["id"], "create_defect_term", "defect_term", term_id, after={"theme_id": theme_id, "name": name, "aliases": aliases})
        response_json(self, {"id": term_id}, HTTPStatus.CREATED)

    def api_update_defect_term(self, term_id: int, user: dict[str, Any]) -> None:
        theme_id, name, aliases, active, sort_order = self._clean_term_payload(load_json_body(self))
        with db() as conn:
            before = conn.execute("SELECT * FROM defect_terms WHERE id=?", (term_id,)).fetchone()
            if not before:
                raise AppError("规范缺失词不存在。", HTTPStatus.NOT_FOUND)
            if not conn.execute("SELECT id FROM defect_themes WHERE id=?", (theme_id,)).fetchone():
                raise ValueError("归属缺失主题不存在。")
            conn.execute("UPDATE defect_terms SET theme_id=?, name=?, aliases_json=?, active=?, sort_order=?, updated_at=? WHERE id=?", (theme_id, name, json.dumps(aliases, ensure_ascii=False), active, sort_order, now_iso(), term_id))
            after = conn.execute("SELECT * FROM defect_terms WHERE id=?", (term_id,)).fetchone()
            audit(conn, user["id"], "update_defect_term", "defect_term", term_id, before=row_to_dict(before), after=row_to_dict(after))
        response_json(self, {"ok": True})

    def api_delete_defect_term(self, term_id: int, user: dict[str, Any]) -> None:
        with db() as conn:
            row = conn.execute("SELECT * FROM defect_terms WHERE id=?", (term_id,)).fetchone()
            if not row:
                raise AppError("规范缺失词不存在。", HTTPStatus.NOT_FOUND)
            used = int(conn.execute("SELECT COUNT(*) FROM defects WHERE defect_term_id=?", (term_id,)).fetchone()[0])
            if used:
                raise ValueError(f"该规范缺失词已被 {used} 条台账确认使用，请先停用。")
            conn.execute("DELETE FROM defect_terms WHERE id=?", (term_id,))
            audit(conn, user["id"], "delete_defect_term", "defect_term", term_id, before=row_to_dict(row))
        response_json(self, {"ok": True})

    def api_confirm_defect_term(self, defect_id: int, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        raw_term_id = str(payload.get("term_id") or "").strip()
        term_id = int(raw_term_id) if raw_term_id.isdigit() else None
        with db() as conn:
            before = conn.execute("SELECT * FROM defects WHERE id=?", (defect_id,)).fetchone()
            if not before or before["record_state"] != "active":
                raise ValueError("当前记录不能确认规范缺失词。")
            term_name = "未归类"
            theme_id = before["defect_theme_id"]
            if term_id is not None:
                term = conn.execute("SELECT id, theme_id, name FROM defect_terms WHERE id=? AND active=1", (term_id,)).fetchone()
                if not term:
                    raise ValueError("规范缺失词不存在或已停用，请刷新后重试。")
                term_name, theme_id = str(term["name"]), int(term["theme_id"])
            conn.execute("UPDATE defects SET defect_term_id=?, term_source=?, term_confirmed_at=?, defect_theme_id=COALESCE(?, defect_theme_id), updated_at=? WHERE id=?", (term_id, "manual" if term_id else "unclassified", now_iso(), theme_id, now_iso(), defect_id))
            after = conn.execute("SELECT * FROM defects WHERE id=?", (defect_id,)).fetchone()
            add_defect_event(conn, defect_id, user["id"], "规范词确认", "", "", term_name, metadata={"term_id": term_id, "term_name": term_name, "source": "manual" if term_id else "unclassified"})
            audit(conn, user["id"], "confirm_defect_term", "defect", defect_id, before=row_to_dict(before), after=row_to_dict(after), detail=f"规范缺失词：{term_name}")
        response_json(self, {"item": row_to_dict(after), "term_name": term_name})

    def api_create_import_template(self, user: dict[str, Any]) -> None:
        """仅保存空白 XLSX 原样文件及确认后的表头映射，避免模板夹带数据或宏。"""
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_IMPORT_BYTES + 1024 * 1024:
            raise AppError("样表为空或超过 50 MB 限制。", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            raise ValueError("请使用 multipart/form-data 上传样表。")
        form = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ={"REQUEST_METHOD": "POST", "CONTENT_TYPE": content_type})
        file_item = form["file"] if "file" in form else None
        if file_item is None or not getattr(file_item, "filename", ""):
            raise ValueError("请选择空白 XLSX 样表。")
        file_name = safe_filename(Path(file_item.filename).name)
        if Path(file_name).suffix.lower() != ".xlsx":
            raise ValueError("样表仅支持空白 .xlsx，不能上传 XLSM 宏文件。")
        name = str(form.getvalue("name") or Path(file_name).stem).strip()[:100]
        if not name:
            raise ValueError("请填写样表名称。")
        token = uuid.uuid4().hex
        temp_path = STAGING_DIR / f"template-{token}.xlsx"
        with temp_path.open("wb") as output:
            shutil.copyfileobj(file_item.file, output)
        try:
            validate_import_file(temp_path, ".xlsx")
            digest = sha256_file(temp_path)
            sheets, records, _issues = parse_source_file(temp_path, None)
            if records:
                raise ValueError("样表必须为空白格式，不能包含可导入的缺失记录。")
            definition_sheets = []
            for sheet in sheets:
                headers = sheet.get("headers") or []
                mapping = normalize_mapping_override({"sheet": sheet.get("mapping") or {}}).get("sheet", {})
                if not headers or not mapping:
                    continue
                definition_sheets.append({"sheet": sheet.get("sheet"), "header_signature": sheet_header_signature(headers), "mapping": mapping, "photo_columns": sheet.get("photo_columns") or [], "ignored_columns": sheet.get("ignored_columns") or []})
            if not definition_sheets:
                raise ValueError("未识别到可用表头和字段映射，请先用标准缺失表作为空白样表。")
            with db() as conn:
                duplicate = conn.execute("SELECT id FROM import_templates WHERE file_sha256=?", (digest,)).fetchone()
                if duplicate:
                    raise ValueError("相同样表已经保存，无需重复上传。")
                version = int(conn.execute("SELECT COALESCE(MAX(version), 0) FROM import_templates WHERE name=? COLLATE NOCASE", (name,)).fetchone()[0]) + 1
                target = IMPORT_TEMPLATE_DIR / f"{digest}.xlsx"
                shutil.copy2(temp_path, target)
                cursor = conn.execute("INSERT INTO import_templates(name, version, active, file_name, file_path, file_sha256, definition_json, created_by_user_id, created_at, updated_at) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?)", (name, version, file_name, stored_data_path(target), digest, json.dumps({"sheets": definition_sheets}, ensure_ascii=False), user["id"], now_iso(), now_iso()))
                template_id = int(cursor.lastrowid)
                audit(conn, user["id"], "create_import_template", "import_template", template_id, after={"name": name, "version": version, "file_sha256": digest, "sheet_count": len(definition_sheets)})
            response_json(self, {"id": template_id, "version": version}, HTTPStatus.CREATED)
        finally:
            temp_path.unlink(missing_ok=True)

    def api_update_import_template(self, template_id: int, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        active = 1 if payload.get("active", True) not in {False, 0, "0"} else 0
        with db() as conn:
            before = conn.execute("SELECT * FROM import_templates WHERE id=?", (template_id,)).fetchone()
            if not before:
                raise AppError("样表不存在。", HTTPStatus.NOT_FOUND)
            conn.execute("UPDATE import_templates SET active=?, updated_at=? WHERE id=?", (active, now_iso(), template_id))
            after = conn.execute("SELECT * FROM import_templates WHERE id=?", (template_id,)).fetchone()
            audit(conn, user["id"], "update_import_template", "import_template", template_id, before=row_to_dict(before), after=row_to_dict(after))
        response_json(self, {"ok": True})

    def api_import_template_download(self, template_id: int, user: dict[str, Any]) -> None:
        with db() as conn:
            row = conn.execute("SELECT * FROM import_templates WHERE id=?", (template_id,)).fetchone()
            if not row:
                raise AppError("样表不存在。", HTTPStatus.NOT_FOUND)
            item = row_to_dict(row) or {}
            audit(conn, user["id"], "download_import_template", "import_template", template_id, detail=str(item.get("file_name") or ""))
        path = resolve_stored_path(str(item.get("file_path") or ""))
        if not path.is_file() or IMPORT_TEMPLATE_DIR.resolve() not in path.resolve().parents:
            raise AppError("样表文件不存在或路径无效。", HTTPStatus.NOT_FOUND)
        response_file(self, path, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", safe_filename(str(item.get("file_name") or "导入样表.xlsx")))

    def api_defects(self, query: dict[str, list[str]], user: dict[str, Any]) -> None:
        filters = parse_filters(query)
        if user["role"] != "admin":
            filters["record_state"] = "active"
        page = max(1, int(query.get("page", ["1"])[0] or "1"))
        page_size = min(200, max(10, int(query.get("page_size", ["50"])[0] or "50")))
        sql_tail, params = build_query(filters)
        with db() as conn:
            total = conn.execute("SELECT COUNT(*) AS total" + build_query(filters, include_order=False)[0], params).fetchone()["total"]
            rows = conn.execute(
                """
                SELECT d.*, p.name AS package_type_name, t.name AS defect_theme_name, dt.name AS defect_term_name,
                       (SELECT display_name FROM users WHERE id = d.responsible_user_id) AS responsible_name,
                       (SELECT display_name FROM users WHERE id = d.reviewer_user_id) AS reviewer_name,
                       (SELECT COUNT(*) FROM attachments a WHERE a.defect_id = d.id) AS attachment_count
                """
                + sql_tail
                + " LIMIT ? OFFSET ?",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()
        items = [row_to_dict(row) or {} for row in rows]
        themes = get_defect_themes()
        terms = get_defect_terms()
        for item in items:
            item["theme"] = effective_theme_for_row(item, themes)
            item["term"] = effective_term_for_row(item, terms)
        response_json(self, {"items": items, "total": total, "page": page, "page_size": page_size})

    def api_evidence_candidates(self, query: dict[str, list[str]], user: dict[str, Any]) -> None:
        """列出历史台账中已有整改证据、但尚未送复查的记录；不自动改变历史状态。"""
        page = max(1, int(query.get("page", ["1"])[0] or "1"))
        page_size = min(100, max(10, int(query.get("page_size", ["50"])[0] or "50")))
        with db() as conn:
            rows = conn.execute(
                "SELECT * FROM defects WHERE record_state='active' AND normalized_status IN ('新增','整改中') ORDER BY updated_at DESC, id DESC"
            ).fetchall()
            candidates: list[dict[str, Any]] = []
            for row in rows:
                evidence = rectification_evidence_for_defect(conn, row)
                if not evidence["can_submit_review"]:
                    continue
                item = row_to_dict(row) or {}
                item["rectification_evidence"] = evidence
                candidates.append(item)
        total = len(candidates)
        offset = (page - 1) * page_size
        response_json(self, {"items": candidates[offset:offset + page_size], "total": total, "page": page, "page_size": page_size})

    def api_submit_evidence_candidates(self, user: dict[str, Any]) -> None:
        """工程师确认后批量送复查；先完整校验再写入，避免半批状态变化。"""
        payload = load_json_body(self)
        raw_ids = payload.get("ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValueError("请至少选择一条整改证据建议。")
        ids = sorted({int(value) for value in raw_ids if str(value).isdigit()})
        if not ids or len(ids) > 200:
            raise ValueError("一次可送复查 1—200 条记录。")
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            placeholders = ",".join("?" for _ in ids)
            rows = conn.execute(f"SELECT * FROM defects WHERE id IN ({placeholders}) ORDER BY id", ids).fetchall()
            if len(rows) != len(ids):
                raise ValueError("部分记录不存在，请刷新建议列表后重试。")
            checked: list[tuple[sqlite3.Row, dict[str, Any]]] = []
            for row in rows:
                if row["record_state"] != "active" or row["normalized_status"] not in {"新增", "整改中"}:
                    raise ValueError(f"编号 {int(row['id'])} 当前状态不能送复查，请刷新后处理。")
                evidence = rectification_evidence_for_defect(conn, row)
                if not evidence["can_submit_review"]:
                    raise ValueError(f"编号 {int(row['id'])} 缺少有效整改照片或整改说明。")
                checked.append((row, evidence))
            for row, evidence in checked:
                before = row_to_dict(row)
                conn.execute(
                    "UPDATE defects SET normalized_status='待复查', submitted_by_user_id=?, updated_at=? WHERE id=?",
                    (user["id"], now_iso(), row["id"]),
                )
                add_defect_event(
                    conn, int(row["id"]), user["id"], "历史资料送复查", row["normalized_status"], "待复查",
                    evidence["evidence_summary"],
                    metadata=evidence_event_metadata(evidence, source="existing_ledger"),
                )
                after = conn.execute("SELECT * FROM defects WHERE id=?", (row["id"],)).fetchone()
                audit(conn, user["id"], "prepare_review_from_evidence", "defect", row["id"], before=before, after=row_to_dict(after), detail=evidence["evidence_summary"])
        response_json(self, {"submitted": len(ids), "ids": ids})

    def api_defect_detail(self, defect_id: int, user: dict[str, Any]) -> None:
        with db() as conn:
            row = conn.execute(
                """
                SELECT d.*, p.name AS package_type_name, t.name AS defect_theme_name, dt.name AS defect_term_name,
                       (SELECT display_name FROM users WHERE id = d.responsible_user_id) AS responsible_name,
                       (SELECT display_name FROM users WHERE id = d.reviewer_user_id) AS reviewer_name,
                       (SELECT username FROM users WHERE id = d.reviewer_user_id) AS reviewer_username,
                       (SELECT role FROM users WHERE id = d.reviewer_user_id) AS reviewer_role
                FROM defects d LEFT JOIN package_types p ON p.id = d.package_type_id
                LEFT JOIN defect_themes t ON t.id = d.defect_theme_id
                LEFT JOIN defect_terms dt ON dt.id = d.defect_term_id
                WHERE d.id = ?
                """,
                (defect_id,),
            ).fetchone()
            if not row:
                raise AppError("缺失记录不存在。", HTTPStatus.NOT_FOUND)
            if row["record_state"] != "active" and user["role"] != "admin":
                raise PermissionError("只有管理员可以查看作废或合并记录。")
            attachments = conn.execute(
                """
                SELECT a.id, a.photo_type, a.source_ref, a.original_name, a.size_bytes, a.created_at,
                       u.display_name AS uploaded_by_name, a.uploaded_by_user_id
                FROM attachments a LEFT JOIN users u ON u.id = a.uploaded_by_user_id
                WHERE a.defect_id = ? ORDER BY a.id
                """,
                (defect_id,),
            ).fetchall()
            events = conn.execute(
                """
                SELECT e.*,
                       COALESCE(e.actor_display_name, u.display_name) AS user_name,
                       COALESCE(e.actor_username, u.username) AS username,
                       COALESCE(e.actor_role, u.role) AS user_role
                FROM defect_events e LEFT JOIN users u ON u.id = e.user_id
                WHERE e.defect_id = ? ORDER BY e.id
                """,
                (defect_id,),
            ).fetchall()
            merged_records = conn.execute(
                """
                SELECT id, source_file, source_sheet, source_row, description, merged_at, merge_reason
                FROM defects WHERE merged_into_id = ? AND record_state = 'merged' ORDER BY id
                """,
                (defect_id,),
            ).fetchall()
            external_reviews = conn.execute(
                """
                SELECT r.*, u.display_name AS imported_by_name
                FROM external_review_feedback r
                LEFT JOIN users u ON u.id=r.imported_by_user_id
                WHERE r.defect_id=?
                ORDER BY r.id DESC
                """,
                (defect_id,),
            ).fetchall()
            merged_into = None
            if row["merged_into_id"]:
                merged_into = conn.execute(
                    "SELECT id, description, source_file FROM defects WHERE id = ?",
                    (row["merged_into_id"],),
                ).fetchone()
        item = row_to_dict(row) or {}
        item["theme"] = effective_theme_for_row(item, get_defect_themes())
        item["term"] = effective_term_for_row(item, get_defect_terms())
        with db() as evidence_conn:
            item["rectification_evidence"] = rectification_evidence_for_defect(evidence_conn, row)
        event_items = [defect_event_dict(entry) for entry in events]
        closure_record = None
        if item.get("normalized_status") == "已关闭":
            closure_record = next(
                (entry for entry in reversed(event_items) if entry.get("to_status") == "已关闭"),
                None,
            )
        response_json(self, {
            "item": item,
            "attachments": [row_to_dict(entry) for entry in attachments],
            "events": event_items,
            "closure_record": closure_record,
            "field_differences": defect_field_differences(item),
            "baseline_kind": item.get("baseline_kind") or "",
            "merged_records": [row_to_dict(entry) for entry in merged_records],
            "merged_into": row_to_dict(merged_into),
            "external_reviews": [row_to_dict(entry) for entry in external_reviews],
        })

    def _clean_defect_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        clean = {key: str(payload.get(key) or "").strip() for key in DEFECT_MUTABLE_FIELDS}
        if not clean["description"]:
            raise ValueError("问题描述为必填项。")
        for key in ("inspection_date", "completion_time", "due_date"):
            clean[key], valid = parse_date_text(clean[key])
            if not valid:
                raise ValueError(f"{key} 日期格式无效。")
        clean["building"] = normalize_building_value(clean.get("building"))
        clean["package_type_id"] = int(payload["package_type_id"]) if str(payload.get("package_type_id") or "").isdigit() else None
        clean["responsible_user_id"] = int(payload["responsible_user_id"]) if str(payload.get("responsible_user_id") or "").isdigit() else None
        return clean


    def _prepare_quick_entry_payload(self, payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
        limits = {
            "building": 200, "floor": 200, "position": 200, "system_name": 200,
            "description": 4000, "responsible_unit": 200,
        }
        labels = {
            "building": "栋号", "floor": "楼层", "position": "位置", "system_name": "系统",
            "description": "问题描述", "responsible_unit": "责任单位",
        }
        for key, limit in limits.items():
            if len(str(payload.get(key) or "")) > limit:
                raise ValueError(f"{labels[key]}不能超过 {limit} 字。")
        prepared = {
            key: payload.get(key, "")
            for key in (
                "package_type_id", "building", "floor", "position", "system_name",
                "description", "defect_level", "responsible_unit", "responsible_user_id", "due_date",
            )
        }
        prepared.update(
            {
                "serial_no": "",
                "inspection_date": date.today().isoformat(),
                "inspector": user["display_name"],
                "measure": "",
                "completion_time": "",
                "raw_status": "",
            }
        )
        return self._clean_defect_payload(prepared)

    def api_quick_duplicate_check(self, user: dict[str, Any]) -> None:
        clean = self._prepare_quick_entry_payload(load_json_body(self), user)
        with db() as conn:
            items = find_quick_duplicate_candidates(conn, clean)
        response_json(self, {"has_duplicates": bool(items), "items": items})

    def _manual_batch_id(self, conn: sqlite3.Connection, user_id: int) -> int:
        row = conn.execute("SELECT id FROM import_batches WHERE file_name = '手工录入' AND stored_file_path = '' ORDER BY id LIMIT 1").fetchone()
        if row:
            return int(row["id"])
        cursor = conn.execute(
            "INSERT INTO import_batches(file_name, stored_file_path, total_rows, success_rows, issue_rows, imported_by_user_id) VALUES ('手工录入', '', 0, 0, 0, ?)",
            (user_id,),
        )
        return int(cursor.lastrowid)

    def _insert_manual_defect(
        self,
        conn: sqlite3.Connection,
        clean: dict[str, Any],
        user: dict[str, Any],
        *,
        source_name: str,
    ) -> int:
        """写入一条新增状态记录，供完整录入和快速录入共用。"""
        now = now_iso()
        values = {key: clean.get(key, "") for key in FIELD_KEYS}
        batch_id = self._manual_batch_id(conn, user["id"])
        package_row = conn.execute("SELECT name FROM package_types WHERE id = ?", (clean["package_type_id"],)).fetchone() if clean["package_type_id"] else None
        responsible_row = conn.execute("SELECT display_name FROM users WHERE id = ?", (clean["responsible_user_id"],)).fetchone() if clean["responsible_user_id"] else None
        baseline = build_defect_baseline(
            values,
            package_type_name=package_row["name"] if package_row else "",
            responsible_name=responsible_row["display_name"] if responsible_row else "",
        )
        cursor = conn.execute(
            """
            INSERT INTO defects(
                batch_id, package_type_id, source_file, source_sheet, source_row,
                serial_no, inspection_date, inspector, building, floor, position, system_name,
                description, defect_level, measure, completion_time, raw_status, normalized_status,
                record_fingerprint, responsible_user_id, responsible_unit,
                contractor_name, liaison_name, rectifier_name, suggestion, due_date,
                source_baseline_json, baseline_kind, updated_at
            ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '新增', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', ?)
            """,
            (
                batch_id, clean["package_type_id"], source_name, source_name,
                clean["serial_no"], clean["inspection_date"], clean["inspector"], clean["building"],
                clean["floor"], clean["position"], clean["system_name"], clean["description"],
                clean["defect_level"], clean["measure"], clean["completion_time"], clean.get("raw_status", ""),
                record_fingerprint(values), clean["responsible_user_id"], clean["responsible_unit"],
                clean["contractor_name"], clean["liaison_name"], clean["rectifier_name"], clean["suggestion"],
                clean["due_date"], json.dumps(baseline, ensure_ascii=False, sort_keys=True), now,
            ),
        )
        defect_id = int(cursor.lastrowid)
        conn.execute(
            "UPDATE import_batches SET total_rows = total_rows + 1, success_rows = success_rows + 1 WHERE id = ?",
            (batch_id,),
        )
        add_defect_event(conn, defect_id, user["id"], "新建", "", "新增", source_name)
        audit(conn, user["id"], "create", "defect", defect_id, after=clean, detail=source_name)
        return defect_id

    def api_create_defect(self, user: dict[str, Any]) -> None:
        clean = self._clean_defect_payload(load_json_body(self))
        with db() as conn:
            defect_id = self._insert_manual_defect(conn, clean, user, source_name="手工录入")
        response_json(self, {"id": defect_id}, HTTPStatus.CREATED)

    def api_quick_entry(self, user: dict[str, Any]) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_QUICK_ENTRY_BYTES:
            raise AppError("快速录入请求为空或超过 102 MB 限制。", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            raise ValueError("快速录入必须使用 multipart/form-data。")
        form = cgi.FieldStorage(
            fp=self.rfile,
            headers=self.headers,
            environ={"REQUEST_METHOD": "POST", "CONTENT_TYPE": content_type},
        )
        payload = {
            key: form.getfirst(key, "")
            for key in (
                "package_type_id", "building", "floor", "position", "system_name",
                "description", "defect_level", "responsible_unit", "responsible_user_id", "due_date",
            )
        }
        clean = self._prepare_quick_entry_payload(payload, user)
        photo_items: list[Any] = []
        for field_name in ("photos", "photo"):
            if field_name not in form:
                continue
            items = form[field_name]
            items = items if isinstance(items, list) else [items]
            photo_items.extend(item for item in items if getattr(item, "filename", ""))
        if len(photo_items) > MAX_QUICK_PHOTOS:
            raise ValueError(f"一次最多上传 {MAX_QUICK_PHOTOS} 张照片。")
        outputs: list[Path] = []
        try:
            with db() as conn:
                defect_id = self._insert_manual_defect(conn, clean, user, source_name="快速录入")
                for photo_item in photo_items:
                    output, size, digest = save_uploaded_photo(photo_item, defect_id, "缺失照片")
                    outputs.append(output)
                    cursor = conn.execute(
                        """
                        INSERT INTO attachments(
                            defect_id, photo_type, source_ref, file_path, original_name,
                            uploaded_by_user_id, size_bytes, sha256
                        ) VALUES (?, '缺失照片', '快速录入', ?, ?, ?, ?, ?)
                        """,
                        (
                            defect_id,
                            stored_data_path(output),
                            safe_filename(Path(photo_item.filename).name),
                            user["id"],
                            size,
                            digest,
                        ),
                    )
                    attachment_id = int(cursor.lastrowid)
                    add_defect_event(conn, defect_id, user["id"], "上传照片", "", "", "缺失照片")
                    audit(
                        conn,
                        user["id"],
                        "upload",
                        "attachment",
                        attachment_id,
                        after={"defect_id": defect_id, "photo_type": "缺失照片", "size": size},
                        detail="快速录入原图",
                    )
                recent = {key: payload.get(key, "") for key in clean_quick_preference(payload)}
                set_user_preference(conn, user["id"], "quick_recent", recent)
                set_user_preference(conn, user["id"], "quick_draft", {})
        except Exception:
            for output in outputs:
                output.unlink(missing_ok=True)
            raise
        response_json(
            self,
            {
                "id": defect_id,
                "status": "新增",
                "has_photo": bool(photo_items),
                "photo_count": len(photo_items),
            },
            HTTPStatus.CREATED,
        )

    def api_update_defect(self, defect_id: int, user: dict[str, Any]) -> None:
        clean = self._clean_defect_payload(load_json_body(self))
        values = {key: clean.get(key, "") for key in FIELD_KEYS}
        with db() as conn:
            before = conn.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
            if not before:
                raise AppError("缺失记录不存在。", HTTPStatus.NOT_FOUND)
            if before["record_state"] != "active":
                raise ValueError("作废或已合并记录不能修改。")
            if before["normalized_status"] == "已关闭":
                raise ValueError("已关闭记录不能修改，请先由管理员重新打开。")
            assignments = ", ".join(f"{key} = ?" for key in DEFECT_MUTABLE_FIELDS)
            conn.execute(
                f"UPDATE defects SET {assignments}, package_type_id = ?, responsible_user_id = ?, record_fingerprint = ?, updated_at = ? WHERE id = ?",
                [*[clean[key] for key in DEFECT_MUTABLE_FIELDS], clean["package_type_id"], clean["responsible_user_id"], record_fingerprint(values), now_iso(), defect_id],
            )
            after = conn.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
            audit(conn, user["id"], "update", "defect", defect_id, before=row_to_dict(before), after=row_to_dict(after))
        response_json(self, {"item": row_to_dict(after)})

    def _prepare_bulk_update_request(self, payload: dict[str, Any]) -> tuple[list[int], dict[str, Any]]:
        ids = sorted({int(value) for value in payload.get("ids") or [] if str(value).isdigit()})
        if not ids:
            raise ValueError("请选择需要批量处理的缺失记录。")
        if len(ids) > 500:
            raise ValueError("一次最多批量处理 500 条记录。")

        updates: dict[str, Any] = {}
        for key in ("package_type_id", "responsible_user_id"):
            if key not in payload:
                continue
            value = str(payload.get(key) or "").strip()
            if not value:
                raise ValueError(f"{BULK_EDITABLE_FIELDS[key]}为空，不会执行批量清空。")
            if not value.isdigit():
                raise ValueError(f"{BULK_EDITABLE_FIELDS[key]}无效。")
            updates[key] = int(value)
        if "responsible_unit" in payload:
            value = str(payload.get("responsible_unit") or "").strip()
            if not value:
                raise ValueError("责任单位为空，不会执行批量清空。")
            if len(value) > 200:
                raise ValueError("责任单位不能超过 200 个字符。")
            updates["responsible_unit"] = value
        if "due_date" in payload:
            raw_due_date = str(payload.get("due_date") or "").strip()
            if not raw_due_date:
                raise ValueError("计划完成日期为空，不会执行批量清空。")
            due_date, valid = parse_date_text(raw_due_date)
            if not valid or not due_date:
                raise ValueError("计划完成日期格式无效。")
            updates["due_date"] = due_date
        if not updates:
            raise ValueError("请选择至少一个批量更新字段。")
        return ids, updates

    def _validate_bulk_update_references(self, conn: sqlite3.Connection, updates: dict[str, Any]) -> dict[str, str]:
        display_values = {key: str(value) for key, value in updates.items()}
        if updates.get("package_type_id"):
            row = conn.execute("SELECT name, active FROM package_types WHERE id = ?", (updates["package_type_id"],)).fetchone()
            if not row:
                raise ValueError("选择的包案类型不存在。")
            if not row["active"]:
                raise ValueError("不能批量设置为已停用的包案类型。")
            display_values["package_type_id"] = row["name"]
        if updates.get("responsible_user_id"):
            row = conn.execute("SELECT display_name, active FROM users WHERE id = ?", (updates["responsible_user_id"],)).fetchone()
            if not row:
                raise ValueError("选择的责任人不存在。")
            if not row["active"]:
                raise ValueError("不能批量分派给已停用用户。")
            display_values["responsible_user_id"] = row["display_name"]
        return display_values

    def _analyze_bulk_update(
        self,
        conn: sqlite3.Connection,
        ids: list[int],
        updates: dict[str, Any],
        expected_versions: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "selected": len(ids),
            "eligible": 0,
            "skipped_closed": 0,
            "skipped_inactive": 0,
            "missing": 0,
            "unchanged": 0,
            "conflicts": 0,
            "expected_versions": {},
            "_eligible_rows": [],
            "_conflict_ids": [],
        }
        for defect_id in ids:
            row = conn.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
            if not row:
                result["missing"] += 1
                continue
            current_version = str(row["updated_at"] or row["created_at"] or "")
            result["expected_versions"][str(defect_id)] = current_version
            if expected_versions is not None:
                expected = str(expected_versions.get(str(defect_id)) or "")
                if not expected or expected != current_version:
                    result["conflicts"] += 1
                    result["_conflict_ids"].append(defect_id)
                    continue
            if row["record_state"] != "active":
                result["skipped_inactive"] += 1
                continue
            if row["normalized_status"] == "已关闭":
                result["skipped_closed"] += 1
                continue
            effective = {key: value for key, value in updates.items() if value != row[key]}
            if not effective:
                result["unchanged"] += 1
                continue
            result["eligible"] += 1
            result["_eligible_rows"].append({"row": row, "fields": effective})
        return result

    def api_bulk_update_preview(self, user: dict[str, Any]) -> None:
        ids, updates = self._prepare_bulk_update_request(load_json_body(self))
        with db() as conn:
            display_values = self._validate_bulk_update_references(conn, updates)
            analysis = self._analyze_bulk_update(conn, ids, updates)
        analysis.pop("_eligible_rows", None)
        analysis.pop("_conflict_ids", None)
        analysis["fields"] = [
            {"key": key, "label": BULK_EDITABLE_FIELDS[key], "value": display_values[key]}
            for key in updates
        ]
        response_json(self, analysis)

    def api_bulk_update_defects(self, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        ids, updates = self._prepare_bulk_update_request(payload)
        expected_versions = payload.get("expected_versions")
        if expected_versions is not None and not isinstance(expected_versions, dict):
            raise ValueError("批量预览版本信息无效，请重新检查。")
        operation_id = uuid.uuid4().hex[:12]
        with db() as conn:
            # 预览版本核对和实际写入置于同一写事务，避免并发请求在中间插入修改。
            conn.execute("BEGIN IMMEDIATE")
            self._validate_bulk_update_references(conn, updates)
            analysis = self._analyze_bulk_update(conn, ids, updates, expected_versions)
            conflict_ids = analysis.pop("_conflict_ids")
            if conflict_ids:
                labels = "、".join(f"编号 {value}" for value in conflict_ids[:10])
                raise AppError(f"以下记录在预览后发生变化：{labels}。请重新预览；本批次未保存。", HTTPStatus.CONFLICT)
            eligible_rows = analysis.pop("_eligible_rows")
            saved_at = now_iso()
            for item in eligible_rows:
                before = item["row"]
                fields = item["fields"]
                merged = row_to_dict(before) or {}
                merged.update(fields)
                fingerprint_values = {key: merged.get(key, "") for key in FIELD_KEYS}
                assignments = ", ".join(f"{key} = ?" for key in fields)
                conn.execute(
                    f"UPDATE defects SET {assignments}, record_fingerprint = ?, updated_at = ? WHERE id = ?",
                    [*fields.values(), record_fingerprint(fingerprint_values), saved_at, before["id"]],
                )
                after = conn.execute("SELECT * FROM defects WHERE id = ?", (before["id"],)).fetchone()
                field_names = "、".join(BULK_EDITABLE_FIELDS[key] for key in fields)
                detail = json.dumps({"operation_id": operation_id, "fields": list(fields)}, ensure_ascii=False)
                add_defect_event(
                    conn, before["id"], user["id"], "批量更新",
                    before["normalized_status"], before["normalized_status"],
                    f"批次 {operation_id}；修改字段：{field_names}",
                )
                audit(
                    conn, user["id"], "bulk_update", "defect", before["id"],
                    before=row_to_dict(before), after=row_to_dict(after), detail=detail,
                )
            analysis["updated"] = len(eligible_rows)
            analysis["operation_id"] = operation_id
        response_json(self, analysis)

    def _prepare_bulk_void_request(self, payload: dict[str, Any]) -> list[int]:
        """解析管理员批量作废范围；作废可恢复，禁止物理删除工程留痕。"""
        ids = sorted({int(value) for value in payload.get("ids") or [] if str(value).isdigit()})
        if not ids:
            raise ValueError("请选择需要作废的缺失记录。")
        if len(ids) > 500:
            raise ValueError("一次最多作废 500 条记录。")
        return ids

    def _analyze_bulk_void(
        self,
        conn: sqlite3.Connection,
        ids: list[int],
        expected_versions: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """预览批量作废，提交时复核版本，避免误覆盖他人刚刚的修改。"""
        result: dict[str, Any] = {
            "selected": len(ids), "eligible": 0, "already_inactive": 0, "missing": 0,
            "conflicts": 0, "expected_versions": {}, "_eligible_rows": [], "_conflict_ids": [],
        }
        for defect_id in ids:
            row = conn.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
            if not row:
                result["missing"] += 1
                continue
            current_version = str(row["updated_at"] or row["created_at"] or "")
            result["expected_versions"][str(defect_id)] = current_version
            if expected_versions is not None:
                expected = str(expected_versions.get(str(defect_id)) or "")
                if not expected or expected != current_version:
                    result["conflicts"] += 1
                    result["_conflict_ids"].append(defect_id)
                    continue
            if str(row["record_state"] or "active") != "active":
                result["already_inactive"] += 1
                continue
            result["eligible"] += 1
            result["_eligible_rows"].append(row)
        return result

    def api_bulk_void_preview(self, user: dict[str, Any]) -> None:
        ids = self._prepare_bulk_void_request(load_json_body(self))
        with db() as conn:
            analysis = self._analyze_bulk_void(conn, ids)
        analysis.pop("_eligible_rows", None)
        analysis.pop("_conflict_ids", None)
        response_json(self, analysis)

    def api_bulk_void_defects(self, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        if str(payload.get("confirmation") or "").strip() != "作废":
            raise ValueError("请确认批量作废风险后再提交。")
        ids = self._prepare_bulk_void_request(payload)
        expected_versions = payload.get("expected_versions")
        if not isinstance(expected_versions, dict):
            raise ValueError("批量作废预览已失效，请重新核对。")
        operation_id = uuid.uuid4().hex[:12]
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            analysis = self._analyze_bulk_void(conn, ids, expected_versions)
            conflict_ids = analysis.pop("_conflict_ids")
            if conflict_ids:
                labels = "、".join(f"编号 {value}" for value in conflict_ids[:10])
                raise AppError(f"以下记录在核对后发生变化：{labels}。请重新预览；本批次未作废。", HTTPStatus.CONFLICT)
            eligible_rows = analysis.pop("_eligible_rows")
            saved_at = now_iso()
            for before in eligible_rows:
                defect_id = int(before["id"])
                conn.execute("UPDATE defects SET record_state='void', updated_at=? WHERE id=?", (saved_at, defect_id))
                after = conn.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
                add_defect_event(
                    conn, defect_id, user["id"], "批量作废", before["normalized_status"], before["normalized_status"],
                    f"批次 {operation_id}；管理员批量作废，可在记录状态“全部”中恢复",
                )
                audit(
                    conn, user["id"], "bulk_void", "defect", defect_id,
                    before=row_to_dict(before), after=row_to_dict(after),
                    detail=json.dumps({"operation_id": operation_id, "mode": "soft_void"}, ensure_ascii=False),
                )
            analysis["voided"] = len(eligible_rows)
            analysis["operation_id"] = operation_id
        response_json(self, analysis)

    def api_duplicate_check(self, user: dict[str, Any]) -> None:
        """按多字段加权列出重复候选，供管理员人工选择作废对象。"""
        ids = self._prepare_bulk_void_request(load_json_body(self))
        columns = "id, inspection_date, inspector, building, floor, position, system_name, description, package_type_id, normalized_status, record_state"
        with db() as conn:
            rows = [row_to_dict(row) or {} for row in conn.execute(
                f"SELECT {columns} FROM defects WHERE record_state='active' ORDER BY id"
            ).fetchall()]
        selected = {int(value) for value in ids}
        selected_rows = [row for row in rows if int(row.get("id") or 0) in selected]
        by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            inspection_date = normalize_text(row.get("inspection_date"))
            if inspection_date:
                by_date[inspection_date].append(row)
        location_weights = (("building", "栋号", 5), ("floor", "楼层", 4), ("position", "位置", 8), ("system_name", "系统", 8))
        pairs: list[dict[str, Any]] = []
        seen_pairs: set[tuple[int, int]] = set()
        for source in selected_rows:
            source_id = int(source["id"])
            source_date = normalize_text(source.get("inspection_date"))
            source_description = normalize_text(source.get("description"))[:4000]
            # 复检日期不同即代表新的现场发现：保留为独立缺失，用于继续催办，绝不作为作废候选。
            candidates: dict[int, dict[str, Any]] = {
                int(candidate["id"]): candidate
                for candidate in (by_date.get(source_date, []) if source_date else [])
            }
            for candidate_id, candidate in candidates.items():
                if candidate_id == source_id:
                    continue
                pair_key = tuple(sorted((source_id, candidate_id)))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                candidate_date = normalize_text(candidate.get("inspection_date"))
                candidate_description = normalize_text(candidate.get("description"))[:4000]
                same_date = bool(source_date and source_date == candidate_date)
                if not same_date:
                    continue
                same_description = bool(source_description and source_description == candidate_description)
                description_similarity = SequenceMatcher(None, source_description, candidate_description).ratio() if source_description and candidate_description else 0.0
                matched_locations: list[str] = []
                score = 0.0
                factors: list[str] = []
                score += 35
                factors.append("巡检时间一致")
                source_inspector = normalize_text(source.get("inspector"))
                candidate_inspector = normalize_text(candidate.get("inspector"))
                if source_inspector and candidate_inspector and source_inspector == candidate_inspector:
                    factors.append("巡检人一致")
                elif source_inspector and candidate_inspector:
                    factors.append("巡检人不同，仍需人工核对")
                if same_description:
                    score += 40
                    factors.append("问题描述一致")
                elif description_similarity >= 0.86:
                    score += description_similarity * 40
                    factors.append(f"问题描述相似 {round(description_similarity * 100)}%")
                for key, label, weight in location_weights:
                    left = normalize_text(source.get(key))
                    right = normalize_text(candidate.get(key))
                    if left and right and left == right:
                        score += weight
                        matched_locations.append(label)
                if matched_locations:
                    factors.append("、".join(matched_locations) + "一致")
                if source.get("package_type_id") and source.get("package_type_id") == candidate.get("package_type_id"):
                    score += 3
                    factors.append("包案一致")
                # 仅同一巡检日期内才允许做重复核对；相似描述还需至少两项位置吻合。
                include = same_description or (description_similarity >= 0.86 and len(matched_locations) >= 2)
                if not include:
                    continue
                score = min(100, round(score, 1))
                pairs.append({
                    "left": source, "right": candidate, "score": score,
                    "confidence": "高" if score >= 85 else "需人工确认",
                    "factors": factors,
                })
        pairs.sort(key=lambda item: (-float(item["score"]), int(item["left"]["id"]), int(item["right"]["id"])))
        response_json(self, {"selected": len(ids), "pairs": pairs[:100], "truncated": len(pairs) > 100})

    def api_grid_update_defects(self, user: dict[str, Any]) -> None:
        """校验完整批次后一次提交，避免表格编辑产生半批数据。"""
        payload = load_json_body(self)
        changes = payload.get("changes")
        if not isinstance(changes, list) or not changes:
            raise ValueError("没有需要保存的表格修改。")
        if len(changes) > 200:
            raise ValueError("一次最多保存 200 条记录。")

        normalized: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        for index, change in enumerate(changes, start=1):
            if not isinstance(change, dict) or not str(change.get("id") or "").isdigit():
                raise ValueError(f"第 {index} 项缺少有效记录编号。")
            defect_id = int(change["id"])
            if defect_id in seen_ids:
                raise ValueError(f"编号 {defect_id} 在本批次中重复。")
            seen_ids.add(defect_id)
            fields = change.get("fields")
            if not isinstance(fields, dict) or not fields:
                raise ValueError(f"编号 {defect_id} 没有有效修改字段。")
            unknown = sorted(set(fields) - set(GRID_EDITABLE_FIELDS))
            if unknown:
                raise ValueError(f"编号 {defect_id} 包含不可在表格中修改的字段：{', '.join(unknown)}。")
            normalized.append({
                "id": defect_id,
                "expected_updated_at": str(change.get("expected_updated_at") or "").strip(),
                "fields": fields,
            })

        with db() as conn:
            # 先取得写锁再核验版本，确保整批保存期间记录不会被另一请求改写。
            conn.execute("BEGIN IMMEDIATE")
            placeholders = ",".join("?" for _ in seen_ids)
            rows = conn.execute(
                f"SELECT * FROM defects WHERE id IN ({placeholders}) ORDER BY id",
                sorted(seen_ids),
            ).fetchall()
            row_map = {int(row["id"]): row for row in rows}
            missing_ids = sorted(seen_ids - set(row_map))
            if missing_ids:
                labels = "、".join(f"编号 {value}" for value in missing_ids[:10])
                raise AppError(f"记录已不存在：{labels}。本批次未保存。", HTTPStatus.CONFLICT)

            package_ids: set[int] = set()
            user_ids: set[int] = set()
            prepared: list[dict[str, Any]] = []
            conflicts: list[int] = []
            for change in normalized:
                row = row_map[change["id"]]
                current_version = str(row["updated_at"] or row["created_at"] or "")
                if not change["expected_updated_at"] or change["expected_updated_at"] != current_version:
                    conflicts.append(change["id"])
                    continue
                if row["record_state"] != "active":
                    raise ValueError(f"编号 {change['id']} 不是有效记录，不能修改。")
                if row["normalized_status"] == "已关闭":
                    raise ValueError(f"编号 {change['id']} 已关闭，不能修改。")

                clean_fields: dict[str, Any] = {}
                for key, raw_value in change["fields"].items():
                    value = str(raw_value or "").strip()
                    if key in {"package_type_id", "responsible_user_id"}:
                        if value and not value.isdigit():
                            raise ValueError(f"编号 {change['id']} 的{GRID_EDITABLE_FIELDS[key]}无效。")
                        clean_fields[key] = int(value) if value else None
                        if clean_fields[key]:
                            (package_ids if key == "package_type_id" else user_ids).add(clean_fields[key])
                    elif key == "due_date":
                        clean_fields[key], valid = parse_date_text(value)
                        if not valid:
                            raise ValueError(f"编号 {change['id']} 的计划完成日期格式无效。")
                    elif key == "defect_level":
                        level = value.upper()
                        if level not in {"", "A", "B", "C"}:
                            raise ValueError(f"编号 {change['id']} 的缺失等级只能为 A、B、C 或留空。")
                        clean_fields[key] = level
                    else:
                        if len(value) > 200:
                            raise ValueError(f"编号 {change['id']} 的{GRID_EDITABLE_FIELDS[key]}超过 200 个字符。")
                        clean_fields[key] = value
                effective = {key: value for key, value in clean_fields.items() if value != row[key]}
                if effective:
                    prepared.append({"row": row, "fields": effective})

            if conflicts:
                labels = "、".join(f"编号 {value}" for value in sorted(conflicts)[:10])
                raise AppError(
                    f"以下记录已发生变化：{labels}。请退出表格编辑并刷新后重试；本批次未保存。",
                    HTTPStatus.CONFLICT,
                )

            if package_ids:
                package_rows = conn.execute(
                    f"SELECT id, active FROM package_types WHERE id IN ({','.join('?' for _ in package_ids)})",
                    sorted(package_ids),
                ).fetchall()
                active_ids = {int(row["id"]) for row in package_rows if row["active"]}
                if package_ids - active_ids:
                    raise ValueError("选择的包案类型不存在或已停用。")
            if user_ids:
                user_rows = conn.execute(
                    f"SELECT id, active FROM users WHERE id IN ({','.join('?' for _ in user_ids)})",
                    sorted(user_ids),
                ).fetchall()
                active_ids = {int(row["id"]) for row in user_rows if row["active"]}
                if user_ids - active_ids:
                    raise ValueError("选择的责任人不存在或已停用。")

            saved_at = now_iso()
            for item in prepared:
                before = item["row"]
                fields = item["fields"]
                merged = row_to_dict(before) or {}
                merged.update(fields)
                fingerprint_values = {key: merged.get(key, "") for key in FIELD_KEYS}
                assignments = ", ".join(f"{key} = ?" for key in fields)
                conn.execute(
                    f"UPDATE defects SET {assignments}, record_fingerprint = ?, updated_at = ? WHERE id = ?",
                    [*fields.values(), record_fingerprint(fingerprint_values), saved_at, before["id"]],
                )
                after = conn.execute("SELECT * FROM defects WHERE id = ?", (before["id"],)).fetchone()
                field_names = "、".join(GRID_EDITABLE_FIELDS[key] for key in fields)
                add_defect_event(
                    conn, before["id"], user["id"], "表格编辑",
                    before["normalized_status"], before["normalized_status"],
                    f"修改字段：{field_names}",
                )
                audit(
                    conn, user["id"], "grid_update", "defect", before["id"],
                    before=row_to_dict(before), after=row_to_dict(after), detail=f"表格字段：{field_names}",
                )

        response_json(self, {"updated": len(prepared), "requested": len(normalized), "updated_at": saved_at})
    def api_defect_disposition(self, defect_id: int, user: dict[str, Any]) -> None:
        """管理员执行可撤销的数据治理，不物理删除记录和附件。"""
        payload = load_json_body(self)
        action = str(payload.get("action") or "").strip()
        reason = str(payload.get("reason") or "").strip()
        if not reason:
            raise ValueError("必须填写处理原因。")
        now = now_iso()
        with db() as conn:
            source = conn.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
            if not source:
                raise AppError("缺失记录不存在。", HTTPStatus.NOT_FOUND)
            before = row_to_dict(source)
            if action == "void":
                if source["record_state"] != "active":
                    raise ValueError("只有有效记录可以作废。")
                conn.execute(
                    "UPDATE defects SET record_state='void', void_reason=?, voided_by_user_id=?, voided_at=?, updated_at=? WHERE id=?",
                    (reason, user["id"], now, now, defect_id),
                )
                event_type = "作废"
            elif action == "restore":
                if source["record_state"] != "void":
                    raise ValueError("只有作废记录可以恢复。")
                conn.execute(
                    "UPDATE defects SET record_state='active', void_reason='', voided_by_user_id=NULL, voided_at=NULL, updated_at=? WHERE id=?",
                    (now, defect_id),
                )
                event_type = "恢复作废记录"
            elif action == "merge":
                target_id = int(payload.get("target_id") or 0)
                if target_id <= 0 or target_id == defect_id:
                    raise ValueError("请选择另一条有效主记录。")
                if source["record_state"] != "active":
                    raise ValueError("只有有效记录可以合并。")
                target = conn.execute("SELECT * FROM defects WHERE id = ?", (target_id,)).fetchone()
                if not target or target["record_state"] != "active":
                    raise ValueError("合并目标不存在或不是有效主记录。")
                conn.execute(
                    "UPDATE defects SET record_state='merged', merged_into_id=?, merge_reason=?, merged_by_user_id=?, merged_at=?, updated_at=? WHERE id=?",
                    (target_id, reason, user["id"], now, now, defect_id),
                )
                children = conn.execute(
                    "SELECT id FROM defects WHERE merged_into_id=? AND record_state='merged'",
                    (defect_id,),
                ).fetchall()
                for child in children:
                    conn.execute("UPDATE defects SET merged_into_id=?, updated_at=? WHERE id=?", (target_id, now, child["id"]))
                    add_defect_event(conn, child["id"], user["id"], "合并目标调整", "", "", f"主记录调整为 编号 {target_id}；{reason}")
                event_type = "软合并"
                reason = f"合并到 编号 {target_id}；{reason}"
            elif action == "unmerge":
                if source["record_state"] != "merged":
                    raise ValueError("只有已合并记录可以解除合并。")
                previous_target = int(source["merged_into_id"] or 0)
                conn.execute(
                    "UPDATE defects SET record_state='active', merged_into_id=NULL, merge_reason='', merged_by_user_id=NULL, merged_at=NULL, updated_at=? WHERE id=?",
                    (now, defect_id),
                )
                event_type = "解除合并"
                reason = f"原主记录 编号 {previous_target}；{reason}"
            else:
                raise ValueError("无效的数据治理操作。")
            after = conn.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
            add_defect_event(conn, defect_id, user["id"], event_type, source["normalized_status"], source["normalized_status"], reason)
            audit(conn, user["id"], f"disposition_{action}", "defect", defect_id, before=before, after=row_to_dict(after), detail=reason)
        response_json(self, {"item": row_to_dict(after)})

    def api_transition(self, defect_id: int, user: dict[str, Any]) -> None:
        """服务端统一校验状态流转；前端只能展示入口，不能绕过证据与复查规则。"""
        payload = load_json_body(self)
        action = str(payload.get("action") or "")
        note = str(payload.get("note") or "").strip()
        with db() as conn:
            row = conn.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
            if not row:
                raise AppError("缺失记录不存在。", HTTPStatus.NOT_FOUND)
            if row["record_state"] != "active":
                raise ValueError("作废或已合并记录不能执行状态流转。")
            before = row_to_dict(row)
            old_status = str(row["normalized_status"] or "新增")
            new_status = old_status
            updates: dict[str, Any] = {}
            event_metadata: dict[str, Any] = {}
            audit_detail = note
            evidence = rectification_evidence_for_defect(conn, row)
            if action == "start":
                if old_status not in {"新增", "整改中"}:
                    raise PermissionError("当前状态不能开始整改。")
                new_status = "整改中"
            elif action in {"submit_review", "prepare_review"}:
                if action == "submit_review" and old_status != "整改中":
                    raise PermissionError("当前状态不能提交复查。")
                if action == "prepare_review" and old_status not in {"新增", "整改中"}:
                    raise PermissionError("当前状态不能送复查。")
                if not evidence["can_submit_review"]:
                    raise ValueError("请先上传真实整改照片，或填写有效整改说明后再送复查。")
                new_status = "待复查"
                # 本机人工提交仍保留整改人与复查人分离；包商回传使用空提交人例外已在导入中处理。
                updates["submitted_by_user_id"] = user["id"]
                event_metadata = evidence_event_metadata(evidence, source="manual")
            elif action in {"approve", "reject"}:
                if old_status != "待复查":
                    raise PermissionError("当前状态不能执行复查。")
                # 单机版常由同一工程师录入包商回传资料并现场复查；允许同账号完成复查，
                # 但审核人、账号、时间和关闭方式仍写入事件与审计，不会自动结案。
                if action == "reject" and not note:
                    raise ValueError("驳回复查必须填写原因。")
                if action == "approve":
                    if not evidence["can_submit_review"]:
                        raise ValueError("当前记录缺少有效整改证据，请补充资料或驳回整改。")
                new_status = "已关闭" if action == "approve" else "整改中"
                updates.update({"reviewer_user_id": user["id"], "reviewed_at": now_iso(), "review_note": note})
                event_metadata = evidence_event_metadata(evidence, source="review")
                if action == "approve":
                    event_metadata["closure_method"] = "复查通过"
            elif action == "close_without_photo":
                # 受控例外结案不伪装成复查通过，结案率仍只认 approve 事件。
                if old_status not in {"新增", "整改中"}:
                    raise PermissionError("当前状态不能执行无照片例外结案。")
                reason_category = str(payload.get("reason_category") or "").strip()
                if reason_category not in NO_PHOTO_CLOSURE_REASONS:
                    raise ValueError("请选择有效的无照片结案原因。")
                if not 5 <= len(note) <= 500:
                    raise ValueError("结案依据须填写5—500字。")
                if evidence["valid_rectification_photo_count"]:
                    raise ValueError("该记录已有整改照片，请使用正常提交复查流程。")
                new_status = "已关闭"
                role_label = {"admin": "管理员", "engineer": "工程师"}.get(user["role"], user["role"])
                audit_detail = (
                    f"无照片例外结案；操作人：{user['display_name']}（账号：{user['username']}）；"
                    f"角色：{role_label}；状态：{old_status} → 已关闭；"
                    f"原因分类：{reason_category}；结案依据：{note}"
                )
                updates.update({
                    "submitted_by_user_id": None,
                    "reviewer_user_id": user["id"],
                    "reviewed_at": now_iso(),
                    "review_note": f"无照片例外结案（{reason_category}）：{note}",
                })
                event_metadata = {"closure_method": "无照片例外结案", "reason_category": reason_category}
            elif action == "force_close":
                if user["role"] != "admin" or not note:
                    raise PermissionError("只有管理员填写原因后可以强制关闭。")
                # 页面不显示已关闭记录的强制关闭；服务端也必须拒绝直接接口绕过，避免重复销项事件。
                if old_status == "已关闭":
                    raise ValueError("记录已关闭；如需继续处理，请填写原因后重新打开。")
                new_status = "已关闭"
                updates.update({"reviewer_user_id": user["id"], "reviewed_at": now_iso(), "review_note": note})
                event_metadata["closure_method"] = "管理员强制关闭"
            elif action == "reopen":
                if user["role"] != "admin":
                    raise PermissionError("只有管理员可以重新打开已关闭记录。")
                if old_status != "已关闭":
                    raise ValueError("只有已关闭记录可以重新打开。")
                if not note:
                    raise ValueError("重新打开必须填写原因。")
                new_status = "整改中"
                updates.update({"submitted_by_user_id": None, "reviewer_user_id": None, "reviewed_at": None, "review_note": ""})
            else:
                raise ValueError("无效的状态操作。")
            updates["normalized_status"] = new_status
            updates["updated_at"] = now_iso()
            conn.execute(f"UPDATE defects SET {', '.join(f'{key} = ?' for key in updates)} WHERE id = ?", [*updates.values(), defect_id])
            event_type = {"close_without_photo": "无照片例外结案", "prepare_review": "提交复查"}.get(action, action)
            add_defect_event(conn, defect_id, user["id"], event_type, old_status, new_status, note or evidence["evidence_summary"], metadata=event_metadata)
            after = conn.execute("SELECT * FROM defects WHERE id = ?", (defect_id,)).fetchone()
            audit(conn, user["id"], "transition", "defect", defect_id, before=before, after=row_to_dict(after), detail=audit_detail or evidence["evidence_summary"])
        response_json(self, {"item": row_to_dict(after)})

    def api_upload_attachment(self, defect_id: int, user: dict[str, Any]) -> None:
        with db() as check_conn:
            check = check_conn.execute("SELECT record_state FROM defects WHERE id = ?", (defect_id,)).fetchone()
            if not check:
                raise AppError("缺失记录不存在。", HTTPStatus.NOT_FOUND)
            if check["record_state"] != "active":
                raise ValueError("作废或已合并记录不能上传照片。")
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_QUICK_ENTRY_BYTES:
            raise AppError("照片请求为空或超过限制。", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            raise ValueError("请使用 multipart/form-data 上传照片。")
        form = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ={"REQUEST_METHOD": "POST", "CONTENT_TYPE": content_type})
        file_items: list[Any] = []
        for field_name in ("files", "file"):
            if field_name not in form:
                continue
            items = form[field_name]
            items = items if isinstance(items, list) else [items]
            file_items.extend(item for item in items if getattr(item, "filename", ""))
        photo_type = str(form.getfirst("photo_type", "整改照片"))
        if photo_type not in {"缺失照片", "整改照片"}:
            raise ValueError("照片类型无效；请上传缺失照片或整改照片。")
        if not file_items:
            raise ValueError("缺少照片。")
        if len(file_items) > MAX_QUICK_PHOTOS:
            raise ValueError(f"一次最多上传 {MAX_QUICK_PHOTOS} 张照片。")
        with db() as conn:
            defect = conn.execute(
                "SELECT normalized_status FROM defects WHERE id = ?",
                (defect_id,),
            ).fetchone()
            if not defect:
                raise AppError("缺失记录不存在。", HTTPStatus.NOT_FOUND)
            if defect["normalized_status"] == "已关闭":
                raise ValueError("已关闭记录不能上传照片，请先重新打开。")
            if user["role"] == "engineer" and defect["normalized_status"] not in {"新增", "整改中"}:
                raise PermissionError("待复查记录由工程师核对现有资料后直接审核，不再上传复查照片。")
        saved_files: list[tuple[Path, Any, int, str]] = []
        try:
            for file_item in file_items:
                output, size, digest = save_uploaded_photo(file_item, defect_id, photo_type)
                saved_files.append((output, file_item, size, digest))
            attachment_ids: list[int] = []
            with db() as conn:
                for output, file_item, size, digest in saved_files:
                    cursor = conn.execute(
                        """
                        INSERT INTO attachments(
                            defect_id, photo_type, source_ref, file_path, original_name,
                            uploaded_by_user_id, size_bytes, sha256
                        ) VALUES (?, ?, '网页上传', ?, ?, ?, ?, ?)
                        """,
                        (defect_id, photo_type, stored_data_path(output), safe_filename(Path(file_item.filename).name), user["id"], size, digest),
                    )
                    attachment_id = int(cursor.lastrowid)
                    attachment_ids.append(attachment_id)
                    audit(conn, user["id"], "upload", "attachment", attachment_id, after={"defect_id": defect_id, "photo_type": photo_type, "size": size})
                add_defect_event(conn, defect_id, user["id"], "上传照片", "", "", f"{photo_type} {len(saved_files)}张")
        except Exception:
            for output, _, _, _ in saved_files:
                output.unlink(missing_ok=True)
            raise
        response_json(self, {"ids": attachment_ids, "count": len(attachment_ids)}, HTTPStatus.CREATED)

    def api_delete_attachment(self, attachment_id: int, user: dict[str, Any]) -> None:
        with db() as conn:
            row = conn.execute(
                """
                SELECT a.*, d.normalized_status
                FROM attachments a JOIN defects d ON d.id = a.defect_id
                WHERE a.id = ?
                """,
                (attachment_id,),
            ).fetchone()
            if not row:
                raise AppError("附件不存在。", HTTPStatus.NOT_FOUND)
            if row["normalized_status"] == "已关闭":
                raise ValueError("已关闭记录的照片不能删除，请先重新打开。")
            if user["role"] != "admin":
                if row["uploaded_by_user_id"] != user["id"] or row["normalized_status"] not in {"新增", "整改中"}:
                    raise PermissionError("只能删除自己上传且尚未提交复查的照片。")
            before = row_to_dict(row)
            conn.execute("DELETE FROM attachments WHERE id = ?", (attachment_id,))
            add_defect_event(conn, int(row["defect_id"]), user["id"], "删除照片", row["normalized_status"], row["normalized_status"], row["photo_type"])
            audit(conn, user["id"], "delete", "attachment", attachment_id, before=before, detail=f"删除 {row['photo_type']}")
        if row["file_path"]:
            path = try_resolve_stored_path(str(row["file_path"]))
            root = ATTACHMENT_DIR.resolve()
            if path is not None and root in path.parents and path.is_file():
                path.unlink(missing_ok=True)
        thumbnail_path(attachment_id).unlink(missing_ok=True)
        response_json(self, {"ok": True, "id": attachment_id})

    def api_attachment_content(self, attachment_id: int, user: sqlite3.Row) -> None:
        with db() as conn:
            row = conn.execute(
                """
                SELECT a.*, d.record_state
                FROM attachments a JOIN defects d ON d.id = a.defect_id
                WHERE a.id = ?
                """,
                (attachment_id,),
            ).fetchone()
        if not row or not row["file_path"]:
            raise AppError("附件不存在。", HTTPStatus.NOT_FOUND)
        if row["record_state"] != "active" and user["role"] != "admin":
            raise PermissionError("无权查看已归档或已删除记录的附件。")
        try:
            path = validated_attachment_path(row["file_path"])
        except ValueError:
            raise AppError("附件路径无效。", HTTPStatus.NOT_FOUND)
        content_type = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}.get(path.suffix.lower(), "application/octet-stream")
        response_inline_file(self, path, content_type, row["original_name"] or path.name)

    def api_attachment_thumbnail(self, attachment_id: int, user: sqlite3.Row) -> None:
        with db() as conn:
            row = conn.execute(
                """
                SELECT a.file_path, d.record_state
                FROM attachments a JOIN defects d ON d.id = a.defect_id
                WHERE a.id = ?
                """,
                (attachment_id,),
            ).fetchone()
        if not row or not row["file_path"]:
            raise AppError("附件不存在。", HTTPStatus.NOT_FOUND)
        if row["record_state"] != "active" and user["role"] != "admin":
            raise PermissionError("无权查看已归档或已删除记录的附件。")
        try:
            source = validated_attachment_path(row["file_path"])
            output = ensure_thumbnail(attachment_id, source)
        except ValueError:
            raise AppError("附件路径无效。", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            write_runtime_log(
                "thumbnail-error.log",
                f"附件 {attachment_id} 缩略图生成失败：{exc}",
            )
            raise AppError("缩略图生成失败。", HTTPStatus.UNPROCESSABLE_ENTITY)
        data = output.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=86400")
        self.end_headers()
        self.wfile.write(data)

    def api_stats(self, query: dict[str, list[str]], user: sqlite3.Row) -> None:
        """返回厂建阶段总览；结案只认系统内复查通过且当前已关闭的记录。"""
        filters = parse_filters(query)
        requested_scope = str(query.get("dashboard_scope", ["all"])[0] or "all").strip()
        filters, scope_info = apply_dashboard_scope(filters, requested_scope)
        if user["role"] != "admin":
            filters["record_state"] = "active"
        sql_tail, params = build_query(filters, include_order=False)
        requested_window = str(query.get("trend_window", ["auto"])[0] or "auto").strip()
        requested_granularity = str(query.get("trend_granularity", ["auto"])[0] or "auto").strip()

        with db() as conn:
            source_rows = conn.execute(
                """
                SELECT d.id, d.inspection_date, d.created_at, d.due_date,
                       d.normalized_status, d.defect_level, d.building, d.floor,
                       d.position, d.system_name, d.description, d.contractor_name, d.responsible_user_id,
                       d.defect_theme_id, d.theme_source, t.name AS defect_theme_name,
                       p.name AS package_type_name,
                       (SELECT display_name FROM users WHERE id = d.responsible_user_id) AS responsible_name
                """
                + sql_tail,
                params,
            ).fetchall()
            rows = [row_to_dict(row) or {} for row in source_rows]
            themes = get_defect_themes()
            for row in rows:
                row["theme"] = effective_theme_for_row(row, themes)
                row["theme_name"] = row["theme"]["name"]
            row_ids = {int(row["id"]) for row in rows}

            # 事件表是闭环指标的唯一证据；导入文件中的“已关闭”文字不能代替复查记录。
            event_rows = conn.execute(
                """
                SELECT defect_id, event_type, from_status, to_status, created_at
                FROM defect_events
                ORDER BY id
                """
            ).fetchall()
            submitted_dates: dict[int, date] = {}
            approved_dates_all: dict[int, date] = {}
            for event in event_rows:
                defect_id = int(event["defect_id"])
                if defect_id not in row_ids:
                    continue
                event_type = str(event["event_type"] or "")
                event_day = dashboard_date(event["created_at"])
                if event_type in {"submit_review", "prepare_review", "提交复查", "包商回传提交复查", "历史资料送复查"} and event_day is not None:
                    previous = submitted_dates.get(defect_id)
                    if previous is None or event_day < previous:
                        submitted_dates[defect_id] = event_day
                elif event_type in {"approve", "复查通过"} and event_day is not None:
                    # 只保留最后一次有效关闭证据；后续重新打开或强制关闭会撤销这项证据。
                    approved_dates_all[defect_id] = event_day
                elif event_type in {"force_close", "reopen", "强制关闭", "重新打开"}:
                    approved_dates_all.pop(defect_id, None)

            status_closed_ids = {
                int(row["id"]) for row in rows if row["normalized_status"] == "已关闭"
            }
            approved_dates = {
                defect_id: closed_day
                for defect_id, closed_day in approved_dates_all.items()
                if defect_id in status_closed_ids
            }
            today = date.today()

            def is_overdue(row: dict[str, Any]) -> bool:
                due = dashboard_date(row.get("due_date"))
                return bool(
                    due
                    and due < today
                    and row.get("normalized_status") != "已关闭"
                )

            total = len(rows)
            completed = len(status_closed_ids)
            verified_closed = len(approved_dates)
            review = sum(row["normalized_status"] == "待复查" for row in rows)
            open_count = sum(row["normalized_status"] != "已关闭" for row in rows)
            overdue_rows = [row for row in rows if is_overdue(row)]
            overdue = len(overdue_rows)
            a_open = sum(
                str(row.get("defect_level") or "").upper() == "A"
                and row["normalized_status"] != "已关闭"
                for row in rows
            )
            submitted_count = len(submitted_dates)
            on_time_eligible = [
                row for row in rows
                if int(row["id"]) in submitted_dates and dashboard_date(row.get("due_date"))
            ]
            on_time_count = sum(
                submitted_dates[int(row["id"])] <= dashboard_date(row.get("due_date"))
                for row in on_time_eligible
            )

            def group_by(column: str, alias: str = "label") -> list[dict[str, Any]]:
                grouped = conn.execute(
                    f"SELECT COALESCE(NULLIF({column}, ''), '未填写') AS {alias}, COUNT(*) AS count {sql_tail} GROUP BY COALESCE(NULLIF({column}, ''), '未填写') ORDER BY count DESC, {alias} LIMIT 12",
                    params,
                ).fetchall()
                return [row_to_dict(row) for row in grouped]

            def operational_group(key: str) -> list[dict[str, Any]]:
                grouped: dict[str, dict[str, Any]] = {}
                for row in rows:
                    if row["normalized_status"] == "已关闭":
                        continue
                    label = str(row.get(key) or "").strip() or "未填写"
                    item = grouped.setdefault(label, {"label": label, "open": 0, "overdue": 0})
                    item["open"] += 1
                    if is_overdue(row):
                        item["overdue"] += 1
                return sorted(
                    grouped.values(),
                    key=lambda item: (-item["open"], -item["overdue"], item["label"]),
                )[:8]

            def ranked_distribution(key: str, filter_key: str) -> list[dict[str, Any]]:
                counts = Counter(str(row.get(key) or "").strip() or "未填写" for row in rows)
                ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
                visible = ranked[:10]
                result = [
                    {
                        "label": label,
                        "count": count,
                        "share": round(count / total * 100, 1) if total else 0,
                        "filter_key": filter_key,
                        "filter_value": "" if label == "未填写" else label,
                    }
                    for label, count in visible
                ]
                remaining = sum(count for _, count in ranked[10:])
                if remaining:
                    result.append({"label": "其他", "count": remaining, "share": round(remaining / total * 100, 1), "filter_key": "", "filter_value": ""})
                return result

            def theme_distribution() -> list[dict[str, Any]]:
                counts: Counter[tuple[str, int | None]] = Counter(
                    (str(row["theme"].get("name") or "未归类"), row["theme"].get("id"))
                    for row in rows
                )
                ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0][0]))
                result: list[dict[str, Any]] = []
                for (label, theme_id), count in ranked[:10]:
                    result.append({
                        "label": label,
                        "count": count,
                        "share": round(count / total * 100, 1) if total else 0,
                        "filter_key": "theme_id" if theme_id else "",
                        "filter_value": str(theme_id or ""),
                    })
                remaining = sum(count for _, count in ranked[10:])
                if remaining:
                    result.append({"label": "其他", "count": remaining, "share": round(remaining / total * 100, 1), "filter_key": "", "filter_value": ""})
                return result

            def priority_item(row: dict[str, Any]) -> dict[str, Any] | None:
                if row["normalized_status"] == "已关闭":
                    return None
                level_a = str(row.get("defect_level") or "").upper() == "A"
                overdue_item = is_overdue(row)
                due = dashboard_date(row.get("due_date"))
                due_soon = bool(due and today <= due <= today + timedelta(days=7))
                missing_assignment = not row.get("responsible_user_id") or not due
                if level_a and overdue_item:
                    rank, reason = 0, "A级逾期"
                elif overdue_item:
                    rank, reason = 1, "已逾期"
                elif level_a:
                    rank, reason = 2, "A级未关闭"
                elif due_soon:
                    rank, reason = 3, "7日内到期"
                elif row["normalized_status"] == "待复查":
                    rank, reason = 4, "待复查"
                elif missing_assignment:
                    rank, reason = 5, "待补责任信息"
                else:
                    return None
                return {
                    "id": int(row["id"]),
                    "rank": rank,
                    "reason": reason,
                    "status": row["normalized_status"],
                    "level": row.get("defect_level") or "",
                    "building": row.get("building") or "",
                    "floor": row.get("floor") or "",
                    "position": row.get("position") or "",
                    "system_name": row.get("system_name") or "",
                    "description": row.get("description") or "",
                    "responsible_name": row.get("responsible_name") or "",
                    "due_date": row.get("due_date") or "",
                }

            priority_items = [
                item for row in rows
                if (item := priority_item(row)) is not None
            ]
            priority_items.sort(
                key=lambda item: (
                    item["rank"],
                    dashboard_date(item["due_date"]) or date.max,
                    item["id"],
                )
            )
            trend = build_dashboard_trend(rows, event_rows, requested_window, requested_granularity)
            insights = build_local_insights(rows, trend, today=today, scope=scope_info["key"])
            management_summary = build_management_summary(
                rows, trend, insights, today=today, scope_label=str(scope_info["label"])
            )
            engineering_support = build_local_engineering_support(rows)

            payload = {
                # 保留旧字段，避免既有页面或导出脚本因接口扩展而失效。
                "total": total,
                "completed": completed,
                "open": open_count,
                "review": review,
                "overdue": overdue,
                "completion_rate": round(completed / total * 100, 1) if total else 0,
                "by_status": group_by("d.normalized_status"),
                "by_level": group_by("d.defect_level"),
                "by_package": group_by("p.name"),
                "by_building": group_by("d.building"),
                "by_floor": group_by("d.floor"),
                "by_system": group_by("d.system_name"),
                # 0.4.3 厂建阶段工作台。
                "scope": {**scope_info, "record_count": total},
                "a_open": a_open,
                "verified_closed": verified_closed,
                "unverified_closed": max(0, completed - verified_closed),
                "submitted": submitted_count,
                "submission_rate": round(submitted_count / total * 100, 1) if total else 0,
                "closure_rate": round(verified_closed / total * 100, 1) if total else 0,
                "on_time_submitted": on_time_count,
                "on_time_eligible": len(on_time_eligible),
                "on_time_rate": round(on_time_count / len(on_time_eligible) * 100, 1) if on_time_eligible else 0,
                "overdue_rate": round(overdue / open_count * 100, 1) if open_count else 0,
                "trend": trend,
                "management_summary": management_summary,
                "engineering_support": engineering_support,
                "insights": insights,
                "insight_mode": f"{scope_info['label']} · 本地规则分析依据；仅生成可解释建议，不写入台账或自动结案。",
                "contractor_distribution": ranked_distribution("contractor_name", "contractor_name"),
                "system_distribution": ranked_distribution("system_name", "system_name"),
                "theme_distribution": theme_distribution(),
                "theme_quality": {
                    "confirmed": sum(row["theme"].get("confidence") == "confirmed" for row in rows),
                    "suggested": sum(row["theme"].get("source") == "rule_suggestion" for row in rows),
                    "unclassified": sum(row["theme"].get("source") == "unclassified" for row in rows),
                    "rule_version": THEME_RULE_VERSION,
                },
                "keywords": dashboard_keywords(rows),
                "by_building_operational": operational_group("building"),
                "by_system_operational": operational_group("system_name"),
                "priority_items": priority_items[:10],
                "definitions": {
                    "submission_rate": "存在提交复查记录的缺失数 ÷ 有效缺失总数",
                    "closure_rate": "复查通过且当前已关闭的缺失数 ÷ 有效缺失总数",
                    "on_time_rate": "首次提交复查不晚于计划完成日期的缺失数 ÷ 有计划日期且已提交复查的缺失数",
                    "overdue_rate": "超过计划完成日期且未关闭的缺失数 ÷ 未关闭缺失数",
                },
            }
        response_json(self, payload)

    def api_summary(self, query: dict[str, list[str]], user: sqlite3.Row) -> None:
        filters = parse_filters(query)
        if user["role"] != "admin":
            filters["record_state"] = "active"
        dimensions = parse_summary_dimensions(query)
        sql_tail, params = build_query(filters, include_order=False)
        select_parts, group_parts = [], []
        for index, key in enumerate(dimensions, start=1):
            expr = SUMMARY_DIMENSIONS[key]["expr"]
            select_parts.append(f"COALESCE(NULLIF({expr}, ''), '未填写') AS dim{index}")
            group_parts.append(f"COALESCE(NULLIF({expr}, ''), '未填写')")
        select_sql, group_sql = ", ".join(select_parts), ", ".join(group_parts)
        with db() as conn:
            rows = conn.execute(
                f"SELECT {select_sql}, COUNT(*) AS count {sql_tail} GROUP BY {group_sql} ORDER BY count DESC, {group_sql} LIMIT 200",
                params,
            ).fetchall()
        response_json(
            self,
            {
                "dimensions": [{"key": key, "label": SUMMARY_DIMENSIONS[key]["label"]} for key in dimensions],
                "rows": [{"labels": [row[f'dim{index}'] for index in range(1, len(dimensions) + 1)], "count": row["count"]} for row in rows],
            },
        )

    def api_batches(self) -> None:
        with db() as conn:
            rows = conn.execute(
                """
                SELECT b.*, p.name AS package_type_name,
                       (SELECT display_name FROM users WHERE id = b.imported_by_user_id) AS imported_by_name
                FROM import_batches b LEFT JOIN package_types p ON p.id = b.package_type_id
                ORDER BY b.id DESC LIMIT 30
                """
            ).fetchall()
        response_json(self, {"items": [row_to_dict(row) for row in rows]})

    def api_import_baselines(self) -> None:
        """列出可用于包商回传比对的下发批次。"""
        with db() as conn:
            rows = conn.execute(
                """
                SELECT b.id, b.file_name, b.contractor_name, b.imported_at, b.success_rows,
                       b.package_type_id, p.name AS package_type_name
                FROM import_batches b
                LEFT JOIN package_types p ON p.id=b.package_type_id
                WHERE b.import_mode='baseline'
                ORDER BY b.id DESC
                LIMIT 200
                """
            ).fetchall()
        response_json(self, {"items": [row_to_dict(row) for row in rows]})
    def api_audit_logs(self, query: dict[str, list[str]]) -> None:
        limit = min(500, max(20, int(query.get("limit", ["100"])[0] or "100")))
        with db() as conn:
            rows = conn.execute(
                """
                SELECT a.*, u.display_name AS user_name, u.username, u.role AS user_role
                FROM audit_logs a LEFT JOIN users u ON u.id = a.user_id
                ORDER BY a.id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        response_json(self, {"items": [row_to_dict(row) for row in rows]})

    def api_backups(self) -> None:
        items = []
        for path in sorted(BACKUP_DIR.glob("*.zip"), key=lambda item: item.stat().st_mtime, reverse=True):
            items.append({"name": path.name, "size": path.stat().st_size, "modified_at": datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")})
        response_json(self, {"items": items})

    def api_system_tools(self) -> None:
        backups = sorted(
            BACKUP_DIR.glob("*.zip"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        with db() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM defects").fetchone()[0])
            photos = int(conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0])
        thumbnail_files = list(THUMBNAIL_DIR.glob("*.jpg")) if THUMBNAIL_DIR.exists() else []
        latest = backups[0] if backups else None
        response_json(
            self,
            {
                "version": APP_VERSION,
                "author": APP_AUTHOR,
                "ai_collaborator": APP_AI_COLLABORATOR,
                "program_directory": str(APP_DIR),
                "program_location": storage_location_info(APP_DIR),
                "data_location": storage_location_info(DATA_DIR),
                "data_location_binding": data_location_binding_status(),
                "database_path": str(DB_PATH),
                "data_directory": str(DATA_DIR),
                "backup_directory": str(BACKUP_DIR),
                "listen_address": f"127.0.0.1:{self.server.server_port}",
                "latest_backup_at": (
                    datetime.fromtimestamp(latest.stat().st_mtime).astimezone().isoformat(timespec="seconds")
                    if latest
                    else ""
                ),
                "latest_backup_name": latest.name if latest else "",
                "defect_count": total,
                "photo_count": photos,
                "thumbnail_count": len(thumbnail_files),
                "thumbnail_bytes": sum(path.stat().st_size for path in thumbnail_files),
                "diagnostics": collect_runtime_diagnostics(),
            },
        )

    def api_open_system_directory(self, path: Path, target: str, user: dict[str, Any]) -> None:
        path.mkdir(parents=True, exist_ok=True)
        if os.name != "nt" or not hasattr(os, "startfile"):
            raise AppError("当前系统不支持直接打开文件夹。", HTTPStatus.NOT_IMPLEMENTED)
        os.startfile(str(path))  # type: ignore[attr-defined]
        with db() as conn:
            audit(conn, user["id"], "open_directory", "system_tool", target, detail=str(path))
        response_json(self, {"ok": True, "path": str(path)})

    def api_create_migration_package(self, user: dict[str, Any]) -> None:
        with maintenance_scope(), BACKUP_LOCK:
            output = create_backup(DB_PATH, ATTACHMENT_DIR, BACKUP_DIR, prefix="migration", application_version=APP_VERSION)
            verify_backup(output)
        with db() as conn:
            audit(
                conn,
                user["id"],
                "create_migration",
                "backup",
                output.name,
                after={"size": output.stat().st_size},
                detail="数据库与照片迁移包",
            )
        response_json(
            self,
            {
                "name": output.name,
                "size": output.stat().st_size,
                "download_url": f"/api/backups/{quote(output.name)}/download",
            },
            HTTPStatus.CREATED,
        )

    def api_database_maintenance(self, user: dict[str, Any]) -> None:
        with maintenance_scope(), BACKUP_LOCK:
            result = database_maintenance(analyze=True)
        with db() as conn:
            audit(
                conn,
                user["id"],
                "database_maintenance",
                "system_tool",
                after=result,
            )
        response_json(self, result)

    def api_repair_storage(self, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        if payload.get("confirmation") != "确认修复":
            raise ValueError("请输入“确认修复”后再执行。")
        with maintenance_scope(), BACKUP_LOCK:
            result = repair_local_storage(user["id"])
        response_json(self, result)

    def api_migration_preview(self, user: dict[str, Any]) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_MIGRATION_BYTES + 1024 * 1024:
            raise AppError("迁移包为空或超过 1 GB 限制。", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            raise ValueError("请使用 multipart/form-data 上传迁移包。")
        form = cgi.FieldStorage(
            fp=self.rfile,
            headers=self.headers,
            environ={"REQUEST_METHOD": "POST", "CONTENT_TYPE": content_type},
        )
        file_item = form["file"] if "file" in form else None
        if file_item is None or not getattr(file_item, "filename", ""):
            raise ValueError("缺少迁移包文件。")
        original_name = safe_filename(Path(file_item.filename).name)
        if Path(original_name).suffix.lower() != ".zip":
            raise ValueError("迁移包必须是 ZIP 文件。")
        token = uuid.uuid4().hex
        staged = STAGING_DIR / f"migration-{token}.zip"
        meta_path = STAGING_DIR / f"migration-{token}.json"
        try:
            with staged.open("wb") as output:
                shutil.copyfileobj(file_item.file, output)
            if staged.stat().st_size <= 0 or staged.stat().st_size > MAX_MIGRATION_BYTES:
                raise ValueError("迁移包为空或超过 1 GB 限制。")
            package_sha256 = sha256_file(staged)
            manifest = verify_backup(staged)
            snapshot = STAGING_DIR / f"migration-{token}.db"
            try:
                with zipfile.ZipFile(staged) as archive, archive.open("data/missing_summary.db") as source, snapshot.open("wb") as output:
                    shutil.copyfileobj(source, output)
                source_conn = sqlite3.connect(snapshot)
                try:
                    tables = {
                        str(row[0])
                        for row in source_conn.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }
                    defect_count = int(source_conn.execute("SELECT COUNT(*) FROM defects").fetchone()[0])
                    user_count = int(source_conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
                    source_schema_version = int(
                        source_conn.execute(
                            "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
                        ).fetchone()[0]
                    ) if "schema_migrations" in tables else 0
                    attachment_record_count = int(
                        source_conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0]
                    ) if "attachments" in tables else 0
                finally:
                    source_conn.close()
            finally:
                snapshot.unlink(missing_ok=True)
            if source_schema_version > SCHEMA_VERSION:
                raise ValueError(
                    f"迁移包数据库结构版本为 {source_schema_version}，高于当前软件支持的 {SCHEMA_VERSION}。请先升级软件。"
                )
            photo_file_count = sum(
                1
                for name in manifest.get("files", {})
                if str(name).startswith("data/attachments/")
            )
            source_app_version = str(manifest.get("application_version") or "")
            warnings: list[str] = []
            if manifest.get("format") == 1:
                warnings.append("这是旧版迁移包，恢复前已执行兼容性校验。")
            if source_schema_version < SCHEMA_VERSION:
                warnings.append(
                    f"恢复时会将数据库结构从版本 {source_schema_version} 升级到 {SCHEMA_VERSION}。"
                )
            if attachment_record_count > photo_file_count:
                warnings.append(
                    f"数据库包含 {attachment_record_count} 条照片记录，包内有 {photo_file_count} 个实际照片文件。"
                )
            expires_at = expires_iso(MIGRATION_PREVIEW_HOURS)
            meta_path.write_text(
                json.dumps(
                    {
                        "path": str(staged),
                        "original_name": original_name,
                        "previewed_by_user_id": user["id"],
                        "previewed_at": now_iso(),
                        "expires_at": expires_at,
                        "package_sha256": package_sha256,
                        "backup_id": manifest.get("backup_id", ""),
                        "source_schema_version": source_schema_version,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            staged.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            raise
        response_json(
            self,
            {
                "preview_token": token,
                "file_name": original_name,
                "file_size": staged.stat().st_size,
                "created_at": manifest.get("created_at", ""),
                "expires_at": expires_at,
                "file_count": len(manifest.get("files", {})),
                "defect_count": defect_count,
                "user_count": user_count,
                "photo_count": photo_file_count,
                "source_app_version": source_app_version,
                "source_schema_version": source_schema_version,
                "target_schema_version": SCHEMA_VERSION,
                "package_sha256": package_sha256,
                "warnings": warnings,
            },
        )
    def api_migration_restore(self, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        token = safe_filename(str(payload.get("preview_token") or ""))
        if not re.fullmatch(r"[a-f0-9]{32}", token):
            raise ValueError("迁移预览令牌无效。")
        if payload.get("confirmation") != "确认恢复":
            raise ValueError("请输入“确认恢复”后再执行。")
        meta_path = STAGING_DIR / f"migration-{token}.json"
        if not meta_path.is_file():
            raise ValueError("迁移预览已失效，请重新上传。")
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("迁移预览记录损坏，请重新上传。") from exc
        if meta.get("previewed_by_user_id") != user["id"]:
            raise PermissionError("该迁移预览不属于当前用户。")
        staged = Path(meta.get("path") or "").resolve()
        if STAGING_DIR.resolve() not in staged.parents or not staged.is_file():
            raise ValueError("迁移包路径无效。")
        try:
            expires_at = datetime.fromisoformat(str(meta.get("expires_at") or ""))
        except ValueError as exc:
            raise ValueError("迁移预览缺少有效期，请重新上传。") from exc
        if expires_at <= datetime.now().astimezone():
            staged.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            raise ValueError("迁移预览已超过两小时，请重新上传并校验。")
        expected_hash = str(meta.get("package_sha256") or "")
        current_hash = sha256_file(staged)
        if len(expected_hash) != 64 or not secrets.compare_digest(expected_hash, current_hash):
            raise ValueError("迁移包在预览后发生变化，已阻止恢复。请重新上传。")
        with maintenance_scope(), BACKUP_LOCK:
            # 先验证待恢复包，再生成安全备份，避免无效上传产生多余备份。
            manifest = verify_backup(staged)
            database = manifest.get("database") if isinstance(manifest.get("database"), dict) else {}
            source_schema_version = int(
                database.get("schema_version", meta.get("source_schema_version", 0))
            )
            if source_schema_version > SCHEMA_VERSION:
                raise ValueError("迁移包数据库结构高于当前软件版本，已阻止恢复。")
            safety = create_backup(
                DB_PATH,
                ATTACHMENT_DIR,
                BACKUP_DIR,
                prefix="pre-migration",
                application_version=APP_VERSION,
            )

            def finalize_restore() -> None:
                # 数据替换后、删除回滚副本前完成结构升级和会话清理；任一步失败都会恢复原台账。
                with db() as conn:
                    migrate(conn)
                normalize_attachment_paths()
                with db() as conn:
                    conn.execute("DELETE FROM sessions")
                    conn.execute("DELETE FROM guest_sessions")
                    audit(
                        conn,
                        None,
                        "restore_migration",
                        "backup",
                        meta.get("original_name", staged.name),
                        detail=f"恢复前安全备份：{safety.name}；迁移包SHA-256：{current_hash}",
                    )

            restore_backup(
                staged,
                DB_PATH,
                ATTACHMENT_DIR,
                post_install=finalize_restore,
            )
            shutil.rmtree(THUMBNAIL_DIR, ignore_errors=True)
            THUMBNAIL_DIR.mkdir(parents=True, exist_ok=True)
        staged.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        response_json(
            self,
            {
                "ok": True,
                "restart_required": True,
                "safety_backup": safety.name,
                "package_sha256": current_hash,
            },
            headers={"Set-Cookie": clear_session_cookie_header()},
        )

    def api_create_backup(self, user: dict[str, Any]) -> None:
        with maintenance_scope(), BACKUP_LOCK:
            output = create_backup(DB_PATH, ATTACHMENT_DIR, BACKUP_DIR, prefix="manual", application_version=APP_VERSION)
            verify_backup(output)
        with db() as conn:
            audit(conn, user["id"], "create", "backup", output.name, after={"size": output.stat().st_size})
        response_json(self, {"name": output.name, "size": output.stat().st_size}, HTTPStatus.CREATED)

    def _safe_backup_path(self, name: str) -> Path:
        if safe_filename(name) != name or not name.endswith(".zip"):
            raise ValueError("备份文件名无效。")
        path = (BACKUP_DIR / name).resolve()
        if BACKUP_DIR.resolve() not in path.parents or not path.is_file():
            raise AppError("备份不存在。", HTTPStatus.NOT_FOUND)
        return path

    def api_backup_download(self, name: str) -> None:
        path = self._safe_backup_path(name)
        response_file(self, path, "application/zip", path.name)

    def api_restore_backup(self, name: str, user: dict[str, Any]) -> None:
        payload = load_json_body(self)
        if payload.get("confirmation") != "恢复备份":
            raise ValueError("恢复确认文字不正确。")
        path = self._safe_backup_path(name)
        with maintenance_scope(), BACKUP_LOCK:
            manifest = verify_backup(path)
            database = manifest.get("database") if isinstance(manifest.get("database"), dict) else {}
            if int(database.get("schema_version", 0)) > SCHEMA_VERSION:
                raise ValueError("备份数据库结构高于当前软件版本，已阻止恢复。")
            safety = create_backup(
                DB_PATH,
                ATTACHMENT_DIR,
                BACKUP_DIR,
                prefix="pre-restore",
                application_version=APP_VERSION,
            )

            def finalize_restore() -> None:
                # 普通备份和迁移包使用同一回滚窗口，避免结构升级失败后留下半恢复状态。
                with db() as conn:
                    migrate(conn)
                normalize_attachment_paths()
                with db() as conn:
                    conn.execute("DELETE FROM sessions")
                    conn.execute("DELETE FROM guest_sessions")
                    audit(
                        conn,
                        None,
                        "restore_backup",
                        "backup",
                        name,
                        detail=f"恢复前安全备份：{safety.name}",
                    )

            restore_backup(
                path,
                DB_PATH,
                ATTACHMENT_DIR,
                post_install=finalize_restore,
            )
            shutil.rmtree(THUMBNAIL_DIR, ignore_errors=True)
            THUMBNAIL_DIR.mkdir(parents=True, exist_ok=True)
        response_json(
            self,
            {"ok": True, "restart_required": True, "safety_backup": safety.name},
            headers={"Set-Cookie": clear_session_cookie_header()},
        )

def maybe_auto_backup() -> None:
    today = date.today().isoformat()
    if not any(path.name.startswith(f"auto-daily-{today}") for path in BACKUP_DIR.glob("auto-daily-*.zip")):
        output = create_backup(DB_PATH, ATTACHMENT_DIR, BACKUP_DIR, prefix="auto-daily", application_version=APP_VERSION)
        verify_backup(output)
    rotate_backups(BACKUP_DIR, "auto-daily", 7)
    if date.today().weekday() == 6:
        if not any(path.name.startswith(f"auto-weekly-{today}") for path in BACKUP_DIR.glob("auto-weekly-*.zip")):
            output = create_backup(DB_PATH, ATTACHMENT_DIR, BACKUP_DIR, prefix="auto-weekly", application_version=APP_VERSION)
            verify_backup(output)
        rotate_backups(BACKUP_DIR, "auto-weekly", 4)


def create_local_server(start_port: int, attempts: int = 11) -> tuple[ThreadingHTTPServer, int]:
    """优先使用固定端口；全部不可用时由 Windows 分配本机空闲端口。"""
    errors: list[str] = []
    for port in range(start_port, start_port + attempts):
        try:
            return ThreadingHTTPServer(("127.0.0.1", port), AppHandler), port
        except OSError as exc:
            errors.append(f"{port}: {exc}")
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        return server, int(server.server_port)
    except OSError as exc:
        errors.append(f"Windows自动分配: {exc}")
    raise RuntimeError(
        f"固定端口 {start_port}-{start_port + attempts - 1} 均无法使用，"
        "Windows也无法分配本机空闲端口。请关闭重复运行的软件；"
        f"仍失败时请将启动错误日志交给 IT。详细信息：{' | '.join(errors)}"
    )

def open_local_page(url: str) -> bool:
    """打开本机页面；没有可用浏览器时给出明确地址。"""
    try:
        opened = bool(webbrowser.open(url, new=2))
    except Exception:
        opened = False
    if not opened:
        message = f"软件已经启动，但未找到可用浏览器。\n请使用公司允许的浏览器打开：\n{url}"
        print(message)
        write_bootstrap_error(message)
        show_windows_message("消防缺失闭环台账", message)
    return opened


def show_browser_fallback_controller(url: str) -> None:
    """浏览器备用模式提供可见退出入口，避免窗口版进程长期隐藏运行。"""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return
    try:
        import ctypes

        message = (
            "桌面窗口不可用，软件已切换到外部浏览器备用模式。\n\n"
            f"本机地址：{url}\n\n"
            "使用期间请保持本提示窗口打开。使用结束后点击“确定”，软件将安全退出。"
        )
        ctypes.windll.user32.MessageBoxW(
            None,
            message,
            "消防缺失闭环台账 - 浏览器备用模式",
            0x40,
        )
    except Exception:
        pass

def desktop_ui_requested() -> bool:
    """默认使用桌面窗口；可通过环境变量明确切换到外部浏览器。"""
    mode = os.environ.get("UI_MODE", "desktop").strip().lower()
    return mode not in {"browser", "external", "0", "false"}


def run_desktop_window(url: str) -> bool:
    """使用WebView2显示本机页面；初始化失败时由调用方切换浏览器。"""
    try:
        import webview

        webview.settings["ALLOW_DOWNLOADS"] = True
        window = webview.create_window(
            f"消防缺失闭环台账 {APP_VERSION}",
            url,
            width=1360,
            height=860,
            min_size=(1024, 680),
            resizable=True,
            background_color="#F4F6F8",
            text_select=True,
            zoomable=True,
        )
        if window is None:
            raise RuntimeError("桌面窗口创建失败。")
        storage_path = RUNTIME_ROOT / "webview-profile"
        storage_path.mkdir(parents=True, exist_ok=True)
        webview.start(
            gui="edgechromium",
            debug=False,
            private_mode=False,
            storage_path=str(storage_path),
        )
        return True
    except Exception:
        write_runtime_log("desktop-ui-error.log", traceback.format_exc())
        return False

def main() -> None:
    if not acquire_single_instance():
        url = existing_instance_url()
        print(f"软件已经运行，将打开现有页面：{url}")
        if os.environ.get("NO_BROWSER") != "1":
            open_local_page(url)
        return
    server: ThreadingHTTPServer | None = None
    runtime_started = False
    data_lock_acquired = False
    try:
        validate_runtime_storage()
        validate_data_location_binding()
        ensure_dirs()
        if not acquire_data_lock():
            raise RuntimeError(
                "该台账正在被另一个软件进程使用。请先关闭其他云桌面或 Windows 会话中的软件。"
            )
        data_lock_acquired = True
        rotate_logs()
        if APP_DIR_IS_NETWORK:
            write_runtime_log(
                "startup.log",
                f"程序从共享盘启动，运行数据使用本地目录：{RUNTIME_ROOT}",
            )
        upgrade_backup = backup_before_schema_upgrade()
        if upgrade_backup:
            write_runtime_log("startup.log", f"数据库升级前备份：{upgrade_backup}")
        init_db()
        normalized_paths = normalize_attachment_paths()
        if normalized_paths:
            write_runtime_log("startup.log", f"已规范化 {normalized_paths} 条附件路径。")
        maintenance = database_maintenance()
        if not maintenance["ok"]:
            raise RuntimeError(f"数据库检查失败：{maintenance['quick_check']}")
        cleanup = cleanup_stale_temporary_files()
        if cleanup["staging_deleted"] or cleanup["thumbnail_temps_deleted"]:
            write_runtime_log("startup.log", f"启动临时清理：{cleanup}")
        try:
            maybe_auto_backup()
        except Exception as exc:
            write_runtime_log("backup-error.log", str(exc))
        try:
            start_port = int(os.environ.get("PORT", "8765"))
            if not 1024 <= start_port <= 65525:
                raise ValueError
        except ValueError as exc:
            raise ValueError("PORT 必须是 1024-65525 之间的整数。") from exc
        server, port = create_local_server(start_port)
        if port != start_port:
            message = f"端口 {start_port} 已占用，已自动改用 {port}。"
            print(message)
            write_runtime_log("startup.log", message)
        mark_runtime_started(port)
        runtime_started = True
        diagnostics = collect_runtime_diagnostics(update_marker=True)
        for check in diagnostics["checks"]:
            if check["status"] in {"error", "warning"}:
                write_runtime_log(
                    "startup.log",
                    f"{check['label']}：{check['detail']}",
                )
        url = f"http://127.0.0.1:{port}"
        print(f"缺失汇总查询软件已启动: {url}")
        print("按 Ctrl+C 停止服务。")
        if os.environ.get("NO_BROWSER") == "1":
            server.serve_forever()
        elif desktop_ui_requested():
            server_thread = threading.Thread(
                target=server.serve_forever,
                name="missing-summary-http",
                daemon=True,
            )
            server_thread.start()
            if run_desktop_window(url):
                server.shutdown()
                server_thread.join(timeout=5)
            else:
                message = "桌面窗口不可用，已切换到外部浏览器备用模式。"
                print(message)
                write_runtime_log("startup.log", message)
                open_local_page(url)
                show_browser_fallback_controller(url)
                if getattr(sys, "frozen", False) and os.name == "nt":
                    server.shutdown()
                    server_thread.join(timeout=5)
                else:
                    while server_thread.is_alive():
                        server_thread.join(timeout=0.5)
        else:
            server_thread = threading.Thread(
                target=server.serve_forever,
                name="missing-summary-http-browser",
                daemon=True,
            )
            server_thread.start()
            open_local_page(url)
            show_browser_fallback_controller(url)
            if getattr(sys, "frozen", False) and os.name == "nt":
                server.shutdown()
                server_thread.join(timeout=5)
            else:
                while server_thread.is_alive():
                    server_thread.join(timeout=0.5)
    except KeyboardInterrupt:
        print("\n服务已停止。")
    except Exception as exc:
        error_detail = traceback.format_exc()
        write_runtime_log("startup-error.log", error_detail)
        if not runtime_started:
            message = f"软件启动失败：{exc}"
            log_path = write_bootstrap_error(error_detail)
            if log_path:
                message += f"\n错误日志：{log_path}"
            show_windows_message("消防缺失闭环台账启动失败", message, error=True)
            raise SystemExit(message) from exc
        raise
    finally:
        if server is not None:
            server.server_close()
        if runtime_started:
            mark_runtime_stopped()
        if data_lock_acquired:
            release_data_lock()
        release_single_instance()


if __name__ == "__main__":
    main()

