from __future__ import annotations

import hashlib
import json
import sys
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from missing_summary import backups


def create_database(path: Path, label: str) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                display_name TEXT NOT NULL
            );
            CREATE TABLE defects (
                id INTEGER PRIMARY KEY,
                description TEXT NOT NULL,
                responsible_user_id INTEGER REFERENCES users(id)
            );
            """
        )
        connection.execute(
            "INSERT INTO users(id, display_name) VALUES (1, ?)",
            (label,),
        )
        connection.execute(
            "INSERT INTO defects(id, description, responsible_user_id) VALUES (1, ?, 1)",
            (label,),
        )
        connection.commit()
    finally:
        connection.close()


def create_legacy_pre_user_database(path: Path, label: str) -> None:
    """模拟账号体系引入前已经存在缺失台账的早期数据库。"""
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE defects (id INTEGER PRIMARY KEY, description TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO defects(id, description) VALUES (1, ?)",
            (label,),
        )
        connection.commit()
    finally:
        connection.close()


def read_label(path: Path) -> str:
    connection = sqlite3.connect(path)
    try:
        return str(connection.execute("SELECT description FROM defects WHERE id = 1").fetchone()[0])
    finally:
        connection.close()


def create_invalid_but_matched_backup(path: Path) -> None:
    payload = b"not-a-sqlite-database" * 10
    manifest = {
        "format": 1,
        "created_at": "2026-07-05T00:00:00+08:00",
        "files": {
            "data/missing_summary.db": {
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size": len(payload),
            }
        },
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("data/missing_summary.db", payload)
        archive.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False).encode("utf-8"),
        )


def test_invalid_database_rejected(root: Path) -> None:
    path = root / "invalid-but-matched.zip"
    create_invalid_but_matched_backup(path)
    try:
        backups.verify_backup(path)
        raise AssertionError("哈希自洽但无效的数据库未被拒绝")
    except ValueError as exc:
        assert "数据库" in str(exc)


def test_pre_upgrade_backup_accepts_legacy_database(root: Path) -> None:
    legacy_db = root / "pre-user-legacy.db"
    legacy_attachments = root / "pre-user-attachments"
    legacy_attachments.mkdir()
    create_legacy_pre_user_database(legacy_db, "账号体系前的缺失")

    try:
        backups.create_backup(
            legacy_db,
            legacy_attachments,
            root / "strict-backups",
            prefix="manual",
        )
        raise AssertionError("普通备份错误接受了缺少账号表的数据库")
    except ValueError as exc:
        assert "必要业务表" in str(exc)

    package = backups.create_backup(
        legacy_db,
        legacy_attachments,
        root / "pre-upgrade-backups",
        prefix="pre-upgrade",
    )
    manifest = backups.verify_backup(package)
    assert manifest["backup_kind"] == "pre-upgrade"
    assert manifest["database"]["user_count"] == 0
    assert manifest["database"]["defect_count"] == 1

    target_db = root / "pre-upgrade-target.db"
    target_attachments = root / "pre-upgrade-target-attachments"
    target_attachments.mkdir()
    create_database(target_db, "升级前目标")

    def migrate_legacy_database() -> None:
        connection = sqlite3.connect(target_db)
        try:
            connection.execute(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, display_name TEXT NOT NULL)"
            )
            connection.commit()
        finally:
            connection.close()

    backups.restore_backup(
        package,
        target_db,
        target_attachments,
        post_install=migrate_legacy_database,
    )
    assert read_label(target_db) == "账号体系前的缺失"


def test_normal_restore(root: Path) -> None:
    source_db = root / "source.db"
    source_attachments = root / "source-attachments"
    source_attachments.mkdir()
    (source_attachments / "source.jpg").write_bytes(b"source-photo")
    create_database(source_db, "备份数据")

    target_db = root / "target.db"
    target_attachments = root / "target-attachments"
    target_attachments.mkdir()
    (target_attachments / "old.jpg").write_bytes(b"old-photo")
    create_database(target_db, "原始数据")

    package = backups.create_backup(
        source_db,
        source_attachments,
        root / "backups",
        prefix="normal",
    )
    backups.restore_backup(package, target_db, target_attachments)
    assert read_label(target_db) == "备份数据"
    assert (target_attachments / "source.jpg").read_bytes() == b"source-photo"
    assert not (target_attachments / "old.jpg").exists()


def test_related_data_directories_are_preserved(root: Path) -> None:
    """原始导入文件和未完成审核任务必须与数据库、照片一起迁移。"""
    source_data = root / "source-data"
    source_attachments = source_data / "attachments"
    source_uploads = source_data / "uploads"
    source_tasks = source_data / "review_tasks" / "task-a"
    source_attachments.mkdir(parents=True)
    source_uploads.mkdir(parents=True)
    source_tasks.mkdir(parents=True)
    (source_attachments / "photo.jpg").write_bytes(b"photo")
    (source_uploads / "source.xlsx").write_bytes(b"excel-source")
    (source_tasks / "review-task.db").write_bytes(b"review-task")
    source_db = source_data / "missing_summary.db"
    create_database(source_db, "完整迁移")

    target_data = root / "target-data"
    target_attachments = target_data / "attachments"
    target_attachments.mkdir(parents=True)
    (target_data / "uploads").mkdir()
    (target_data / "review_tasks").mkdir()
    (target_data / "uploads" / "old.xlsx").write_bytes(b"old")
    target_db = target_data / "missing_summary.db"
    create_database(target_db, "迁移前")

    package = backups.create_backup(
        source_db,
        source_attachments,
        root / "complete-backups",
        prefix="complete",
    )
    manifest = backups.verify_backup(package)
    assert "data/uploads/source.xlsx" in manifest["files"]
    assert "data/review_tasks/task-a/review-task.db" in manifest["files"]

    backups.restore_backup(package, target_db, target_attachments)
    assert (target_data / "uploads" / "source.xlsx").read_bytes() == b"excel-source"
    assert (target_data / "review_tasks" / "task-a" / "review-task.db").read_bytes() == b"review-task"
    assert not (target_data / "uploads" / "old.xlsx").exists()


def test_restore_failure_rolls_back(root: Path) -> None:
    source_db = root / "rollback-source.db"
    source_attachments = root / "rollback-source-attachments"
    source_attachments.mkdir()
    (source_attachments / "new.jpg").write_bytes(b"new-photo")
    create_database(source_db, "待恢复数据")

    target_db = root / "rollback-target.db"
    target_attachments = root / "rollback-target-attachments"
    target_attachments.mkdir()
    original_photo = target_attachments / "original.jpg"
    original_photo.write_bytes(b"original-photo")
    create_database(target_db, "必须保留的数据")

    package = backups.create_backup(
        source_db,
        source_attachments,
        root / "rollback-backups",
        prefix="rollback",
    )
    real_replace = backups.os.replace
    call_count = 0

    def fail_when_installing_attachments(source: Path, destination: Path) -> None:
        nonlocal call_count
        call_count += 1
        if call_count == 4:
            raise OSError("模拟附件目录替换失败")
        real_replace(source, destination)

    with mock.patch("missing_summary.backups.os.replace", side_effect=fail_when_installing_attachments):
        try:
            backups.restore_backup(package, target_db, target_attachments)
            raise AssertionError("模拟恢复异常未向调用方报告")
        except OSError as exc:
            assert "模拟附件目录替换失败" in str(exc)

    assert read_label(target_db) == "必须保留的数据"
    assert original_photo.read_bytes() == b"original-photo"
    assert not (target_attachments / "new.jpg").exists()
    leftovers = [
        path.name
        for path in root.iterdir()
        if ".restore-" in path.name or ".rollback-" in path.name
    ]
    assert leftovers == []




def test_format_2_metadata(root: Path) -> None:
    source_db = root / "metadata-source.db"
    source_attachments = root / "metadata-attachments"
    source_attachments.mkdir()
    create_database(source_db, "摘要数据")
    package = backups.create_backup(
        source_db,
        source_attachments,
        root / "metadata-backups",
        prefix="migration",
        application_version="0.3.14",
    )
    manifest = backups.verify_backup(package)
    assert manifest["format"] == 2
    assert manifest["application_version"] == "0.3.14"
    assert manifest["database"]["defect_count"] == 1
    assert manifest["database"]["user_count"] == 1
    assert len(manifest["backup_id"]) == 32


def test_insufficient_space_rejected_before_replace(root: Path) -> None:
    source_db = root / "space-source.db"
    source_attachments = root / "space-source-attachments"
    source_attachments.mkdir()
    create_database(source_db, "空间测试")
    target_db = root / "space-target.db"
    target_attachments = root / "space-target-attachments"
    target_attachments.mkdir()
    create_database(target_db, "原始空间数据")
    package = backups.create_backup(
        source_db,
        source_attachments,
        root / "space-backups",
        prefix="space",
    )
    with mock.patch(
        "missing_summary.backups.shutil.disk_usage",
        return_value=SimpleNamespace(free=1),
    ):
        try:
            backups.restore_backup(package, target_db, target_attachments)
            raise AssertionError("磁盘空间不足时仍执行了恢复")
        except ValueError as exc:
            assert "空间不足" in str(exc)
    assert read_label(target_db) == "原始空间数据"


def test_post_install_failure_rolls_back(root: Path) -> None:
    source_db = root / "callback-source.db"
    source_attachments = root / "callback-source-attachments"
    source_attachments.mkdir()
    (source_attachments / "new.jpg").write_bytes(b"new-photo")
    create_database(source_db, "回调待恢复数据")
    target_db = root / "callback-target.db"
    target_attachments = root / "callback-target-attachments"
    target_attachments.mkdir()
    original_photo = target_attachments / "original.jpg"
    original_photo.write_bytes(b"original-photo")
    create_database(target_db, "回调原始数据")
    package = backups.create_backup(
        source_db,
        source_attachments,
        root / "callback-backups",
        prefix="callback",
    )

    def fail_after_install() -> None:
        raise RuntimeError("模拟结构升级失败")

    try:
        backups.restore_backup(
            package,
            target_db,
            target_attachments,
            post_install=fail_after_install,
        )
        raise AssertionError("恢复后处理失败未触发回滚")
    except RuntimeError as exc:
        assert "结构升级失败" in str(exc)
    assert read_label(target_db) == "回调原始数据"
    assert original_photo.read_bytes() == b"original-photo"
    assert not (target_attachments / "new.jpg").exists()


def test_legacy_format_1_compatible(root: Path) -> None:
    source_db = root / "legacy-source.db"
    source_attachments = root / "legacy-source-attachments"
    source_attachments.mkdir()
    (source_attachments / "legacy.jpg").write_bytes(b"legacy-photo")
    create_database(source_db, "旧版迁移数据")
    modern = backups.create_backup(
        source_db,
        source_attachments,
        root / "legacy-backups",
        prefix="legacy-source",
    )
    with zipfile.ZipFile(modern) as archive:
        modern_manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        payloads = {
            name: archive.read(name)
            for name in modern_manifest["files"]
        }
    legacy = root / "legacy-format-1.zip"
    legacy_manifest = {
        "format": 1,
        "created_at": modern_manifest["created_at"],
        "files": modern_manifest["files"],
    }
    with zipfile.ZipFile(legacy, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in payloads.items():
            archive.writestr(name, payload)
        archive.writestr(
            "manifest.json",
            json.dumps(legacy_manifest, ensure_ascii=False).encode("utf-8"),
        )
    assert backups.verify_backup(legacy)["format"] == 1
    target_db = root / "legacy-target.db"
    target_attachments = root / "legacy-target-attachments"
    target_attachments.mkdir()
    create_database(target_db, "恢复前数据")
    backups.restore_backup(legacy, target_db, target_attachments)
    assert read_label(target_db) == "旧版迁移数据"
    assert (target_attachments / "legacy.jpg").read_bytes() == b"legacy-photo"

def main() -> None:
    with tempfile.TemporaryDirectory(prefix="backup-restore-safety-") as temp_name:
        root = Path(temp_name)
        test_invalid_database_rejected(root)
        test_pre_upgrade_backup_accepts_legacy_database(root)
        test_normal_restore(root)
        test_related_data_directories_are_preserved(root)
        test_restore_failure_rolls_back(root)
        test_format_2_metadata(root)
        test_insufficient_space_rejected_before_replace(root)
        test_post_install_failure_rolls_back(root)
        test_legacy_format_1_compatible(root)
    print("BACKUP_RESTORE_SAFETY_OK")


if __name__ == "__main__":
    main()
