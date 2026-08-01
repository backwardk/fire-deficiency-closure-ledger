from __future__ import annotations

import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-import-stress-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["NO_BROWSER"] = "1"
sys.path.insert(0, str(ROOT))

import app  # noqa: E402


def main() -> None:
    fixture = ROOT / "tests" / "fixtures" / "excel" / "多照片-多工作表.xlsx"
    app.init_db()
    with app.db() as conn:
        conn.execute(
            "INSERT INTO users(username, display_name, password_hash, role, active, created_at, updated_at) VALUES (?, ?, ?, 'admin', 1, ?, ?)",
            ("stress_admin", "压力测试管理员", app.hash_password("Admin123456"), app.now_iso(), app.now_iso()),
        )
        user_id = int(conn.execute("SELECT id FROM users WHERE username = 'stress_admin'").fetchone()[0])
        package_id = int(conn.execute("SELECT id FROM package_types ORDER BY id LIMIT 1").fetchone()[0])

    original_save = app.save_image_bytes
    try:
        for round_number in range(1, 21):
            sheets, records, _ = app.parse_source_file(fixture)
            assert len(records) == 2 and sum(len(record.get("images", [])) for record in records) == 3
            token = uuid.uuid4().hex
            staged_path = app.STAGING_DIR / f"{token}.xlsx"
            shutil.copy2(fixture, staged_path)
            app.write_staged(token, {
                "path": str(staged_path),
                "file_name": f"事务回滚-{round_number}.xlsx",
                "file_sha256": app.sha256_file(staged_path),
                "created_at": app.now_iso(),
                "previewed_by_user_id": user_id,
            })
            calls = {"count": 0}

            def fail_second_image(image, output_path):
                calls["count"] += 1
                if calls["count"] == 2:
                    return False
                return original_save(image, output_path)

            app.save_image_bytes = fail_second_image
            decisions = {record["fingerprint"]: "import" for record in records}
            try:
                app.commit_import(
                    {"preview_token": token, "package_type_id": package_id, "included_sheets": ["标准多照片"], "duplicate_decisions": decisions},
                    {"id": user_id},
                )
                raise AssertionError(f"第{round_number}轮应触发图片失败回滚")
            except ValueError as exc:
                assert "整批导入已回滚" in str(exc)
            finally:
                app.save_image_bytes = original_save
            with app.db() as conn:
                counts = [int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) for table in ("import_batches", "defects", "attachments")]
            assert counts == [0, 0, 0], (round_number, counts)
            assert not any(path.is_file() for path in app.UPLOAD_DIR.rglob("*"))
            assert not any(path.is_file() for path in app.ATTACHMENT_DIR.rglob("*"))
        print("IMPORT_PREVIEW_COMMIT_ROLLBACK_20_OK")
    finally:
        app.save_image_bytes = original_save
        shutil.rmtree(TEST_ROOT, ignore_errors=True)


if __name__ == "__main__":
    main()
