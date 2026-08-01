from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import stat
import tempfile
import uuid
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any


FORMAT_VERSION = 1
TASK_DB_NAME = "review-task.db"
RESULT_DB_NAME = "review-result.db"
MAX_PACKAGE_FILES = 5000
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
MAX_COMPRESSION_RATIO = 200
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_TASK_RECORDS = 1000
MAX_TASK_ATTACHMENTS = 10_000
MAX_TEXT_LENGTH = 10_000
REVIEW_CONCLUSIONS = ("通过", "需修改", "仅备注")


class ReviewPackageError(ValueError):
    """审核交换包格式或完整性错误。"""


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_name(value: str) -> str:
    cleaned = "".join(character if character.isalnum() or character in "._-" else "_" for character in value)
    return cleaned.strip("._") or "file"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _normalized_zip_name(entry: zipfile.ZipInfo) -> str:
    raw = entry.filename
    pure = PurePosixPath(raw)
    mode = (entry.external_attr >> 16) & 0xFFFF
    if (
        not raw
        or "\\" in raw
        or "\x00" in raw
        or pure.is_absolute()
        or ".." in pure.parts
        or any(":" in part for part in pure.parts)
        or stat.S_ISLNK(mode)
        or entry.is_dir()
        or (entry.flag_bits & 0x1)
    ):
        raise ReviewPackageError("审核交换包包含不安全路径、链接或加密条目。")
    return pure.as_posix()


def _validate_zip_entries(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    entries = archive.infolist()
    if not entries or len(entries) > MAX_PACKAGE_FILES:
        raise ReviewPackageError("审核交换包为空或文件数量超过限制。")
    result: dict[str, zipfile.ZipInfo] = {}
    total_size = 0
    for entry in entries:
        normalized = _normalized_zip_name(entry)
        if normalized in result:
            raise ReviewPackageError("审核交换包包含重复路径。")
        result[normalized] = entry
        total_size += int(entry.file_size)
        if entry.compress_size > 0 and entry.file_size / entry.compress_size > MAX_COMPRESSION_RATIO:
            raise ReviewPackageError("审核交换包包含异常压缩文件。")
    if total_size > MAX_UNCOMPRESSED_BYTES:
        raise ReviewPackageError("审核交换包解压后超过 2 GB 限制。")
    return result


def _validate_manifest_structure(
    manifest: dict[str, Any],
    actual_names: set[str],
    expected_kind: str | None = None,
) -> list[dict[str, Any]]:
    if manifest.get("format") != "fire-defect-review-exchange" or int(manifest.get("format_version") or 0) != FORMAT_VERSION:
        raise ReviewPackageError("审核交换包格式版本不受支持。")
    if expected_kind and manifest.get("kind") != expected_kind:
        raise ReviewPackageError("选择的文件不是所需类型的审核交换包。")
    task_id = str(manifest.get("task_id") or "")
    source_ledger_id = str(manifest.get("source_ledger_id") or "")
    if (
        len(task_id) != 32
        or any(character not in "0123456789abcdef" for character in task_id)
        or not source_ledger_id
        or len(source_ledger_id) > 128
    ):
        raise ReviewPackageError("审核交换包标识无效。")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise ReviewPackageError("审核交换包文件清单无效。")
    paths: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict):
            raise ReviewPackageError("审核交换包文件清单无效。")
        raw = str(entry.get("path") or "")
        pure = PurePosixPath(raw)
        digest = str(entry.get("sha256") or "").lower()
        size = entry.get("size")
        if (
            not raw
            or "\\" in raw
            or pure.is_absolute()
            or ".." in pure.parts
            or any(":" in part for part in pure.parts)
            or raw in paths
            or not isinstance(size, int)
            or size < 0
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
        ):
            raise ReviewPackageError("审核交换包文件清单包含无效条目。")
        paths.add(raw)
    kind = str(manifest.get("kind") or "")
    if kind == "task":
        if TASK_DB_NAME not in paths or any(
            name != TASK_DB_NAME and not name.startswith("photos/") for name in paths
        ):
            raise ReviewPackageError("审核任务包包含不支持的文件。")
    elif kind == "result":
        if paths != {RESULT_DB_NAME}:
            raise ReviewPackageError("审核结果包文件结构无效。")
    else:
        raise ReviewPackageError("审核交换包类型无效。")
    if actual_names != {"manifest.json", *paths}:
        raise ReviewPackageError("审核交换包包含清单以外的文件，或清单缺少文件。")
    return files


def _verify_extracted(root: Path, expected_kind: str | None = None) -> dict[str, Any]:
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file() or manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ReviewPackageError("审核交换包缺少清单或清单过大。")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReviewPackageError("审核交换包清单无法读取。") from exc
    if not isinstance(manifest, dict):
        raise ReviewPackageError("审核交换包清单格式无效。")
    actual_names = {
        item.relative_to(root).as_posix()
        for item in root.rglob("*")
        if item.is_file()
    }
    files = _validate_manifest_structure(manifest, actual_names, expected_kind)
    root_resolved = root.resolve()
    for entry in files:
        relative = str(entry["path"])
        candidate = (root / relative).resolve()
        if root_resolved not in candidate.parents or not candidate.is_file():
            raise ReviewPackageError("审核交换包文件清单与实际内容不一致。")
        if candidate.stat().st_size != entry["size"] or _sha256(candidate) != str(entry["sha256"]).lower():
            raise ReviewPackageError(f"审核交换包文件校验失败：{relative}")
    return manifest


def _extract_verified(package_path: Path, output_root: Path, expected_kind: str | None = None) -> dict[str, Any]:
    with package_path.open("rb") as stream:
        if stream.read(4) != b"PK\x03\x04":
            raise ReviewPackageError("文件不是有效的审核交换包。")
    output_root.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(package_path) as archive:
            entries = _validate_zip_entries(archive)
            manifest_info = entries.get("manifest.json")
            if manifest_info is None or manifest_info.file_size > MAX_MANIFEST_BYTES:
                raise ReviewPackageError("审核交换包缺少清单或清单过大。")
            try:
                manifest = json.loads(archive.read(manifest_info).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ReviewPackageError("审核交换包清单无法读取。") from exc
            if not isinstance(manifest, dict):
                raise ReviewPackageError("审核交换包清单格式无效。")
            _validate_manifest_structure(manifest, set(entries), expected_kind)
            root_resolved = output_root.resolve()
            for name, info in entries.items():
                target = (output_root / name).resolve()
                if root_resolved not in target.parents:
                    raise ReviewPackageError("审核交换包包含不安全路径。")
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
    except zipfile.BadZipFile as exc:
        raise ReviewPackageError("文件不是有效的审核交换包。") from exc
    return _verify_extracted(output_root, expected_kind)

def _manifest_for(root: Path, *, kind: str, task_id: str, source_ledger_id: str) -> dict[str, Any]:
    files = []
    for path in sorted(item for item in root.rglob("*") if item.is_file() and item.name != "manifest.json"):
        files.append({
            "path": path.relative_to(root).as_posix(),
            "size": path.stat().st_size,
            "sha256": _sha256(path),
        })
    return {
        "format": "fire-defect-review-exchange",
        "format_version": FORMAT_VERSION,
        "kind": kind,
        "task_id": task_id,
        "source_ledger_id": source_ledger_id,
        "created_at": _now_iso(),
        "files": files,
    }


def _create_task_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA foreign_keys = ON;
        CREATE TABLE task_meta (key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE task_defects (
            source_defect_id INTEGER PRIMARY KEY,
            record_version TEXT NOT NULL,
            package_type TEXT, normalized_status TEXT, defect_level TEXT,
            inspection_date TEXT, inspector TEXT, building TEXT, floor TEXT,
            position TEXT, system_name TEXT, description TEXT NOT NULL, measure TEXT,
            responsible_name TEXT, responsible_unit TEXT, due_date TEXT,
            source_file TEXT, source_sheet TEXT, source_row INTEGER
        );
        CREATE TABLE task_attachments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_attachment_id INTEGER, source_defect_id INTEGER NOT NULL,
            photo_type TEXT NOT NULL, original_name TEXT, relative_path TEXT NOT NULL,
            size_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL,
            FOREIGN KEY (source_defect_id) REFERENCES task_defects(source_defect_id) ON DELETE CASCADE
        );
        CREATE TABLE task_feedback (
            source_defect_id INTEGER PRIMARY KEY,
            conclusion TEXT NOT NULL, comment TEXT, reviewer_name TEXT NOT NULL,
            reviewed_at TEXT NOT NULL, saved_at TEXT NOT NULL,
            FOREIGN KEY (source_defect_id) REFERENCES task_defects(source_defect_id) ON DELETE CASCADE
        );
        """
    )


def _database_tables(conn: sqlite3.Connection, required: set[str]) -> None:
    conn.execute("PRAGMA query_only = ON")
    if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ReviewPackageError("审核交换包数据库完整性检查未通过。")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ReviewPackageError("审核交换包数据库存在外键异常。")
    tables = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if not required <= tables:
        raise ReviewPackageError("审核交换包数据库缺少必要数据表。")


def _bounded_integer(value: Any, *, minimum: int, maximum: int, label: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ReviewPackageError(f"{label}无效。") from exc
    if number < minimum or number > maximum:
        raise ReviewPackageError(f"{label}超出限制。")
    return number


def _validate_task_database(
    conn: sqlite3.Connection,
    root: Path,
    manifest: dict[str, Any],
) -> tuple[dict[str, str], int]:
    _database_tables(
        conn,
        {"task_meta", "task_defects", "task_attachments", "task_feedback"},
    )
    meta = {str(key): str(value) for key, value in conn.execute("SELECT key,value FROM task_meta")}
    count = _bounded_integer(
        conn.execute("SELECT COUNT(*) FROM task_defects").fetchone()[0],
        minimum=1,
        maximum=MAX_TASK_RECORDS,
        label="审核记录数量",
    )
    if _bounded_integer(
        meta.get("record_count"),
        minimum=1,
        maximum=MAX_TASK_RECORDS,
        label="审核记录摘要",
    ) != count:
        raise ReviewPackageError("审核任务记录数量与摘要不一致。")
    if meta.get("task_id") != manifest.get("task_id") or meta.get("source_ledger_id") != manifest.get("source_ledger_id"):
        raise ReviewPackageError("审核任务数据库与清单不一致。")
    max_description, max_version = conn.execute(
        "SELECT COALESCE(MAX(LENGTH(description)),0), COALESCE(MAX(LENGTH(record_version)),0) FROM task_defects"
    ).fetchone()
    if int(max_description) > MAX_TEXT_LENGTH or int(max_version) > 128:
        raise ReviewPackageError("审核任务包含超长文本字段。")
    empty_description = conn.execute(
        "SELECT 1 FROM task_defects WHERE TRIM(COALESCE(description,''))='' LIMIT 1"
    ).fetchone()
    if empty_description is not None:
        raise ReviewPackageError("审核任务包含空问题描述。")
    attachment_count = _bounded_integer(
        conn.execute("SELECT COUNT(*) FROM task_attachments").fetchone()[0],
        minimum=0,
        maximum=MAX_TASK_ATTACHMENTS,
        label="审核照片数量",
    )
    root_resolved = root.resolve()
    for row in conn.execute(
        "SELECT source_defect_id,relative_path,size_bytes,sha256,photo_type FROM task_attachments"
    ):
        relative = str(row[1] or "")
        candidate = (root / relative).resolve()
        size = _bounded_integer(row[2], minimum=0, maximum=50 * 1024 * 1024, label="审核照片大小")
        digest = str(row[3] or "").lower()
        if (
            int(row[0] or 0) <= 0
            or not relative.startswith("photos/")
            or root_resolved not in candidate.parents
            or not candidate.is_file()
            or candidate.stat().st_size != size
            or len(digest) != 64
            or _sha256(candidate) != digest
            or len(str(row[4] or "")) > 50
        ):
            raise ReviewPackageError("审核任务照片记录无效。")
    if attachment_count and not any(str(item.get("path") or "").startswith("photos/") for item in manifest["files"]):
        raise ReviewPackageError("审核任务照片清单不完整。")
    return meta, count


def _validate_result_database(
    conn: sqlite3.Connection,
    manifest: dict[str, Any],
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    _database_tables(conn, {"result_meta", "review_results"})
    conn.row_factory = sqlite3.Row
    meta = {str(key): str(value) for key, value in conn.execute("SELECT key,value FROM result_meta")}
    count = _bounded_integer(
        conn.execute("SELECT COUNT(*) FROM review_results").fetchone()[0],
        minimum=1,
        maximum=MAX_TASK_RECORDS,
        label="审核结果数量",
    )
    if _bounded_integer(
        meta.get("result_count"),
        minimum=1,
        maximum=MAX_TASK_RECORDS,
        label="审核结果摘要",
    ) != count:
        raise ReviewPackageError("审核结果数量与摘要不一致。")
    if meta.get("task_id") != manifest.get("task_id") or meta.get("source_ledger_id") != manifest.get("source_ledger_id"):
        raise ReviewPackageError("审核结果数据库与清单不一致。")
    rows = [dict(row) for row in conn.execute("SELECT * FROM review_results ORDER BY source_defect_id")]
    for row in rows:
        conclusion = str(row.get("conclusion") or "")
        comment = str(row.get("comment") or "")
        reviewer = str(row.get("reviewer_name") or "")
        reviewed_at = str(row.get("reviewed_at") or "")
        if (
            int(row.get("source_defect_id") or 0) <= 0
            or len(str(row.get("record_version") or "")) > 128
            or conclusion not in REVIEW_CONCLUSIONS
            or (conclusion == "需修改" and not comment.strip())
            or len(comment) > 2000
            or not reviewer
            or len(reviewer) > 100
        ):
            raise ReviewPackageError("审核结果包包含无效字段。")
        try:
            datetime.strptime(reviewed_at, "%Y-%m-%d")
        except ValueError as exc:
            raise ReviewPackageError("审核结果日期格式无效。") from exc
    return meta, rows


def _zip_directory(root: Path, output: Path) -> Path:
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(item for item in root.rglob("*") if item.is_file()):
            archive.write(path, path.relative_to(root).as_posix())
    return output


# 审核任务包和结果包均采用独立数据库，不读写收件人的主台账。


def create_task_package(
    source_db: Path,
    attachment_root: Path,
    output_dir: Path,
    defect_ids: list[int],
    *,
    source_ledger_id: str,
    created_by: str,
    app_version: str,
) -> Path:
    ids = sorted({int(item) for item in defect_ids if int(item) > 0})
    if not ids:
        raise ReviewPackageError("请至少选择一条缺失记录。")
    if len(ids) > 1000:
        raise ReviewPackageError("单个审核任务最多包含 1000 条记录。")
    task_id = uuid.uuid4().hex
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="review-task-", dir=output_dir) as temporary:
        root = Path(temporary)
        photo_root = root / "photos"
        photo_root.mkdir(parents=True)
        task_db = root / TASK_DB_NAME
        task_conn = sqlite3.connect(task_db)
        _create_task_schema(task_conn)
        source_conn = sqlite3.connect(source_db)
        source_conn.row_factory = sqlite3.Row
        placeholders = ",".join("?" for _ in ids)
        rows = source_conn.execute(
            f"""
            SELECT d.*, p.name AS package_type,
                   (SELECT display_name FROM users WHERE id=d.responsible_user_id) AS responsible_name
            FROM defects d LEFT JOIN package_types p ON p.id=d.package_type_id
            WHERE d.id IN ({placeholders}) AND d.record_state='active'
            ORDER BY d.id
            """,
            ids,
        ).fetchall()
        if len(rows) != len(ids):
            source_conn.close()
            task_conn.close()
            raise ReviewPackageError("所选记录中包含不存在、已作废或已合并的记录，请刷新后重试。")
        meta = {
            "task_id": task_id,
            "source_ledger_id": source_ledger_id,
            "created_at": _now_iso(),
            "created_by": created_by,
            "app_version": app_version,
            "record_count": str(len(rows)),
        }
        task_conn.executemany("INSERT INTO task_meta(key,value) VALUES (?,?)", meta.items())
        fields = (
            "source_defect_id", "record_version", "package_type", "normalized_status", "defect_level",
            "inspection_date", "inspector", "building", "floor", "position", "system_name", "description",
            "measure", "responsible_name", "responsible_unit", "due_date", "source_file", "source_sheet", "source_row",
        )
        for row in rows:
            values = {
                "source_defect_id": row["id"],
                "record_version": row["updated_at"] or row["created_at"] or "",
                "package_type": row["package_type"] or "",
                "responsible_name": row["responsible_name"] or "",
            }
            values.update({key: row[key] for key in fields if key not in values})
            task_conn.execute(
                f"INSERT INTO task_defects({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",
                [values.get(key) for key in fields],
            )
            attachments = source_conn.execute("SELECT * FROM attachments WHERE defect_id=? ORDER BY id", (row["id"],)).fetchall()
            for attachment in attachments:
                stored = str(attachment["file_path"] or "")
                source_path = Path(stored)
                if not source_path.is_absolute():
                    parts = source_path.parts
                    if parts and parts[0].lower() == attachment_root.name.lower():
                        source_path = attachment_root.parent / source_path
                    else:
                        source_path = attachment_root / source_path
                try:
                    source_path = source_path.resolve()
                except OSError:
                    continue
                if not source_path.is_file() or attachment_root.resolve() not in source_path.parents:
                    continue
                directory = photo_root / f"编号-{int(row['id'])}"
                directory.mkdir(parents=True, exist_ok=True)
                target_name = f"{int(attachment['id']):06d}-{_safe_name(str(attachment['original_name'] or source_path.name))}"
                target = directory / target_name
                shutil.copy2(source_path, target)
                task_conn.execute(
                    """
                    INSERT INTO task_attachments(source_attachment_id,source_defect_id,photo_type,original_name,relative_path,size_bytes,sha256)
                    VALUES (?,?,?,?,?,?,?)
                    """,
                    (
                        attachment["id"], row["id"], attachment["photo_type"], attachment["original_name"] or source_path.name,
                        target.relative_to(root).as_posix(), target.stat().st_size, _sha256(target),
                    ),
                )
        source_conn.close()
        task_conn.commit()
        task_conn.close()
        manifest = _manifest_for(root, kind="task", task_id=task_id, source_ledger_id=source_ledger_id)
        _write_json(root / "manifest.json", manifest)
        output = output_dir / f"审核任务包-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{task_id[:8]}.zip"
        return _zip_directory(root, output)


def install_task_package(package_path: Path, task_root: Path) -> dict[str, Any]:
    task_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="review-import-", dir=task_root) as temporary:
        staged = Path(temporary)
        manifest = _extract_verified(package_path, staged, "task")
        task_id = manifest["task_id"]
        task_db = staged / TASK_DB_NAME
        if not task_db.is_file():
            raise ReviewPackageError("审核任务包缺少任务数据库。")
        # sqlite3.Connection 的上下文管理器只处理事务，不会关闭连接。
        # Windows 下未关闭的连接会锁住文件，导致后续移动任务目录失败。
        conn = sqlite3.connect(task_db)
        try:
            meta, count = _validate_task_database(conn, staged, manifest)
        except sqlite3.DatabaseError as exc:
            raise ReviewPackageError("审核任务数据库无效。") from exc
        finally:
            conn.close()
        target = task_root / task_id
        if target.exists():
            return {"task_id": task_id, "record_count": count, "already_exists": True}
        staged.rename(target)
        return {"task_id": task_id, "record_count": count, "already_exists": False}


def _task_path(task_root: Path, task_id: str) -> Path:
    if len(task_id) != 32 or any(character not in "0123456789abcdef" for character in task_id):
        raise ReviewPackageError("审核任务标识无效。")
    path = (task_root / task_id).resolve()
    if task_root.resolve() not in path.parents or not path.is_dir():
        raise ReviewPackageError("审核任务不存在。")
    return path


def list_tasks(task_root: Path) -> list[dict[str, Any]]:
    if not task_root.is_dir():
        return []
    result = []
    for directory in sorted((item for item in task_root.iterdir() if item.is_dir()), reverse=True):
        database = directory / TASK_DB_NAME
        if not database.is_file():
            continue
        try:
            with closing(sqlite3.connect(database)) as conn, conn:
                meta = dict(conn.execute("SELECT key,value FROM task_meta"))
                total = int(conn.execute("SELECT COUNT(*) FROM task_defects").fetchone()[0])
                reviewed = int(conn.execute("SELECT COUNT(*) FROM task_feedback").fetchone()[0])
            result.append({**meta, "record_count": total, "reviewed_count": reviewed})
        except sqlite3.DatabaseError:
            continue
    return result


def task_detail(task_root: Path, task_id: str) -> dict[str, Any]:
    root = _task_path(task_root, task_id)
    with closing(sqlite3.connect(root / TASK_DB_NAME)) as conn, conn:
        conn.row_factory = sqlite3.Row
        meta = dict(conn.execute("SELECT key,value FROM task_meta"))
        rows = conn.execute(
            """
            SELECT d.*, f.conclusion, f.comment, f.reviewer_name, f.reviewed_at,
                   (SELECT COUNT(*) FROM task_attachments a WHERE a.source_defect_id=d.source_defect_id) AS attachment_count
            FROM task_defects d LEFT JOIN task_feedback f ON f.source_defect_id=d.source_defect_id
            ORDER BY d.source_defect_id
            """
        ).fetchall()
    return {"meta": meta, "items": [dict(row) for row in rows]}


def task_item(task_root: Path, task_id: str, defect_id: int) -> dict[str, Any]:
    root = _task_path(task_root, task_id)
    with closing(sqlite3.connect(root / TASK_DB_NAME)) as conn, conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """
            SELECT d.*, f.conclusion, f.comment, f.reviewer_name, f.reviewed_at
            FROM task_defects d LEFT JOIN task_feedback f ON f.source_defect_id=d.source_defect_id
            WHERE d.source_defect_id=?
            """,
            (defect_id,),
        ).fetchone()
        if row is None:
            raise ReviewPackageError("审核任务记录不存在。")
        attachments = conn.execute(
            "SELECT id,photo_type,original_name,size_bytes FROM task_attachments WHERE source_defect_id=? ORDER BY id",
            (defect_id,),
        ).fetchall()
    return {"item": dict(row), "attachments": [dict(entry) for entry in attachments]}


def task_attachment_path(task_root: Path, task_id: str, attachment_id: int) -> tuple[Path, str]:
    root = _task_path(task_root, task_id)
    with closing(sqlite3.connect(root / TASK_DB_NAME)) as conn, conn:
        row = conn.execute("SELECT relative_path,original_name,sha256 FROM task_attachments WHERE id=?", (attachment_id,)).fetchone()
    if row is None:
        raise ReviewPackageError("审核任务照片不存在。")
    path = (root / row[0]).resolve()
    if root.resolve() not in path.parents or not path.is_file() or _sha256(path) != row[2]:
        raise ReviewPackageError("审核任务照片校验失败。")
    return path, str(row[1] or path.name)


def save_task_feedback(
    task_root: Path,
    task_id: str,
    defect_id: int,
    *,
    conclusion: str,
    comment: str,
    reviewer_name: str,
    reviewed_at: str,
) -> dict[str, Any]:
    conclusion = conclusion.strip()
    comment = comment.strip()
    reviewer_name = reviewer_name.strip()
    reviewed_at = reviewed_at.strip()
    if conclusion not in REVIEW_CONCLUSIONS:
        raise ReviewPackageError("审核结论无效。")
    if conclusion == "需修改" and not comment:
        raise ReviewPackageError("结论为“需修改”时必须填写审核意见。")
    if not reviewer_name or len(reviewer_name) > 100:
        raise ReviewPackageError("审核人不能为空且不能超过100个字符。")
    if not reviewed_at:
        reviewed_at = datetime.now().strftime("%Y-%m-%d")
    try:
        datetime.strptime(reviewed_at, "%Y-%m-%d")
    except ValueError as exc:
        raise ReviewPackageError("审核日期必须使用 YYYY-MM-DD。") from exc
    if len(comment) > 2000:
        raise ReviewPackageError("审核意见不能超过2000个字符。")
    root = _task_path(task_root, task_id)
    with closing(sqlite3.connect(root / TASK_DB_NAME)) as conn, conn:
        exists = conn.execute("SELECT 1 FROM task_defects WHERE source_defect_id=?", (defect_id,)).fetchone()
        if not exists:
            raise ReviewPackageError("审核任务记录不存在。")
        conn.execute(
            """
            INSERT INTO task_feedback(source_defect_id,conclusion,comment,reviewer_name,reviewed_at,saved_at)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(source_defect_id) DO UPDATE SET
                conclusion=excluded.conclusion,comment=excluded.comment,reviewer_name=excluded.reviewer_name,
                reviewed_at=excluded.reviewed_at,saved_at=excluded.saved_at
            """,
            (defect_id, conclusion, comment, reviewer_name, reviewed_at, _now_iso()),
        )
    return {
        "source_defect_id": defect_id,
        "conclusion": conclusion,
        "comment": comment,
        "reviewer_name": reviewer_name,
        "reviewed_at": reviewed_at,
    }


def create_result_package(task_root: Path, task_id: str, output_dir: Path) -> Path:
    root = _task_path(task_root, task_id)
    output_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / TASK_DB_NAME)) as source, source:
        source.row_factory = sqlite3.Row
        meta = dict(source.execute("SELECT key,value FROM task_meta"))
        rows = source.execute(
            """
            SELECT f.*, d.record_version FROM task_feedback f
            JOIN task_defects d ON d.source_defect_id=f.source_defect_id
            ORDER BY f.source_defect_id
            """
        ).fetchall()
    if not rows:
        raise ReviewPackageError("当前任务还没有可导出的审核结果。")
    with tempfile.TemporaryDirectory(prefix="review-result-", dir=output_dir) as temporary:
        staged = Path(temporary)
        result_db = staged / RESULT_DB_NAME
        with closing(sqlite3.connect(result_db)) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE result_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE review_results(
                    source_defect_id INTEGER PRIMARY KEY,
                    record_version TEXT NOT NULL,
                    conclusion TEXT NOT NULL,
                    comment TEXT,
                    reviewer_name TEXT NOT NULL,
                    reviewed_at TEXT NOT NULL,
                    saved_at TEXT NOT NULL
                );
                """
            )
            result_meta = {
                "task_id": task_id,
                "source_ledger_id": meta["source_ledger_id"],
                "created_at": _now_iso(),
                "result_count": str(len(rows)),
            }
            conn.executemany("INSERT INTO result_meta(key,value) VALUES (?,?)", result_meta.items())
            conn.executemany(
                "INSERT INTO review_results VALUES (?,?,?,?,?,?,?)",
                [
                    (
                        row["source_defect_id"], row["record_version"], row["conclusion"], row["comment"],
                        row["reviewer_name"], row["reviewed_at"], row["saved_at"],
                    )
                    for row in rows
                ],
            )
        manifest = _manifest_for(staged, kind="result", task_id=task_id, source_ledger_id=meta["source_ledger_id"])
        _write_json(staged / "manifest.json", manifest)
        output = output_dir / f"审核结果包-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{task_id[:8]}.zip"
        return _zip_directory(staged, output)


def read_result_package(package_path: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="review-result-read-") as temporary:
        root = Path(temporary)
        manifest = _extract_verified(package_path, root, "result")
        result_db = root / RESULT_DB_NAME
        if not result_db.is_file():
            raise ReviewPackageError("审核结果包缺少结果数据库。")
        try:
            with closing(sqlite3.connect(result_db)) as conn, conn:
                meta, rows = _validate_result_database(conn, manifest)
        except sqlite3.DatabaseError as exc:
            raise ReviewPackageError("审核结果数据库无效。") from exc
        return {"manifest": manifest, "meta": meta, "items": rows}
