"""台账查询纯逻辑：筛选、排序白名单与参数化 SQL，不处理 HTTP、权限或事务。"""
from __future__ import annotations

from typing import Any, Callable

RECORD_STATES = {"active", "void", "merged"}

def _filter_values(filters: dict[str, Any], key: str) -> list[Any]:
    """统一读取单值或多值筛选，兼容旧版接口参数。"""
    value = filters.get(key)
    if value in (None, "", []):
        return []
    return value if isinstance(value, list) else [value]


DEFECT_SORT_COLUMNS = {
    "id": "d.id",
    "status": "CASE d.normalized_status WHEN '新增' THEN 1 WHEN '整改中' THEN 2 WHEN '待复查' THEN 3 WHEN '已关闭' THEN 4 ELSE 9 END",
    "level": "CASE UPPER(d.defect_level) WHEN 'A' THEN 1 WHEN 'B' THEN 2 WHEN 'C' THEN 3 ELSE 9 END",
    "package": "COALESCE(p.name, '')",
    "location": "COALESCE(d.building, '') || ' ' || COALESCE(d.floor, '') || ' ' || COALESCE(d.position, '')",
    "system": "COALESCE(d.system_name, '')",
    "description": "COALESCE(d.description, '')",
    "responsible": "COALESCE((SELECT display_name FROM users su WHERE su.id=d.responsible_user_id), '')",
    "due_date": "COALESCE(d.due_date, '')",
    "inspection_date": "COALESCE(d.inspection_date, '')",
    "theme": "COALESCE(t.name, '')",
}



def defect_sort_clause(filters: dict[str, Any]) -> str:
    """只允许预设台账列排序，保证分页前排序结果稳定且不接受任意 SQL。"""
    key = str(filters.get("sort_by") or "id").strip()
    direction = "ASC" if str(filters.get("sort_direction") or "desc").lower() == "asc" else "DESC"
    column = DEFECT_SORT_COLUMNS.get(key, DEFECT_SORT_COLUMNS["id"])
    return f"{column} {direction}, d.id DESC"


def build_ledger_query(
    filters: dict[str, Any],
    *,
    theme_provider: Callable[[], list[dict[str, Any]]],
    include_order: bool = True,
) -> tuple[str, list[Any]]:
    where: list[str] = []
    params: list[Any] = []

    def add_in(column: str, key: str) -> None:
        values = _filter_values(filters, key)
        if not values:
            return
        where.append(f"{column} IN ({','.join('?' for _ in values)})")
        params.extend(values)

    def add_like_any(column: str, key: str) -> None:
        values = _filter_values(filters, key)
        if not values:
            return
        where.append("(" + " OR ".join(f"{column} LIKE ?" for _ in values) + ")")
        params.extend(f"%{value}%" for value in values)

    record_state = str(filters.get("record_state") or "active")
    if record_state != "all":
        if record_state not in RECORD_STATES:
            record_state = "active"
        where.append("d.record_state = ?")
        params.append(record_state)

    add_in("d.package_type_id", "package_type_id")
    add_in("d.normalized_status", "status")
    add_in("d.defect_level", "level")
    add_in("d.responsible_user_id", "responsible_user_id")
    add_in("d.defect_term_id", "term_id")
    theme_ids = _filter_values(filters, "theme_id")
    if theme_ids:
        available = {str(item["id"]): item for item in theme_provider()}
        choices: list[str] = []
        for theme_id in theme_ids:
            theme = available.get(str(theme_id))
            if not theme:
                continue
            keywords = [str(word).strip() for word in theme.get("keywords", []) if str(word).strip()]
            rule_condition = " OR ".join("d.description LIKE ?" for _ in keywords)
            if rule_condition:
                choices.append(f"(d.defect_theme_id = ? OR (d.defect_theme_id IS NULL AND COALESCE(d.theme_source,'') <> 'unclassified' AND ({rule_condition})))")
                params.append(int(theme_id))
                params.extend(f"%{word}%" for word in keywords)
            else:
                choices.append("d.defect_theme_id = ?")
                params.append(int(theme_id))
        if choices:
            where.append("(" + " OR ".join(choices) + ")")
    for key, column in {
        "serial_no": "d.serial_no",
        "inspector": "d.inspector",
        "building": "d.building",
        "floor": "d.floor",
        "position": "d.position",
        "system_name": "d.system_name",
        "description": "d.description",
        "responsible_unit": "d.responsible_unit",
        "contractor_name": "d.contractor_name",
        "liaison_name": "d.liaison_name",
        "rectifier_name": "d.rectifier_name",
        "suggestion": "d.suggestion",
        "measure": "d.measure",
        "raw_status": "d.raw_status",
        "source_file": "d.source_file",
    }.items():
        add_like_any(column, key)

    if filters.get("open"):
        where.append("d.normalized_status <> '已关闭'")
    if filters.get("overdue"):
        where.append("d.due_date <> '' AND d.due_date < date('now', 'localtime') AND d.normalized_status <> '已关闭'")
    for key, clause in {
        "date_from": "d.inspection_date >= ?",
        "date_to": "d.inspection_date <= ?",
        "due_from": "d.due_date >= ?",
        "due_to": "d.due_date <= ?",
        "completion_from": "substr(d.completion_time, 1, 10) >= ?",
        "completion_to": "substr(d.completion_time, 1, 10) <= ?",
    }.items():
        if filters.get(key):
            where.append(clause)
            params.append(filters[key])

    rectification_state = str(filters.get("rectification_state") or "")
    has_rectification_photo = "EXISTS (SELECT 1 FROM attachments fa WHERE fa.defect_id=d.id AND fa.photo_type='rectification')"
    if rectification_state == "unreturned":
        where.append("COALESCE(d.measure,'')='' AND COALESCE(d.completion_time,'')='' AND NOT " + has_rectification_photo)
    elif rectification_state == "missing_photo":
        where.append("NOT " + has_rectification_photo)
    elif rectification_state == "missing_measure":
        where.append("COALESCE(d.measure,'')=''")
    elif rectification_state == "complete":
        where.append("COALESCE(d.measure,'')<>'' AND " + has_rectification_photo)

    if filters.get("keyword"):
        columns = [
            "d.serial_no", "d.description", "d.position", "d.measure", "d.source_file",
            "d.inspector", "d.responsible_unit", "d.contractor_name", "d.liaison_name",
            "d.rectifier_name", "d.suggestion",
        ]
        where.append("(" + " OR ".join(f"{column} LIKE ?" for column in columns) + ")")
        keyword = f"%{filters['keyword']}%"
        params.extend([keyword] * len(columns))

    sql = " FROM defects d LEFT JOIN package_types p ON p.id = d.package_type_id LEFT JOIN defect_themes t ON t.id = d.defect_theme_id LEFT JOIN defect_terms dt ON dt.id = d.defect_term_id"
    if where:
        sql += " WHERE " + " AND ".join(where)
    if include_order:
        sql += " ORDER BY " + defect_sort_clause(filters)
    return sql, params


def parse_filters(query: dict[str, list[str]]) -> dict[str, Any]:
    """解析组合筛选；重复参数或逗号分隔值在同一字段内按“或”处理。"""
    filters: dict[str, Any] = {}
    multi_keys = {
        "package_type_id", "status", "level", "responsible_user_id", "theme_id", "term_id", "building", "floor",
        "system_name", "contractor_name", "responsible_unit", "inspector", "position",
        "serial_no", "description", "liaison_name", "rectifier_name", "suggestion", "measure",
        "raw_status", "source_file",
    }
    integer_keys = {"package_type_id", "responsible_user_id", "theme_id", "term_id"}
    keys = [
        "package_type_id", "status", "level", "theme_id", "term_id", "building", "floor", "position", "system_name",
        "serial_no", "date_from", "date_to", "inspector", "description", "keyword",
        "responsible_user_id", "responsible_unit", "contractor_name", "liaison_name",
        "rectifier_name", "suggestion", "measure", "due_from", "due_to", "completion_from",
        "completion_to", "raw_status", "source_file", "rectification_state", "overdue", "open",
        "record_state", "sort_by", "sort_direction",
    ]
    for key in keys:
        raw_values = query.get(key, [])
        values = [
            part.strip()
            for raw in raw_values
            for part in str(raw).replace("，", ",").split(",")
            if part.strip()
        ]
        if not values:
            continue
        if key in integer_keys:
            values = [int(value) for value in values if value.isdigit()]
            if not values:
                continue
        filters[key] = values if key in multi_keys else values[0]
    return filters

