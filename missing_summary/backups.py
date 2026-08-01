from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from collections.abc import Callable
from typing import Any

from .security import now_iso


MAX_BACKUP_ENTRIES = 20_000
MAX_BACKUP_EXPANDED_BYTES = 10 * 1024 * 1024 * 1024
MAX_MANIFEST_BYTES = 10 * 1024 * 1024
MAX_COMPRESSION_RATIO = 200
RESTORE_SPACE_RESERVE_BYTES = 64 * 1024 * 1024
PRESERVED_DATA_DIRECTORIES = ("attachments", "uploads", "review_tasks", "import_templates")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _database_metadata(path: Path) -> dict[str, int]:
    """读取可用于迁移预览的非敏感统计，不包含账号名称或业务正文。"""
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }

        def count(table: str) -> int:
            if table not in tables:
                return 0
            return int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])

        schema_version = 0
        if "schema_migrations" in tables:
            schema_version = int(
                connection.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
                ).fetchone()[0]
            )
        return {
            "schema_version": schema_version,
            "defect_count": count("defects"),
            "user_count": count("users"),
            "attachment_count": count("attachments"),
        }
    finally:
        connection.close()


def validate_database(path: Path, *, allow_legacy: bool = False) -> None:
    """验证备份数据库的结构和内容完整性。

    升级前备份允许缺少早期版本尚未创建的 `users` 表，其他完整性规则不放宽。
    """
    if not path.is_file() or path.stat().st_size < 100:
        raise ValueError("备份中的数据库文件无效。")
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        connection.execute("PRAGMA query_only = ON")
        if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("备份数据库快速完整性检查未通过。")
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("备份数据库完整性检查未通过。")
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("备份数据库存在外键异常。")
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        required_tables = {"defects"} if allow_legacy else {"users", "defects"}
        if not required_tables <= tables:
            raise ValueError("备份数据库缺少必要业务表。")
    except sqlite3.DatabaseError as exc:
        raise ValueError("备份中的数据库不是有效的 SQLite 数据库。") from exc
    finally:
        if connection is not None:
            connection.close()


def _data_directories(attachment_dir: Path) -> dict[str, Path]:
    """固定需要随台账迁移的数据目录；缩略图属于可重建缓存，不进入备份。"""
    data_root = attachment_dir.parent
    return {
        "attachments": attachment_dir,
        "uploads": data_root / "uploads",
        "review_tasks": data_root / "review_tasks",
    }


def create_backup(
    db_path: Path,
    attachment_dir: Path,
    backup_dir: Path,
    *,
    prefix: str,
    application_version: str = "",
) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = now_iso().replace(":", "").replace("+", "-")
    output = backup_dir / f"{prefix}-{stamp}-{uuid.uuid4().hex[:8]}.zip"
    temporary_output = backup_dir / f".{output.name}.tmp"
    try:
        with tempfile.TemporaryDirectory(dir=backup_dir) as temp_name:
            temp_dir = Path(temp_name)
            snapshot = temp_dir / "missing_summary.db"
            source = sqlite3.connect(db_path)
            target = sqlite3.connect(snapshot)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
            # 只有启动迁移自动生成的升级前备份可以兼容账号表尚不存在的早期台账。
            validate_database(snapshot, allow_legacy=prefix == "pre-upgrade")

            manifest: dict[str, Any] = {
                "format": 2,
                "backup_id": uuid.uuid4().hex,
                "backup_kind": prefix,
                "created_at": now_iso(),
                "application_version": application_version,
                "database": _database_metadata(snapshot),
                "files": {},
            }
            files: list[tuple[Path, str]] = [(snapshot, "data/missing_summary.db")]
            for directory_name, directory in _data_directories(attachment_dir).items():
                if not directory.exists():
                    continue
                if directory.is_symlink():
                    raise ValueError(f"数据目录不能是链接：{directory_name}")
                root = directory.resolve()
                for item in directory.rglob("*"):
                    if not item.is_file():
                        continue
                    resolved = item.resolve()
                    if item.is_symlink() or root not in resolved.parents:
                        raise ValueError(f"数据文件路径超出目录：{item.name}")
                    relative = item.relative_to(directory).as_posix()
                    files.append((item, f"data/{directory_name}/{relative}"))

            required = sum(item.stat().st_size for item, _ in files) + RESTORE_SPACE_RESERVE_BYTES
            if shutil.disk_usage(backup_dir).free < required:
                raise ValueError(
                    f"磁盘剩余空间不足，生成备份至少需要约 {required // (1024 * 1024)} MB。"
                )
            for item, arcname in files:
                manifest["files"][arcname] = {
                    "sha256": sha256_file(item),
                    "size": item.stat().st_size,
                }
            with zipfile.ZipFile(temporary_output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for item, arcname in files:
                    archive.write(item, arcname)
                archive.writestr(
                    "manifest.json",
                    json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
                )
            os.replace(temporary_output, output)
        return output
    finally:
        temporary_output.unlink(missing_ok=True)

def _normalized_archive_name(info: zipfile.ZipInfo) -> str:
    raw = info.filename
    if "\\" in raw or "\x00" in raw:
        raise ValueError("备份包含不安全路径。")
    name = raw.replace("\\", "/")
    pure = PurePosixPath(name)
    first = pure.parts[0] if pure.parts else ""
    mode = (info.external_attr >> 16) & 0xFFFF
    if (
        not name
        or pure.is_absolute()
        or ".." in pure.parts
        or first.endswith(":")
        or stat.S_ISLNK(mode)
        or (info.flag_bits & 0x1)
    ):
        raise ValueError("备份包含不安全路径、链接或加密条目。")
    return name


def verify_backup(path: Path) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_BACKUP_ENTRIES:
                raise ValueError("备份包文件数量异常。")
            names: set[str] = set()
            total_size = 0
            for info in infos:
                name = _normalized_archive_name(info)
                if name in names:
                    raise ValueError("备份包含重复路径。")
                names.add(name)
                total_size += info.file_size
                if info.compress_size and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
                    raise ValueError("备份包压缩比例异常。")
            if total_size > MAX_BACKUP_EXPANDED_BYTES:
                raise ValueError("备份包解压后超过 10GB 限制。")
            if "manifest.json" not in names or "data/missing_summary.db" not in names:
                raise ValueError("备份包结构不完整。")
            manifest_info = archive.getinfo("manifest.json")
            if manifest_info.file_size > MAX_MANIFEST_BYTES:
                raise ValueError("备份清单文件过大。")
            try:
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("备份清单不是有效的 UTF-8 JSON。") from exc
            if not isinstance(manifest, dict):
                raise ValueError("备份清单格式不支持。")
            files = manifest.get("files")
            format_version = manifest.get("format")
            if format_version not in {1, 2} or not isinstance(files, dict):
                raise ValueError("备份清单格式不支持。")
            allow_legacy_database = (
                format_version == 2
                and manifest.get("backup_kind") == "pre-upgrade"
            )
            allowed_names = {"manifest.json", *files.keys()}
            if names != allowed_names:
                raise ValueError("备份包含清单以外的文件。")
            for name, expected in files.items():
                if not isinstance(name, str) or not isinstance(expected, dict):
                    raise ValueError("备份清单文件项格式无效。")
                pure = PurePosixPath(name)
                valid_data_path = name == "data/missing_summary.db" or any(
                    name.startswith(f"data/{directory}/")
                    for directory in PRESERVED_DATA_DIRECTORIES
                )
                if (
                    pure.is_absolute()
                    or ".." in pure.parts
                    or not valid_data_path
                    or name not in names
                ):
                    raise ValueError(f"备份清单路径无效：{name}")
                expected_size = expected.get("size")
                expected_hash = expected.get("sha256")
                if not isinstance(expected_size, int) or expected_size < 0:
                    raise ValueError(f"备份文件大小记录无效：{name}")
                if not isinstance(expected_hash, str) or len(expected_hash) != 64:
                    raise ValueError(f"备份文件哈希记录无效：{name}")
                info = archive.getinfo(name)
                if info.file_size != expected_size:
                    raise ValueError(f"备份文件大小不匹配：{name}")
                digest = hashlib.sha256()
                with archive.open(name) as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                if digest.hexdigest() != expected_hash.lower():
                    raise ValueError(f"备份校验失败：{name}")
            with tempfile.TemporaryDirectory(prefix="missing-summary-verify-") as temp_name:
                snapshot = Path(temp_name) / "missing_summary.db"
                with archive.open("data/missing_summary.db") as source, snapshot.open("wb") as output:
                    shutil.copyfileobj(source, output)
                validate_database(snapshot, allow_legacy=allow_legacy_database)
                if format_version == 2:
                    database = manifest.get("database")
                    if not isinstance(database, dict):
                        raise ValueError("备份缺少数据库摘要。")
                    actual = _database_metadata(snapshot)
                    for key in ("schema_version", "defect_count", "user_count", "attachment_count"):
                        value = database.get(key)
                        if not isinstance(value, int) or value < 0 or value != actual[key]:
                            raise ValueError(f"备份数据库摘要不匹配：{key}")
            return manifest
    except zipfile.BadZipFile as exc:
        raise ValueError("备份包不是有效的 ZIP 文件或文件已经损坏。") from exc


def _ensure_restore_space(target_parent: Path, manifest: dict[str, Any]) -> None:
    parent = target_parent.resolve()
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    expanded = sum(
        int(item.get("size", 0))
        for item in manifest.get("files", {}).values()
        if isinstance(item, dict)
    )
    # 恢复期间会同时保留解压副本和待替换副本，按两倍数据量并预留64MB估算。
    required = expanded * 2 + RESTORE_SPACE_RESERVE_BYTES
    free = shutil.disk_usage(parent).free
    if free < required:
        raise ValueError(
            f"磁盘剩余空间不足，恢复至少需要约 {required // (1024 * 1024)} MB。"
        )


def _validate_installed_files(
    db_path: Path,
    attachment_dir: Path,
    manifest: dict[str, Any],
    *,
    allow_legacy: bool = False,
) -> None:
    """在替换完成但回滚副本尚未删除时复核全部持久化资料。"""
    validate_database(db_path, allow_legacy=allow_legacy)
    for directory_name, directory in _data_directories(attachment_dir).items():
        prefix = f"data/{directory_name}/"
        expected_files = {
            name.removeprefix(prefix): item
            for name, item in manifest["files"].items()
            if name.startswith(prefix)
        }
        actual_files = (
            {
                item.relative_to(directory).as_posix(): item
                for item in directory.rglob("*")
                if item.is_file()
            }
            if directory.exists()
            else {}
        )
        if set(actual_files) != set(expected_files):
            raise ValueError(f"恢复后的 {directory_name} 文件清单不一致。")
        for relative, item in actual_files.items():
            expected = expected_files[relative]
            if (
                item.stat().st_size != expected["size"]
                or sha256_file(item) != expected["sha256"].lower()
            ):
                raise ValueError(f"恢复后的文件校验失败：{directory_name}/{relative}")

def restore_backup(
    path: Path,
    db_path: Path,
    attachment_dir: Path,
    *,
    post_install: Callable[[], None] | None = None,
) -> None:
    manifest = verify_backup(path)
    allow_legacy_database = (
        manifest.get("format") == 2
        and manifest.get("backup_kind") == "pre-upgrade"
    )
    _ensure_restore_space(db_path.parent, manifest)
    if path.parent.resolve() != db_path.parent.resolve():
        _ensure_restore_space(path.parent, manifest)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp_name:
        temp_dir = Path(temp_name)
        with zipfile.ZipFile(path) as archive:
            for name in manifest["files"]:
                target = temp_dir.joinpath(*PurePosixPath(name).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)

        restored_db = temp_dir / "data" / "missing_summary.db"
        validate_database(restored_db, allow_legacy=allow_legacy_database)

        token = uuid.uuid4().hex
        db_path.parent.mkdir(parents=True, exist_ok=True)
        replacement_db = db_path.with_name(f".{db_path.name}.restore-{token}.tmp")
        rollback_db = db_path.with_name(f".{db_path.name}.rollback-{token}")
        target_directories = _data_directories(attachment_dir)
        replacement_directories = {
            name: directory.with_name(f".{directory.name}.restore-{token}")
            for name, directory in target_directories.items()
        }
        rollback_directories = {
            name: directory.with_name(f".{directory.name}.rollback-{token}")
            for name, directory in target_directories.items()
        }

        shutil.copy2(restored_db, replacement_db)
        for name, replacement in replacement_directories.items():
            restored = temp_dir / "data" / name
            if restored.exists():
                shutil.copytree(restored, replacement)
            else:
                replacement.mkdir(parents=True, exist_ok=True)

        original_db_moved = False
        new_db_installed = False
        moved_directories: set[str] = set()
        installed_directories: set[str] = set()
        try:
            for suffix in ("-wal", "-shm"):
                db_path.with_name(f"{db_path.name}{suffix}").unlink(missing_ok=True)
            if db_path.exists():
                os.replace(db_path, rollback_db)
                original_db_moved = True
            os.replace(replacement_db, db_path)
            new_db_installed = True
            for name, directory in target_directories.items():
                directory.parent.mkdir(parents=True, exist_ok=True)
                if directory.exists():
                    os.replace(directory, rollback_directories[name])
                    moved_directories.add(name)
                os.replace(replacement_directories[name], directory)
                installed_directories.add(name)

            # 回滚副本仍在时先兼容校验旧结构，升级完成后再执行新版严格校验。
            _validate_installed_files(
                db_path,
                attachment_dir,
                manifest,
                allow_legacy=allow_legacy_database,
            )
            if post_install is not None:
                post_install()
            _validate_installed_files(db_path, attachment_dir, manifest)
        except Exception:
            # 兼容旧调用方传入的目录集合：新增样表目录缺失时不影响原附件恢复回滚。
            for name in reversed(PRESERVED_DATA_DIRECTORIES):
                directory = target_directories.get(name)
                rollback = rollback_directories.get(name)
                if directory is None or rollback is None:
                    continue
                if name in installed_directories and directory.exists():
                    shutil.rmtree(directory)
                if name in moved_directories and rollback.exists():
                    os.replace(rollback, directory)
            if new_db_installed:
                db_path.unlink(missing_ok=True)
            if original_db_moved and rollback_db.exists():
                os.replace(rollback_db, db_path)
            raise
        finally:
            replacement_db.unlink(missing_ok=True)
            for replacement in replacement_directories.values():
                if replacement.exists():
                    shutil.rmtree(replacement)

        rollback_db.unlink(missing_ok=True)
        for rollback in rollback_directories.values():
            if rollback.exists():
                shutil.rmtree(rollback)

def rotate_backups(backup_dir: Path, prefix: str, keep: int) -> None:
    items = sorted(
        backup_dir.glob(f"{prefix}-*.zip"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    for path in items[keep:]:
        path.unlink(missing_ok=True)