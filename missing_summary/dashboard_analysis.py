"""总览趋势纯计算：不访问 HTTP、SQLite 或文件系统，便于独立回归。"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Any
import re
import sqlite3

def dashboard_date(value: Any) -> date | None:
    """读取台账日期；无效值不参与趋势，避免异常单元格扭曲时间轴。"""
    raw = str(value or "").strip()[:10]
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def shift_month(month_start: date, delta: int) -> date:
    """以月初为基准平移月份。"""
    month_index = month_start.year * 12 + month_start.month - 1 + delta
    return date(month_index // 12, month_index % 12 + 1, 1)


def build_dashboard_trend(
    records: list[dict[str, Any]],
    event_rows: list[sqlite3.Row] | dict[int, date],
    requested_window: str,
    requested_granularity: str = "auto",
) -> dict[str, Any]:
    """按范围和横轴颗粒度汇总新增、复查通过结案及期末未关闭存量。

    范围与横轴分开处理。旧版 ``8w`` 仍接受，确保已有链接和导出不失效；
    新界面只显示更容易理解的 2、4、12 周、3/6 个月和全部数据。
    """
    # 旧测试会传入 {缺失ID: 审核日期}，转换为最小事件以保持接口兼容。
    events: list[Any] = (
        [
            {"defect_id": defect_id, "event_type": "approve", "to_status": "已关闭", "created_at": closed_day.isoformat()}
            for defect_id, closed_day in event_rows.items()
        ]
        if isinstance(event_rows, dict)
        else event_rows
    )
    record_dates = {
        int(row["id"]): dashboard_date(row.get("inspection_date")) or dashboard_date(row.get("created_at"))
        for row in records
    }
    record_by_id = {int(row["id"]): row for row in records}
    closure_events = [
        event for event in events
        if str(event["event_type"] or "") in {"approve", "复查通过"}
        and str(event["to_status"] or "") == "已关闭"
        and dashboard_date(event["created_at"])
    ]
    activity_dates = [item for item in record_dates.values() if item] + [dashboard_date(event["created_at"]) for event in closure_events]
    allowed_windows = {"auto", "2w", "4w", "8w", "12w", "3m", "6m", "all"}
    requested = requested_window if requested_window in allowed_windows else "auto"
    requested_axis = requested_granularity if requested_granularity in {"auto", "week", "month"} else "auto"
    if not activity_dates:
        return {
            "requested_window": requested,
            "requested_granularity": requested_axis,
            "resolved_window": "empty",
            "granularity": "week",
            "range_label": "暂无有效日期",
            "items": [],
            "created": 0,
            "closed": 0,
            "net_change": 0,
        }

    earliest, latest = min(activity_dates), max(activity_dates)
    span_days = (latest - earliest).days
    if requested == "auto":
        granularity = (("week" if span_days <= 55 else "month") if requested_axis == "auto" else requested_axis)
        resolved = "actual_weeks" if granularity == "week" else "3m"
    elif requested == "all":
        # 全部数据按短周期周度、长周期月度展示；用户仍可手动切换横轴。
        granularity = (("week" if span_days <= 120 else "month") if requested_axis == "auto" else requested_axis)
        resolved = "actual_weeks" if granularity == "week" else "actual_months"
    else:
        granularity = ("week" if requested.endswith("w") else "month") if requested_axis == "auto" else requested_axis
        resolved = requested

    buckets: list[dict[str, Any]] = []
    if granularity == "week":
        last_start = latest - timedelta(days=latest.weekday())
        if resolved == "actual_weeks":
            first_start = earliest - timedelta(days=earliest.weekday())
        elif resolved in {"2w", "4w", "8w", "12w"}:
            count = {"2w": 2, "4w": 4, "8w": 8, "12w": 12}[resolved]
            first_start = last_start - timedelta(weeks=count - 1)
        else:
            # 按周显示月度范围时，从首月所在周起算，保证完整覆盖所选月份。
            months = 6 if resolved == "6m" else 3
            first_month = shift_month(date(latest.year, latest.month, 1), -(months - 1))
            first_start = first_month - timedelta(days=first_month.weekday())
        cursor = first_start
        while cursor <= last_start:
            end = cursor + timedelta(days=6)
            buckets.append({"start": cursor, "end": end, "label": f"{cursor.month}/{cursor.day}–{end.month}/{end.day}", "created": 0, "closed": 0})
            cursor += timedelta(weeks=1)
    else:
        last_start = date(latest.year, latest.month, 1)
        if resolved == "actual_months":
            first_start = date(earliest.year, earliest.month, 1)
            cursor = first_start
            while cursor <= last_start:
                end = shift_month(cursor, 1) - timedelta(days=1)
                buckets.append({"start": cursor, "end": end, "label": f"{cursor.year}-{cursor.month:02d}", "created": 0, "closed": 0})
                cursor = shift_month(cursor, 1)
        else:
            months = 6 if resolved == "6m" else 3
            first_start = shift_month(last_start, -(months - 1))
            for offset in range(months):
                start = shift_month(first_start, offset)
                end = shift_month(start, 1) - timedelta(days=1)
                buckets.append({"start": start, "end": end, "label": f"{start.year}-{start.month:02d}", "created": 0, "closed": 0})

    def add_to_bucket(day: date | None, key: str) -> None:
        if day is None:
            return
        for bucket in buckets:
            if bucket["start"] <= day <= bucket["end"]:
                bucket[key] += 1
                break

    for day in record_dates.values():
        add_to_bucket(day, "created")
    for event in closure_events:
        add_to_bucket(dashboard_date(event["created_at"]), "closed")

    # 以事件状态回放各周期末状态；旧数据没有事件时，退回当前状态。
    events_by_defect: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for event in events:
        defect_id = int(event["defect_id"])
        if defect_id in record_by_id and dashboard_date(event["created_at"]):
            events_by_defect[defect_id].append(event)
    for history in events_by_defect.values():
        history.sort(key=lambda event: str(event["created_at"] or ""))

    previous_backlog: int | None = None
    items: list[dict[str, Any]] = []
    for bucket in buckets:
        backlog = 0
        for defect_id, record_day in record_dates.items():
            if record_day is None or record_day > bucket["end"]:
                continue
            history = events_by_defect.get(defect_id, [])
            status = "新增"
            has_status_event = False
            for event in history:
                if dashboard_date(event["created_at"]) > bucket["end"]:
                    break
                target = str(event["to_status"] or "").strip()
                if target:
                    status = target
                    has_status_event = True
            if not has_status_event:
                status = str(record_by_id[defect_id].get("normalized_status") or "新增")
            if status != "已关闭":
                backlog += 1
        rate = None if previous_backlog in {None, 0} else round((backlog - previous_backlog) / previous_backlog * 100, 1)
        items.append({
            "label": bucket["label"], "start": bucket["start"].isoformat(), "end": bucket["end"].isoformat(),
            "created": bucket["created"], "closed": bucket["closed"],
            "net_change": bucket["created"] - bucket["closed"],
            "backlog": backlog, "backlog_change_rate": rate,
        })
        previous_backlog = backlog

    range_label = (
        f"{buckets[0]['start'].month}/{buckets[0]['start'].day}—{buckets[-1]['end'].month}/{buckets[-1]['end'].day}"
        if granularity == "week"
        else f"{buckets[0]['start'].year}-{buckets[0]['start'].month:02d}—{buckets[-1]['end'].year}-{buckets[-1]['end'].month:02d}"
    )
    created = sum(item["created"] for item in items)
    closed = sum(item["closed"] for item in items)
    return {
        "requested_window": requested, "requested_granularity": requested_axis,
        "resolved_window": resolved, "granularity": granularity,
        "range_label": range_label, "items": items, "created": created, "closed": closed,
        "net_change": created - closed,
    }


DASHBOARD_KEYWORD_STOPWORDS = {
    "缺失", "问题", "整改", "现场", "照片", "情况", "存在", "相关", "进行", "完成", "需要", "应当", "可以", "要求", "位置", "内容", "表格", "检查", "发现", "未整改", "已整改", "无照片", "整改照片", "型卡",
}
DASHBOARD_PROTECTED_COMPONENT_PATTERN = re.compile(r"[A-Za-z]型卡")
