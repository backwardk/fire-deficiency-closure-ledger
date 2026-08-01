from __future__ import annotations

import base64
import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="review-exchange-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["NO_BROWSER"] = "1"

import sys

sys.path.insert(0, str(ROOT))

import app  # noqa: E402
from missing_summary.review_exchange import (  # noqa: E402
    ReviewPackageError,
    create_result_package,
    create_task_package,
    install_task_package,
    read_result_package,
    save_task_feedback,
    task_attachment_path,
    task_detail,
)


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def seed() -> tuple[int, int, str]:
    app.init_db()
    photo = app.ATTACHMENT_DIR / "manual" / "review.png"
    photo.parent.mkdir(parents=True, exist_ok=True)
    photo.write_bytes(PNG)
    now = app.now_iso()
    with app.db() as conn:
        user_id = int(
            conn.execute(
                "INSERT INTO users(username,display_name,password_hash,role,active,created_at,updated_at) VALUES ('review_admin','审核管理员','x','admin',1,?,?)",
                (now, now),
            ).lastrowid
        )
        package_id = int(conn.execute("INSERT INTO package_types(name) VALUES ('审核测试包')").lastrowid)
        batch_id = int(
            conn.execute(
                "INSERT INTO import_batches(file_name,stored_file_path,total_rows,success_rows,issue_rows,imported_by_user_id) VALUES ('审核测试','',1,1,0,?)",
                (user_id,),
            ).lastrowid
        )
        defect_id = int(
            conn.execute(
                """
                INSERT INTO defects(
                    batch_id,package_type_id,source_file,source_sheet,source_row,building,floor,position,
                    system_name,description,defect_level,normalized_status,record_state,created_at,updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (batch_id, package_id, "审核测试.xlsx", "Sheet1", 2, "FAB1", "1F", "A轴", "消防报警", "审核交换测试缺失", "B", "新增", "active", now, now),
            ).lastrowid
        )
        conn.execute(
            "INSERT INTO attachments(defect_id,photo_type,file_path,original_name,size_bytes,sha256,uploaded_by_user_id) VALUES (?,?,?,?,?,?,?)",
            (defect_id, "缺失照片", app.stored_data_path(photo), "review.png", len(PNG), app.sha256_file(photo), user_id),
        )
        ledger_id = app.ledger_instance_id(conn)
    return user_id, defect_id, ledger_id


def main() -> None:
    try:
        user_id, defect_id, ledger_id = seed()
        task_zip = create_task_package(
            app.DB_PATH,
            app.ATTACHMENT_DIR,
            app.EXPORT_DIR,
            [defect_id],
            source_ledger_id=ledger_id,
            created_by="审核管理员",
            app_version=app.APP_VERSION,
        )
        with zipfile.ZipFile(task_zip) as archive:
            names = set(archive.namelist())
            assert "review-task.db" in names and "manifest.json" in names
            assert any(name.startswith("photos/编号-") for name in names)
            assert not any("users" in name or "missing_summary.db" in name for name in names)

        reviewer_tasks = TEST_ROOT / "reviewer-tasks"
        installed = install_task_package(task_zip, reviewer_tasks)
        task_id = installed["task_id"]
        detail = task_detail(reviewer_tasks, task_id)
        assert len(detail["items"]) == 1 and detail["items"][0]["description"] == "审核交换测试缺失"
        photo_path, _ = task_attachment_path(reviewer_tasks, task_id, 1)
        assert photo_path.read_bytes() == PNG

        save_task_feedback(
            reviewer_tasks,
            task_id,
            defect_id,
            conclusion="需修改",
            comment="请补充整改照片。",
            reviewer_name="审核工程师",
            reviewed_at="2026-07-13",
        )
        result_zip = create_result_package(reviewer_tasks, task_id, app.EXPORT_DIR)
        parsed = read_result_package(result_zip)
        assert parsed["items"][0]["comment"] == "请补充整改照片。"

        staged = app.STAGING_DIR / "review-result-test.zip"
        shutil.copy2(result_zip, staged)
        user = {"id": user_id, "display_name": "审核管理员", "role": "admin"}
        preview = app.preview_review_results(staged, result_zip.name, user)
        assert preview["matched_count"] == 1 and preview["conflict_count"] == 0
        committed = app.commit_review_results(preview["preview_token"], user)
        assert committed == {"imported": 1, "updated": 0, "unchanged": 0, "conflicts": 0}
        with app.db() as conn:
            saved = conn.execute("SELECT * FROM external_review_feedback WHERE defect_id=?", (defect_id,)).fetchone()
            assert saved["conclusion"] == "需修改" and saved["reviewer_name"] == "审核工程师"
            assert conn.execute("SELECT COUNT(*) FROM defect_events WHERE defect_id=? AND event_type='外部审核回传'", (defect_id,)).fetchone()[0] == 1

        # 相同结果重复回传必须保持幂等，不能生成重复审核事件。
        repeated = app.STAGING_DIR / "review-result-repeat.zip"
        shutil.copy2(result_zip, repeated)
        repeated_preview = app.preview_review_results(repeated, result_zip.name, user)
        assert repeated_preview["unchanged_count"] == 1 and repeated_preview["matched_count"] == 0
        repeated_commit = app.commit_review_results(repeated_preview["preview_token"], user)
        assert repeated_commit == {"imported": 0, "updated": 0, "unchanged": 1, "conflicts": 0}

        # 原记录在任务导出后变化时，预览和提交均必须拦截该结果。
        with app.db() as conn:
            conn.execute("UPDATE defects SET updated_at=? WHERE id=?", ("2026-07-13T23:00:00+08:00", defect_id))
        conflicting = app.STAGING_DIR / "review-result-conflict.zip"
        shutil.copy2(result_zip, conflicting)
        conflict_preview = app.preview_review_results(conflicting, result_zip.name, user)
        assert conflict_preview["conflict_count"] == 1 and conflict_preview["matched_count"] == 0
        conflict_commit = app.commit_review_results(conflict_preview["preview_token"], user)
        assert conflict_commit == {"imported": 0, "updated": 0, "unchanged": 0, "conflicts": 1}

        # 包内数据库被改动后，SHA-256 清单校验必须拒绝读取。
        tampered = app.EXPORT_DIR / "review-result-tampered.zip"
        with zipfile.ZipFile(result_zip) as source, zipfile.ZipFile(tampered, "w", zipfile.ZIP_DEFLATED) as target:
            for info in source.infolist():
                content = source.read(info.filename)
                if info.filename == "review-result.db":
                    content += b"tampered"
                target.writestr(info, content)
        try:
            read_result_package(tampered)
        except ReviewPackageError:
            pass
        else:
            raise AssertionError("被篡改的审核结果包未被拒绝。")

        # 即使原有文件哈希正确，清单以外的附加文件也必须被拒绝。
        extra_file = app.EXPORT_DIR / "review-result-extra-file.zip"
        with zipfile.ZipFile(result_zip) as source, zipfile.ZipFile(extra_file, "w", zipfile.ZIP_DEFLATED) as target:
            for info in source.infolist():
                target.writestr(info, source.read(info.filename))
            target.writestr("unexpected.txt", b"not-listed")
        try:
            read_result_package(extra_file)
        except ReviewPackageError:
            pass
        else:
            raise AssertionError("包含清单外文件的审核结果包未被拒绝。")

        with app.db() as conn:
            event_count = conn.execute(
                "SELECT COUNT(*) FROM defect_events WHERE defect_id=? AND event_type='外部审核回传'",
                (defect_id,),
            ).fetchone()[0]
            assert event_count == 1
        print("review exchange test passed")
    finally:
        shutil.rmtree(TEST_ROOT, ignore_errors=True)


if __name__ == "__main__":
    main()
