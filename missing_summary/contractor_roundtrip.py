from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any, Iterable


SOURCE_COMPARE_FIELDS = (
    "serial_no",
    "inspection_date",
    "inspector",
    "building",
    "floor",
    "position",
    "system_name",
    "description",
    "defect_level",
    "missing_photo",
)
RECTIFICATION_FIELDS = (
    "rectification_photo",
    "measure",
    "completion_time",
    "raw_status",
)

_EMPTY_MARKERS = {
    "",
    "-",
    "--",
    "/",
    "无",
    "暂无",
    "未填",
    "未填写",
    "未整改",
    "待整改",
    "未完成",
    "待处理",
    "#value!",
    "#ref!",
    "#n/a",
}
_NEGATIVE_STATUS_TOKENS = ("未完成", "未整改", "待整改", "整改中", "进行中", "待处理", "未关闭")
_POSITIVE_STATUS_TOKENS = ("已完成", "整改完成", "已整改", "已关闭", "完成", "关闭", "销项", "closed", "done")
_EXCEPTION_CANDIDATE_TOKENS = {
    "资料错误": ("资料错误", "记录错误", "填报错误", "误报"),
    "重复缺失": ("重复缺失", "重复项", "重复记录"),
    "现场已拆除或不再适用": ("现场已拆除", "设备已拆除", "点位已取消", "不再适用"),
    "无需实物整改": ("无需实物整改", "无需整改照片", "无需照片", "无需整改"),
}


def compact_text(value: Any) -> str:
    """用于匹配的保守文本标准化，不改变数据库中的原文。"""
    text = str(value or "").strip().casefold()
    for token in (" ", "\t", "\r", "\n", "_", "-", "/", "\\", "：", ":", "，", ",", "。", ".", "（", "）", "(", ")"):
        text = text.replace(token, "")
    return text


def meaningful_text(value: Any) -> bool:
    """判断整改字段是否真正填写；占位符和公式错误不算有效内容。"""
    text = str(value or "").strip()
    return text.casefold() not in _EMPTY_MARKERS


def positive_completion_status(value: Any) -> bool:
    """完成状态必须明确为正向结论，先排除“未完成”等否定词。"""
    text = compact_text(value)
    if not text or any(token in text for token in _NEGATIVE_STATUS_TOKENS):
        return False
    return any(token in text for token in _POSITIVE_STATUS_TOKENS)


def exception_closure_suggestion(value: Any) -> dict[str, Any]:
    """仅提示可能的例外结案原因；结果必须由工程师人工确认，绝不自动销项。"""
    text = compact_text(value)
    for reason_category, tokens in _EXCEPTION_CANDIDATE_TOKENS.items():
        for token in tokens:
            if compact_text(token) in text:
                return {
                    "candidate": True,
                    "reason_category": reason_category,
                    "matched_text": token,
                }
    return {"candidate": False, "reason_category": "", "matched_text": ""}


def rectification_completeness(values: dict[str, Any], valid_rectification_photo_count: int) -> dict[str, Any]:
    """判定整改证据是否可以送复查，不把包商填写的“完成”直接当作结案。

    照片、改善措施、完成状态和整改照片单元格文字都可以构成送复查证据；
    完成日期只作补充。否定状态及无照片例外原因不会被误判成普通整改证据。
    """
    photo_note = str(values.get("rectification_photo") or "").strip()
    measure = str(values.get("measure") or "").strip()
    raw_status = str(values.get("raw_status") or "").strip()
    has_photo = int(valid_rectification_photo_count or 0) > 0
    exception_text = "\n".join((photo_note, measure, raw_status))
    exception_suggestion = exception_closure_suggestion(exception_text) if exception_text and not has_photo else {
        "candidate": False,
        "reason_category": "",
        "matched_text": "",
    }

    def valid_text_evidence(value: str) -> bool:
        """仅接受有实际说明的文字；否定词和例外候选不送普通复查。"""
        compact = compact_text(value)
        if not meaningful_text(value) or any(token in compact for token in _NEGATIVE_STATUS_TOKENS):
            return False
        return not exception_closure_suggestion(value)["candidate"]

    sources: list[str] = []
    if has_photo:
        sources.append("整改照片")
    if valid_text_evidence(photo_note):
        sources.append("整改照片栏文字")
    if valid_text_evidence(measure):
        sources.append("改善措施")
    if valid_text_evidence(raw_status):
        sources.append("完成状态")
    has_text_evidence = any(source != "整改照片" for source in sources)
    if has_photo and has_text_evidence:
        evidence_type = "photo_and_text"
    elif has_photo:
        evidence_type = "photo"
    elif has_text_evidence:
        evidence_type = "text"
    else:
        evidence_type = "none"
    review_ready = evidence_type != "none" and not exception_suggestion["candidate"]
    has_any_input = has_photo or any(str(values.get(key) or "").strip() for key in ("rectification_photo", "measure", "completion_time", "raw_status"))
    missing_fields: list[str] = [] if review_ready else ["有效整改照片或整改说明"]
    supplementary_missing_fields = [] if meaningful_text(values.get("completion_time")) else ["整改完成时间（补充）"]
    completeness = "ready_review" if review_ready else ("incomplete" if has_any_input else "unrectified")
    evidence_summary = "、".join(sources) if sources else "未发现有效整改证据"
    return {
        "completeness": completeness,
        "missing_fields": missing_fields,
        "supplementary_missing_fields": supplementary_missing_fields,
        "valid_rectification_photo_count": int(valid_rectification_photo_count or 0),
        "rectification_photo_text": photo_note,
        "photo_text_only": bool(photo_note) and not has_photo,
        "evidence_type": evidence_type,
        "evidence_sources": sources,
        "evidence_summary": evidence_summary,
        "can_submit_review": review_ready,
        "exception_closure_candidate": exception_suggestion["candidate"],
        "suggested_reason_category": exception_suggestion["reason_category"],
        "exception_matched_text": exception_suggestion["matched_text"],
    }
def _field_similarity(left: Any, right: Any) -> float:
    a, b = compact_text(left), compact_text(right)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def candidate_score(values: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """给出可解释的相似度；位置冲突时不会仅凭描述自动匹配。"""
    description_similarity = _field_similarity(values.get("description"), candidate.get("description"))
    weighted = description_similarity * 0.55
    weights = {
        "building": 0.10,
        "floor": 0.07,
        "position": 0.13,
        "system_name": 0.10,
        "inspection_date": 0.05,
    }
    matched_fields: list[str] = []
    conflicting_fields: list[str] = []
    labels = {
        "building": "栋号",
        "floor": "楼层",
        "position": "位置",
        "system_name": "系统",
        "inspection_date": "日期",
    }
    comparable_weight = 0.55
    for key, weight in weights.items():
        left, right = compact_text(values.get(key)), compact_text(candidate.get(key))
        if left and right:
            comparable_weight += weight
            similarity = SequenceMatcher(None, left, right).ratio()
            weighted += similarity * weight
            if similarity >= 0.92:
                matched_fields.append(labels[key])
            elif similarity < 0.45:
                conflicting_fields.append(labels[key])
    score = weighted / comparable_weight if comparable_weight else 0.0
    return {
        "score": round(score, 4),
        "description_similarity": round(description_similarity, 4),
        "matched_fields": matched_fields,
        "conflicting_fields": conflicting_fields,
    }


def _as_dicts(rows: Iterable[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            result.append(dict(row))
        elif hasattr(row, "keys"):
            result.append({key: row[key] for key in row.keys()})
    return result


def match_return_record(
    record: dict[str, Any],
    baseline_rows: Iterable[Any],
    global_rows: Iterable[Any],
    *,
    fuzzy_threshold: float = 0.78,
) -> dict[str, Any]:
    """先匹配下发基线，再匹配全局台账；低置信结果只提示不自动更新。"""
    values = dict(record.get("values") or {})
    fingerprint = str(record.get("fingerprint") or "")
    baseline = _as_dicts(baseline_rows)
    global_items = _as_dicts(global_rows)

    exact_baseline = [
        candidate for candidate in baseline
        if fingerprint and fingerprint == str(candidate.get("record_fingerprint") or "")
    ]
    if exact_baseline:
        serial_no = compact_text(values.get("serial_no"))
        same_serial = [candidate for candidate in exact_baseline if serial_no and compact_text(candidate.get("serial_no")) == serial_no]
        same_row = [
            candidate for candidate in exact_baseline
            if str(candidate.get("source_sheet") or "") == str(record.get("sheet") or "")
            and int(candidate.get("source_row") or 0) == int(record.get("row") or 0)
        ]
        candidate = (same_serial or same_row or exact_baseline)[0]
        return {
            "match_type": "baseline_exact",
            "matched_defect_id": int(candidate["id"]),
            "score": 1.0,
            "candidates": [
                {"defect_id": int(item["id"]), "source": "baseline", "score": 1.0,
                 "description": str(item.get("description") or ""),
                 "building": str(item.get("building") or ""), "floor": str(item.get("floor") or ""),
                 "position": str(item.get("position") or ""), "matched_fields": [], "conflicting_fields": []}
                for item in exact_baseline[:5]
            ] if len(exact_baseline) > 1 else [],
        }

    def ranked(items: list[dict[str, Any]], source: str) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        for item in items:
            detail = candidate_score(values, item)
            if detail["description_similarity"] < 0.68:
                continue
            output.append(
                {
                    "defect_id": int(item["id"]),
                    "source": source,
                    "description": str(item.get("description") or ""),
                    "building": str(item.get("building") or ""),
                    "floor": str(item.get("floor") or ""),
                    "position": str(item.get("position") or ""),
                    **detail,
                }
            )
        return sorted(output, key=lambda item: (-item["score"], len(item["conflicting_fields"]), item["defect_id"]))

    baseline_ranked = ranked(baseline, "baseline")
    if baseline_ranked:
        top = baseline_ranked[0]
        # 疑似项必须人工确认；即使相似度很高，也不自动改写台账。
        if top["score"] >= fuzzy_threshold and len(top["conflicting_fields"]) <= 1:
            return {
                "match_type": "baseline_similar",
                "matched_defect_id": int(top["defect_id"]),
                "score": top["score"],
                "candidates": baseline_ranked[:5],
            }

    baseline_ids = {int(item["id"]) for item in baseline}
    outside = [item for item in global_items if int(item["id"]) not in baseline_ids]
    for candidate in outside:
        if fingerprint and fingerprint == str(candidate.get("record_fingerprint") or ""):
            return {
                "match_type": "global_exact",
                "matched_defect_id": int(candidate["id"]),
                "score": 1.0,
                "candidates": [],
            }
    global_ranked = ranked(outside, "global")
    if global_ranked and global_ranked[0]["score"] >= fuzzy_threshold and len(global_ranked[0]["conflicting_fields"]) <= 1:
        top = global_ranked[0]
        return {
            "match_type": "global_similar",
            "matched_defect_id": int(top["defect_id"]),
            "score": top["score"],
            "candidates": global_ranked[:5],
        }
    return {
        "match_type": "new",
        "matched_defect_id": None,
        "score": 0.0,
        "candidates": (baseline_ranked + global_ranked)[:5],
    }


def source_field_changes(values: dict[str, Any], candidate: dict[str, Any] | None) -> list[dict[str, str]]:
    """列出包商回传对原始 A:J 信息的改动，仅供核对，不直接覆盖。"""
    if not candidate:
        return []
    labels = {
        "serial_no": "序号",
        "inspection_date": "日期",
        "inspector": "巡检人",
        "building": "栋号",
        "floor": "楼层",
        "position": "位置",
        "system_name": "系统",
        "description": "问题描述",
        "defect_level": "缺失等级",
        "missing_photo": "缺失照片文字",
    }
    changes: list[dict[str, str]] = []
    for key in SOURCE_COMPARE_FIELDS:
        original = str(candidate.get(key) or "").strip()
        returned = str(values.get(key) or "").strip()
        if compact_text(original) != compact_text(returned):
            changes.append({"key": key, "label": labels[key], "original": original, "returned": returned})
    return changes