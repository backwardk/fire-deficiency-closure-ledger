from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from missing_summary import backups


def create_ledger(root: Path, *, label: str, photo_bytes: bytes) -> tuple[Path, Path]:
    data_dir = root / "data"
    attachment_dir = data_dir / "attachments"
    photo = attachment_dir / "manual" / "1" / "现场 照片.jpg"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(photo_bytes)
    db_path = data_dir / "missing_summary.db"
    connection = sqlite3.connect(db_path)
    try:
        connection.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                username TEXT NOT NULL,
                display_name TEXT NOT NULL
            );
            CREATE TABLE defects (
                id INTEGER PRIMARY KEY,
                description TEXT NOT NULL
            );
            CREATE TABLE attachments (
                id INTEGER PRIMARY KEY,
                defect_id INTEGER NOT NULL,
                file_path TEXT NOT NULL,
                original_name TEXT NOT NULL,
                FOREIGN KEY(defect_id) REFERENCES defects(id)
            );
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL
            );
            """
        )
        connection.execute(
            "INSERT INTO users(id, username, display_name) VALUES (1, 'orion', ?)",
            (label,),
        )
        connection.execute(
            "INSERT INTO defects(id, description) VALUES (1, ?)",
            (f"{label}的消防缺失",),
        )
        connection.execute(
            "INSERT INTO attachments(id, defect_id, file_path, original_name) VALUES (1, 1, ?, ?)",
            ("attachments/manual/1/现场 照片.jpg", "现场 照片.jpg"),
        )
        connection.execute(
            "INSERT INTO schema_migrations(version, applied_at) VALUES (7, datetime('now'))"
        )
        connection.commit()
    finally:
        connection.close()
    return db_path, attachment_dir


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="missing-summary-cross-device-") as temp_name:
        root = Path(temp_name)
        source_root = root / "源云电脑 50G盘" / "消防台账"
        target_root = root / "目标云电脑 50G盘" / "消防台账"
        share_root = root / "公档 共享交换区"
        source_db, source_attachments = create_ledger(
            source_root,
            label="源电脑账号",
            photo_bytes=b"source-photo-original-bytes",
        )
        target_db, target_attachments = create_ledger(
            target_root,
            label="目标电脑旧数据",
            photo_bytes=b"target-old-photo",
        )

        package = backups.create_backup(
            source_db,
            source_attachments,
            share_root,
            prefix="migration",
            application_version="0.3.20",
        )
        manifest = backups.verify_backup(package)
        assert manifest["format"] == 2
        assert manifest["database"]["schema_version"] == 7
        assert manifest["database"]["defect_count"] == 1
        assert manifest["database"]["user_count"] == 1
        assert manifest["database"]["attachment_count"] == 1

        # 清单只能包含相对数据路径，不能泄露源电脑盘符或用户目录。
        with zipfile.ZipFile(package) as archive:
            manifest_text = archive.read("manifest.json").decode("utf-8")
        assert str(source_root) not in manifest_text
        assert all(
            name == "data/missing_summary.db" or name.startswith("data/attachments/")
            for name in manifest["files"]
        )

        callback_called = False

        def post_install() -> None:
            nonlocal callback_called
            callback_called = True
            connection = sqlite3.connect(target_db)
            try:
                assert connection.execute(
                    "SELECT MAX(version) FROM schema_migrations"
                ).fetchone()[0] == 7
            finally:
                connection.close()

        backups.restore_backup(
            package,
            target_db,
            target_attachments,
            post_install=post_install,
        )
        assert callback_called is True
        connection = sqlite3.connect(target_db)
        try:
            user = connection.execute(
                "SELECT username, display_name FROM users WHERE id = 1"
            ).fetchone()
            defect = connection.execute(
                "SELECT description FROM defects WHERE id = 1"
            ).fetchone()[0]
            stored_path = connection.execute(
                "SELECT file_path FROM attachments WHERE id = 1"
            ).fetchone()[0]
        finally:
            connection.close()
        assert user == ("orion", "源电脑账号")
        assert defect == "源电脑账号的消防缺失"
        assert stored_path == "attachments/manual/1/现场 照片.jpg"
        restored_photo = target_root / "data" / Path(stored_path)
        assert restored_photo.read_bytes() == b"source-photo-original-bytes"
        assert (source_attachments / "manual" / "1" / "现场 照片.jpg").is_file()
        assert b"target-old-photo" not in [
            path.read_bytes() for path in target_attachments.rglob("*") if path.is_file()
        ]
    print("MIGRATION_CROSS_DIRECTORY_0_3_20_OK")


if __name__ == "__main__":
    main()