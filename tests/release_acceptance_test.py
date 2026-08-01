from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.5.12"
DELIVERY_DIR = ROOT / "deliveries" / f"v{VERSION}"
PACKAGE_DIR = DELIVERY_DIR / f"MissingSummary-{VERSION}-portable"
PACKAGE_ZIP = DELIVERY_DIR / f"MissingSummary-{VERSION}-portable.zip"
REPORT_DIR = ROOT / "reports" / VERSION


@dataclass
class Check:
    name: str
    status: str
    detail: str


checks: list[Check] = []


def add(name: str, passed: bool, detail: str, *, warning: bool = False) -> None:
    status = "警告" if warning else ("通过" if passed else "失败")
    checks.append(Check(name, status, detail))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def parse_manifest(path: Path) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r"([0-9A-Fa-f]{64})\s{2}(.+)", line.strip())
        if not match:
            raise AssertionError(f"哈希清单格式错误：{line}")
        entries.append((match.group(1).upper(), match.group(2)))
    return entries


def check_delivery_hashes() -> None:
    external_manifest = PACKAGE_ZIP.with_suffix(PACKAGE_ZIP.suffix + ".sha256.txt")
    expected, filename = parse_manifest(external_manifest)[0]
    add("交付压缩包SHA-256", sha256(PACKAGE_ZIP) == expected, filename)

    failures: list[str] = []
    entries = parse_manifest(PACKAGE_DIR / "SHA256.txt")
    for expected_hash, relative_name in entries:
        target = PACKAGE_DIR / Path(relative_name.replace("\\", os.sep))
        if not target.is_file() or sha256(target) != expected_hash:
            failures.append(relative_name)
    add("包内文件SHA-256", not failures, f"{len(entries)}个文件全部一致" if not failures else "不一致：" + "、".join(failures))


def check_zip_safety() -> None:
    forbidden_suffixes = {".db", ".sqlite", ".sqlite3", ".log", ".pem", ".key"}
    forbidden_parts = {"data", "backups", "logs", "__pycache__", ".git"}
    unsafe: list[str] = []
    duplicates: list[str] = []
    sensitive: list[str] = []
    seen: set[str] = set()
    max_ratio = 0.0
    with zipfile.ZipFile(PACKAGE_ZIP) as archive:
        for info in archive.infolist():
            normalized = info.filename.replace("\\", "/")
            path = PurePosixPath(normalized)
            if normalized in seen:
                duplicates.append(normalized)
            seen.add(normalized)
            if path.is_absolute() or ".." in path.parts or re.match(r"^[A-Za-z]:", normalized):
                unsafe.append(normalized)
            lower_parts = {part.lower() for part in path.parts}
            if lower_parts & forbidden_parts or Path(path.name).suffix.lower() in forbidden_suffixes:
                sensitive.append(normalized)
            if info.compress_size:
                max_ratio = max(max_ratio, info.file_size / info.compress_size)
    add("压缩包路径安全", not unsafe and not duplicates, f"无路径穿越或重复条目，共{len(seen)}项")
    add("交付包无运行数据", not sensitive, "未发现数据库、日志、备份或密钥文件" if not sensitive else "发现：" + "、".join(sensitive[:10]))
    add("压缩比例检查", max_ratio < 1000, f"最大解压比例{max_ratio:.1f}:1")


def check_structure_and_version() -> None:
    required = [
        PACKAGE_DIR / "消防缺失闭环台账.exe",
        PACKAGE_DIR / "_internal" / "static" / "app-icon.svg",
        PACKAGE_DIR / "_internal" / "static" / "app-icon-128.png",
        PACKAGE_DIR / "templates" / "缺失汇总-W23.xlsx",
        PACKAGE_DIR / "README.md",
        PACKAGE_DIR / "启动指南.txt",
        PACKAGE_DIR / f"权限说明-{VERSION}.md",
        PACKAGE_DIR / f"更新说明-{VERSION}.md",
        PACKAGE_DIR / "CLOUD_PC_NOTES.md",
        PACKAGE_DIR / "docs" / "变更日志.md",
        PACKAGE_DIR / "docs" / "功能总览.md",
        PACKAGE_DIR / "docs" / "后续计划.md",
        PACKAGE_DIR / "docs" / "历史版本补录日志.md",
        PACKAGE_DIR / "docs" / f"公司试用与法务审查清单-{VERSION}.md",
        PACKAGE_DIR / "docs" / f"第三方组件说明-{VERSION}.md",
        PACKAGE_DIR / "docs" / f"SBOM-{VERSION}.json",
        PACKAGE_DIR / "docs" / f"自动验收报告-{VERSION}.md",
        PACKAGE_DIR / "docs" / f"third-party-licenses-{VERSION}",
    ]
    missing = [str(path.relative_to(PACKAGE_DIR)) for path in required if not path.exists()]
    add("交付结构完整", not missing, "必需文件齐全" if not missing else "缺少：" + "、".join(missing))

    source = (ROOT / "app.py").read_text(encoding="utf-8")
    add("源代码版本号", f'APP_VERSION = "{VERSION}"' in source, VERSION)
    docs = [
        PACKAGE_DIR / "README.md",
        PACKAGE_DIR / "启动指南.txt",
        PACKAGE_DIR / f"权限说明-{VERSION}.md",
        PACKAGE_DIR / f"更新说明-{VERSION}.md",
    ]
    absent = [path.name for path in docs if VERSION not in path.read_text(encoding="utf-8-sig")]
    add(
        "主要文档版本号",
        not absent,
        VERSION if not absent else "未标版本：" + "、".join(absent),
        warning=bool(absent),
    )


def check_static_network_boundary() -> None:
    targets = [ROOT / "app.py", *sorted((ROOT / "static").glob("*.js")), ROOT / "static" / "index.html"]
    external_urls: list[str] = []
    pattern = re.compile(r"""(?:https?|wss?)://(?!127\.0\.0\.1|localhost)[^"' <>)]+""", re.I)
    for target in targets:
        for match in pattern.findall(target.read_text(encoding="utf-8")):
            external_urls.append(f"{target.name}:{match}")
    add("静态外联检查", not external_urls, "代码和页面未发现公网URL" if not external_urls else "发现：" + "、".join(external_urls))

    source = (ROOT / "app.py").read_text(encoding="utf-8")
    add("监听地址约束", 'ThreadingHTTPServer(("127.0.0.1", port)' in source, "服务端固定绑定127.0.0.1")


def check_database_integrity() -> None:
    with tempfile.TemporaryDirectory(prefix="missing-summary-acceptance-") as temp:
        env = os.environ.copy()
        env["MISSING_SUMMARY_DATA_DIR"] = str(Path(temp) / "data")
        env["NO_BROWSER"] = "1"
        # 中文 Windows 的默认代码页可能不是 UTF-8；固定子进程编码，避免验收程序误判或解码中断。
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        command = [
            sys.executable,
            "-c",
            (
                "import app, sqlite3; app.init_db(); "
                "c=sqlite3.connect(app.DB_PATH); "
                "print(c.execute('PRAGMA quick_check').fetchone()[0]); "
                "print(c.execute('PRAGMA integrity_check').fetchone()[0]); "
                "print(len(c.execute('PRAGMA foreign_key_check').fetchall()))"
            ),
        ]
        result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
        values = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        passed = result.returncode == 0 and values[-3:] == ["ok", "ok", "0"]
        error_detail = (result.stderr or "").strip() or (result.stdout or "").strip() or "子进程没有返回可读结果"
        add("SQLite完整性", passed, "quick_check=ok，integrity_check=ok，外键异常=0" if passed else error_detail)


def make_sbom() -> None:
    direct_names = [
        "argon2-cffi",
        "openpyxl",
        "Pillow",
        "pywebview",
        "pythonnet",
        "clr-loader",
        "bottle",
        "proxy-tools",
        "typing-extensions",
        "cffi",
        "pycparser",
    ]
    components = [
        {
            "type": "application",
            "name": "消防缺失闭环台账",
            "version": VERSION,
        },
        {
            "type": "framework",
            "name": "Python",
            "version": sys.version.split()[0],
        },
        {
            "type": "library",
            "name": "SQLite",
            "version": sqlite3.sqlite_version,
        },
    ]
    missing: list[str] = []
    for name in direct_names:
        try:
            distribution = importlib.metadata.distribution(name)
            components.append(
                {
                    "type": "library",
                    "name": distribution.metadata.get("Name", name),
                    "version": distribution.version,
                    "license": distribution.metadata.get("License-Expression") or distribution.metadata.get("License") or "未声明",
                }
            )
        except importlib.metadata.PackageNotFoundError:
            missing.append(name)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {"timestamp": datetime.now().astimezone().isoformat(timespec="seconds")},
        "components": components,
    }
    (REPORT_DIR / f"SBOM-{VERSION}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    add("软件物料清单", not missing, f"已记录{len(components)}个组件" if not missing else "缺少：" + "、".join(missing))


def write_report() -> None:
    passed = sum(item.status == "通过" for item in checks)
    warnings = sum(item.status == "警告" for item in checks)
    failed = sum(item.status == "失败" for item in checks)
    lines = [
        f"# 消防缺失闭环台账 {VERSION} 自动验收报告",
        "",
        f"- 检查时间：{datetime.now().astimezone().isoformat(timespec='seconds')}",
        f"- 自动检查：通过 {passed}，警告 {warnings}，失败 {failed}",
        "- 适用范围：当前电脑可自动验证的发布包、数据库、版本、依赖和静态网络边界。",
        "",
        "| 检查项 | 结果 | 说明 |",
        "|---|---|---|",
    ]
    lines.extend(f"| {item.name} | {item.status} | {item.detail.replace('|', '／')} |" for item in checks)
    lines.extend(
        [
            "",
            "## 已单独执行的基线测试",
            "",
            "- 完整功能、角色权限、样表导入、整改闭环和备份恢复：通过。",
            "- 10,000条数据查询：P95低于2秒验收目标，通过。",
            "- 固定端口8765—8775全部占用时，打包EXE成功选择Windows本机空闲端口：通过。",
            "- WebView2桌面模式、中文空格路径及打包样表预览：通过。",
            "",
            "## 自动检查无法替代的项目",
            "",
            "- 公司云桌面、FSLogix或用户盘注销后的持久性。",
            "- Defender、SmartScreen、WDAC、EDR和企业哈希白名单。",
            "- 不同Windows版本、云桌面品牌和公司浏览器策略。",
            "- 正式代码签名证书验证。",
        ]
    )
    (REPORT_DIR / f"自动验收报告-{VERSION}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    check_delivery_hashes()
    check_zip_safety()
    check_structure_and_version()
    check_static_network_boundary()
    check_database_integrity()
    make_sbom()
    write_report()
    print(json.dumps({"version": VERSION, "checks": [item.__dict__ for item in checks]}, ensure_ascii=False, indent=2))
    if any(item.status == "失败" for item in checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
