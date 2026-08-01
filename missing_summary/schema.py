from __future__ import annotations

import sqlite3


ROLES = ("admin", "engineer", "guest")
WORKFLOW_STATUSES = ("新增", "整改中", "待复查", "已关闭")
SCHEMA_VERSION = 14


USER_COLUMNS = {
    "registration_requested_at": "TEXT",
}


DEFECT_COLUMNS = {
    "record_fingerprint": "TEXT",
    "responsible_user_id": "INTEGER",
    "responsible_unit": "TEXT",
    "contractor_name": "TEXT",
    "liaison_name": "TEXT",
    "rectifier_name": "TEXT",
    "suggestion": "TEXT",
    "due_date": "TEXT",
    "submitted_by_user_id": "INTEGER",
    "reviewer_user_id": "INTEGER",
    "reviewed_at": "TEXT",
    "review_note": "TEXT",
    "updated_at": "TEXT",
    "record_state": "TEXT NOT NULL DEFAULT 'active'",
    "void_reason": "TEXT",
    "voided_by_user_id": "INTEGER",
    "voided_at": "TEXT",
    "merged_into_id": "INTEGER",
    "merge_reason": "TEXT",
    "merged_by_user_id": "INTEGER",
    "merged_at": "TEXT",
    "source_baseline_json": "TEXT",
    "baseline_kind": "TEXT",
    # 缺失主题用于分析口径；原问题描述仍是唯一原始事实。
    "defect_theme_id": "INTEGER",
    "theme_source": "TEXT",
    "theme_confirmed_at": "TEXT",
    "theme_rule_version": "TEXT",
    "defect_term_id": "INTEGER",
    "term_source": "TEXT",
    "term_confirmed_at": "TEXT",
}

IMPORT_BATCH_COLUMNS = {
    "file_sha256": "TEXT",
    "file_size": "INTEGER NOT NULL DEFAULT 0",
    "imported_by_user_id": "INTEGER",
    "import_mode": "TEXT NOT NULL DEFAULT 'initial'",
    "contractor_name": "TEXT",
    "baseline_batch_id": "INTEGER",
}

ATTACHMENT_COLUMNS = {
    "uploaded_by_user_id": "INTEGER",
    "size_bytes": "INTEGER NOT NULL DEFAULT 0",
    "sha256": "TEXT",
}

PACKAGE_TYPE_COLUMNS = {
    "active": "INTEGER NOT NULL DEFAULT 1",
}

DEFECT_EVENT_COLUMNS = {
    "actor_username": "TEXT",
    "actor_display_name": "TEXT",
    "actor_role": "TEXT",
    "metadata_json": "TEXT",
}


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = _column_names(conn, table)
    for name, declaration in columns.items():
        if name not in existing:
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {declaration}')


def migrate(conn: sqlite3.Connection) -> None:
    """执行可重复运行的兼容迁移。"""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            display_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_login_at TEXT
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_hash TEXT NOT NULL UNIQUE,
            csrf_token TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS guest_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_hash TEXT NOT NULL UNIQUE,
            csrf_token TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            action TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT,
            before_json TEXT,
            after_json TEXT,
            detail TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS defect_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            defect_id INTEGER NOT NULL,
            user_id INTEGER,
            event_type TEXT NOT NULL,
            from_status TEXT,
            to_status TEXT,
            note TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (defect_id) REFERENCES defects(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS lookup_values (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            value TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(category, value COLLATE NOCASE)
        );

        CREATE TABLE IF NOT EXISTS defect_themes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            keywords_json TEXT NOT NULL DEFAULT '[]',
            active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS defect_terms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            theme_id INTEGER NOT NULL,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            aliases_json TEXT NOT NULL DEFAULT '[]',
            active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (theme_id) REFERENCES defect_themes(id)
        );
        CREATE TABLE IF NOT EXISTS import_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            version INTEGER NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            file_name TEXT NOT NULL,
            file_path TEXT NOT NULL,
            file_sha256 TEXT NOT NULL,
            definition_json TEXT NOT NULL,
            created_by_user_id INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(name COLLATE NOCASE, version),
            UNIQUE(file_sha256),
            FOREIGN KEY (created_by_user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS user_preferences (
            user_id INTEGER NOT NULL,
            key TEXT NOT NULL,
            value_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(user_id, key),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS external_review_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            defect_id INTEGER NOT NULL,
            conclusion TEXT NOT NULL,
            comment TEXT,
            reviewer_name TEXT NOT NULL,
            reviewed_at TEXT NOT NULL,
            source_record_version TEXT NOT NULL,
            result_saved_at TEXT,
            imported_by_user_id INTEGER,
            imported_at TEXT NOT NULL,
            UNIQUE(task_id, defect_id),
            FOREIGN KEY (defect_id) REFERENCES defects(id) ON DELETE CASCADE,
            FOREIGN KEY (imported_by_user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS contractor_baseline_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            baseline_batch_id INTEGER NOT NULL,
            defect_id INTEGER NOT NULL,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL,
            record_fingerprint TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(baseline_batch_id, source_sheet, source_row),
            FOREIGN KEY (baseline_batch_id) REFERENCES import_batches(id) ON DELETE CASCADE,
            FOREIGN KEY (defect_id) REFERENCES defects(id)
        );
        CREATE TABLE IF NOT EXISTS contractor_return_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            return_batch_id INTEGER NOT NULL,
            baseline_batch_id INTEGER NOT NULL,
            defect_id INTEGER,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL,
            match_type TEXT NOT NULL,
            decision TEXT NOT NULL,
            completeness TEXT NOT NULL,
            before_json TEXT,
            returned_json TEXT,
            changed_fields_json TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (return_batch_id) REFERENCES import_batches(id) ON DELETE CASCADE,
            FOREIGN KEY (baseline_batch_id) REFERENCES import_batches(id),
            FOREIGN KEY (defect_id) REFERENCES defects(id)
        );
        """
    )
    _ensure_columns(conn, "users", USER_COLUMNS)
    _ensure_columns(conn, "package_types", PACKAGE_TYPE_COLUMNS)
    _ensure_columns(conn, "defects", DEFECT_COLUMNS)
    _ensure_columns(conn, "import_batches", IMPORT_BATCH_COLUMNS)
    _ensure_columns(conn, "attachments", ATTACHMENT_COLUMNS)
    _ensure_columns(conn, "defect_events", DEFECT_EVENT_COLUMNS)
    conn.executescript(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token_hash);
        CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_guest_sessions_token ON guest_sessions(token_hash);
        CREATE INDEX IF NOT EXISTS idx_guest_sessions_expiry ON guest_sessions(expires_at);
        CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_events_defect ON defect_events(defect_id, id);
        CREATE INDEX IF NOT EXISTS idx_defects_fingerprint ON defects(record_fingerprint);
        CREATE INDEX IF NOT EXISTS idx_defects_due_date ON defects(due_date);
        CREATE INDEX IF NOT EXISTS idx_defects_responsible ON defects(responsible_user_id);
        CREATE INDEX IF NOT EXISTS idx_defects_record_state ON defects(record_state, id DESC);
        CREATE INDEX IF NOT EXISTS idx_defects_merged_into ON defects(merged_into_id);
        CREATE INDEX IF NOT EXISTS idx_defects_theme ON defects(defect_theme_id, record_state);
        CREATE INDEX IF NOT EXISTS idx_defect_themes_active ON defect_themes(active, sort_order, name);
        CREATE INDEX IF NOT EXISTS idx_defect_terms_theme ON defect_terms(theme_id, active, sort_order, name);
        CREATE INDEX IF NOT EXISTS idx_defects_term ON defects(defect_term_id, record_state);
        CREATE INDEX IF NOT EXISTS idx_import_templates_active ON import_templates(active, name, version DESC);
        CREATE INDEX IF NOT EXISTS idx_lookup_category
            ON lookup_values(category, active, sort_order, value);
        CREATE INDEX IF NOT EXISTS idx_user_preferences
            ON user_preferences(user_id, key);
        CREATE INDEX IF NOT EXISTS idx_external_review_defect
            ON external_review_feedback(defect_id, id DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_import_file_hash
            ON import_batches(file_sha256) WHERE file_sha256 IS NOT NULL AND file_sha256 <> '';        CREATE INDEX IF NOT EXISTS idx_import_mode
            ON import_batches(import_mode, imported_at DESC);
        CREATE INDEX IF NOT EXISTS idx_baseline_items_batch
            ON contractor_baseline_items(baseline_batch_id, source_sheet, source_row);
        CREATE INDEX IF NOT EXISTS idx_baseline_items_defect
            ON contractor_baseline_items(defect_id, id DESC);        CREATE INDEX IF NOT EXISTS idx_return_items_batch
            ON contractor_return_items(return_batch_id, source_sheet, source_row);
        CREATE INDEX IF NOT EXISTS idx_return_items_defect
            ON contractor_return_items(defect_id, id DESC);
        """
    )
    conn.execute(
        """
        UPDATE defects
        SET normalized_status = CASE
            WHEN normalized_status IN ('已完成', '完成', '关闭') THEN '已关闭'
            WHEN normalized_status IN ('整改中', '处理中') THEN '整改中'
            WHEN normalized_status = '待复查' THEN '待复查'
            ELSE '新增'
        END
        WHERE normalized_status NOT IN ('新增', '整改中', '待复查', '已关闭')
        """
    )
    conn.execute(
        "UPDATE defects SET updated_at = COALESCE(updated_at, created_at)"
    )
    conn.execute("UPDATE users SET role = 'engineer' WHERE role = 'reviewer'")
    conn.execute("UPDATE users SET role = 'guest' WHERE role = 'viewer'")
    # 旧流程事件没有身份快照，升级时以当前用户资料回填；新事件在写入当刻固定身份。
    conn.execute(
        """
        UPDATE defect_events
        SET actor_username = COALESCE(actor_username, (SELECT username FROM users WHERE id = defect_events.user_id)),
            actor_display_name = COALESCE(actor_display_name, (SELECT display_name FROM users WHERE id = defect_events.user_id)),
            actor_role = COALESCE(actor_role, (SELECT role FROM users WHERE id = defect_events.user_id))
        WHERE user_id IS NOT NULL
          AND (actor_username IS NULL OR actor_display_name IS NULL OR actor_role IS NULL)
        """
    )
    conn.execute(
        "INSERT OR REPLACE INTO schema_migrations(version, applied_at) VALUES (?, datetime('now'))",
        (SCHEMA_VERSION,),
    )
