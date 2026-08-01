"""PPTX 原生结构解析。

通过显式配置注入台账字段与校验规则，避免导入模块反向依赖 HTTP 入口。
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE


def configure_ppt_parser(context: dict[str, Any]) -> None:
    """注入与业务字段相关的纯函数和配置；调用方在程序启动时配置一次。"""
    globals().update(context)


PPT_META_KEYS = {"inspection_date", "inspector", "building", "floor", "position", "system_name", "defect_level", "responsible_unit", "contractor_name", "liaison_name", "rectifier_name", "suggestion", "responsible_user_name", "completion_time", "raw_status", "due_date"}
PPT_DESCRIPTION_WORDS = ["问题", "缺失", "缺陷", "异常", "损坏", "破损", "未", "无", "漏", "缺少", "缺", "故障", "失效", "堵塞", "遮挡", "占用", "无法", "过期", "脱落", "松动", "锈蚀", "压力不足", "异位", "报警", "喷淋", "消火栓", "消防", "阀", "信号阀", "水流指示器", "防火阀", "防火门", "闭门器", "风机", "水泵", "压力表", "控制柜", "主机", "声光", "手报", "广播", "烟感", "温感", "模块", "应急灯", "疏散指示", "灭火器"]
PPT_NAME_IGNORE_WORDS = {"消防", "巡检", "检查", "点检", "巡查", "缺失", "缺陷", "问题", "汇总", "台账", "报告", "整改", "闭环", "系统", "厂区", "车间", "楼层", "位置", "日期", "标题", "版本", "页面", "内容", "FAB"}


def normalize_ppt_line(value: Any) -> str:
    text = display_value(value).replace("\u3000", " ")
    text = re.sub(r"[\r\n\t\v\f]+", "；", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" \-—_：:")


def clean_ppt_description(value: str) -> str:
    text = normalize_ppt_line(value)
    text = re.sub(r"^([（(]?\d{1,3}[)）.、]|[①②③④⑤⑥⑦⑧⑨⑩]|[•·●◆■-])\s*", "", text)
    return text.strip()


def ppt_shape_iter(shapes: Any) -> Any:
    for shape in shapes:
        yield shape
        if getattr(shape, "shape_type", None) == MSO_SHAPE_TYPE.GROUP and hasattr(shape, "shapes"):
            yield from ppt_shape_iter(shape.shapes)


def ppt_text_lines_from_shapes(shapes: Any, include_tables: bool = False) -> list[str]:
    lines: list[str] = []
    for shape in ppt_shape_iter(shapes):
        if getattr(shape, "has_table", False):
            if include_tables:
                for row in shape.table.rows:
                    for cell in row.cells:
                        line = normalize_ppt_line(cell.text)
                        if line:
                            lines.append(line)
            continue
        if getattr(shape, "has_text_frame", False):
            for paragraph in shape.text_frame.paragraphs:
                line = normalize_ppt_line("".join(run.text for run in paragraph.runs) or paragraph.text)
                if line:
                    lines.append(line)
    return lines


def ppt_text_blocks_from_shapes(shapes: Any) -> list[dict[str, Any]]:
    """提取原生可编辑文字及其坐标；图片文字不做猜测，留给后续可选 OCR。"""
    blocks: list[dict[str, Any]] = []
    sequence = 0
    for shape in ppt_shape_iter(shapes):
        if getattr(shape, "has_table", False) or not getattr(shape, "has_text_frame", False):
            continue
        lines = [
            normalize_ppt_line("".join(run.text for run in paragraph.runs) or paragraph.text)
            for paragraph in shape.text_frame.paragraphs
        ]
        text = "；".join(line for line in lines if line)
        if not text:
            continue
        sequence += 1
        try:
            left, top = int(shape.left), int(shape.top)
            width, height = int(shape.width), int(shape.height)
        except (AttributeError, TypeError, ValueError):
            left = top = width = height = 0
        blocks.append({
            "id": sequence,
            "text": text,
            "lines": [line for line in lines if line],
            "left": left,
            "top": top,
            "width": width,
            "height": height,
        })
    return blocks


def ppt_field_key_from_label(text: str) -> str:
    """仅将短、明确的字段名识别为标签，避免把问题描述误作为字段名。"""
    normalized = normalize_text(normalize_ppt_line(text).rstrip("：:").strip())
    if len(normalized) > 24:
        return ""
    return str(ALIAS_INDEX.get(normalized) or "")


def ppt_layout_signature(blocks: list[dict[str, Any]], tables: list[list[list[str]]]) -> str:
    """版式指纹只保留字段标签和粗粒度坐标，不含人员、问题描述等业务数据。"""
    tokens: list[str] = []
    for block in blocks:
        key = ppt_field_key_from_label(block.get("text") or "")
        if key:
            tokens.append(f"text:{key}:{round(int(block.get('left') or 0) / 457200)}:{round(int(block.get('top') or 0) / 457200)}")
    for table in tables:
        for row_index, row in enumerate(table[:12]):
            for column_index, cell in enumerate(row[:12]):
                key = ppt_field_key_from_label(cell)
                if key:
                    tokens.append(f"table:{key}:{row_index}:{column_index}")
    payload = "|".join(sorted(set(tokens)))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest() if payload else ""


def ppt_spatial_field_candidates(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """匹配相邻的“标签框—内容框”，优先右侧，其次下方；未达到阈值不直接填台账。"""
    candidates: list[dict[str, Any]] = []
    labels = [(block, ppt_field_key_from_label(block.get("text") or "")) for block in blocks]
    for label, key in labels:
        if not key:
            continue
        lx, ly = int(label.get("left") or 0), int(label.get("top") or 0)
        lw, lh = max(1, int(label.get("width") or 0)), max(1, int(label.get("height") or 0))
        best: tuple[float, dict[str, Any], str] | None = None
        for candidate in blocks:
            if candidate is label or ppt_field_key_from_label(candidate.get("text") or ""):
                continue
            value = normalize_ppt_line(candidate.get("text") or "")
            if not value or len(value) > 1000:
                continue
            cx, cy = int(candidate.get("left") or 0), int(candidate.get("top") or 0)
            cw, ch = max(1, int(candidate.get("width") or 0)), max(1, int(candidate.get("height") or 0))
            label_mid_y, candidate_mid_y = ly + lh / 2, cy + ch / 2
            label_mid_x, candidate_mid_x = lx + lw / 2, cx + cw / 2
            # 右侧同一行：最可靠的常见键值排版。
            if cx >= lx + lw - max(120000, lw * 0.25) and abs(candidate_mid_y - label_mid_y) <= max(lh, ch, 220000):
                gap = max(0, cx - (lx + lw))
                score = 0.94 - min(gap / 9144000, 0.12)
                direction = "右侧内容框"
            # 下方同一列：适用于表单式页面。
            elif cy >= ly + lh - max(120000, lh * 0.25) and abs(candidate_mid_x - label_mid_x) <= max(lw, cw, 360000):
                gap = max(0, cy - (ly + lh))
                score = 0.89 - min(gap / 9144000, 0.12)
                direction = "下方内容框"
            else:
                continue
            if best is None or score > best[0]:
                best = (score, candidate, direction)
        if best and best[0] >= 0.78:
            score, candidate, direction = best
            candidates.append({
                "key": key,
                "value": normalize_ppt_line(candidate.get("text") or ""),
                "source": "相邻文字框",
                "confidence": round(score, 2),
                "evidence": f"字段标签“{normalize_ppt_line(label.get('text') or '')}”与{direction}匹配",
                "anchor": {"label": {name: int(label.get(name) or 0) for name in ("left", "top", "width", "height")}, "direction": direction},
            })
    return candidates


def ppt_location_candidates_from_description(description: str) -> list[dict[str, Any]]:
    """保留原问题描述全文，仅从明确位置表达补充结构化字段。"""
    text = normalize_ppt_line(description)
    if not text:
        return []
    result: list[dict[str, Any]] = []
    building_match = re.search(r"(FAB\s*\d+|[A-Za-z0-9一二三四五六七八九十]+栋|[A-Za-z0-9一二三四五六七八九十]+号楼)", text, flags=re.IGNORECASE)
    if building_match:
        result.append({"key": "building", "value": re.sub(r"\s+", "", building_match.group(1)).upper(), "source": "问题描述位置提取", "confidence": 0.88, "evidence": building_match.group(0), "anchor": {}})
    floor_match = re.search(r"(?<![A-Za-z0-9])(B\d+|\d{1,2}F|[一二三四五六七八九十]+层|地下\d+层)(?![A-Za-z0-9])", text, flags=re.IGNORECASE)
    if floor_match:
        result.append({"key": "floor", "value": floor_match.group(1).upper(), "source": "问题描述位置提取", "confidence": 0.87, "evidence": floor_match.group(0), "anchor": {}})
    position_match = re.search(r"(?:位置|地点|区域|房间|机房)\s*[:：]\s*([^；;，,。]{2,80})", text)
    if not position_match:
        position_match = re.search(r"((?:消防)?(?:泵房|机房|控制室|配电间|走道|通道|仓库|门口|平台|车间|区域))", text)
    if position_match:
        result.append({"key": "position", "value": normalize_ppt_line(position_match.group(1)), "source": "问题描述位置提取", "confidence": 0.87, "evidence": position_match.group(0), "anchor": {}})
    return result


def ppt_recognition_payload(candidates: list[dict[str, Any]], values: dict[str, str]) -> dict[str, dict[str, Any]]:
    """将候选值按置信度排序，输出给预览；低置信建议不改变 values。"""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in candidates:
        key = str(item.get("key") or "")
        value = normalize_ppt_line(item.get("value") or "")
        if key in FIELD_BY_KEY and value:
            grouped.setdefault(key, []).append({**item, "value": value, "confidence": float(item.get("confidence") or 0)})
    result: dict[str, dict[str, Any]] = {}
    for key, items in grouped.items():
        items.sort(key=lambda item: float(item["confidence"]), reverse=True)
        selected = items[0]
        current = normalize_ppt_line(values.get(key) or "")
        # 低置信仅显示建议；已有数据只记录候选，不静默覆盖。
        if not current and float(selected["confidence"]) >= 0.85:
            values[key] = selected["value"]
            current = selected["value"]
        matching = next((item for item in items if item["value"] == current), selected)
        result[key] = {
            "value": current or selected["value"],
            "source": matching.get("source") or "",
            "confidence": round(float(matching.get("confidence") or 0), 2),
            "evidence": str(matching.get("evidence") or ""),
            "candidates": [
                {"value": item["value"], "source": item.get("source") or "", "confidence": round(float(item.get("confidence") or 0), 2), "evidence": str(item.get("evidence") or "")}
                for item in items[:5]
            ],
            "anchor": matching.get("anchor") if isinstance(matching.get("anchor"), dict) else {},
        }
    return result

def ppt_slide_title(slide: Any) -> str:
    title_shape = getattr(slide.shapes, "title", None)
    if title_shape is not None and getattr(title_shape, "has_text_frame", False):
        return normalize_ppt_line(title_shape.text)
    lines = ppt_text_lines_from_shapes(slide.shapes, include_tables=False)
    return lines[0] if lines else ""


def ppt_table_values(shape: Any) -> list[list[str]]:
    return [[normalize_ppt_line(cell.text) for cell in row.cells] for row in shape.table.rows]


def collect_ppt_tables(shapes: Any) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    for shape in ppt_shape_iter(shapes):
        if getattr(shape, "has_table", False):
            values = ppt_table_values(shape)
            if any(any(cell for cell in row) for row in values):
                tables.append(values)
    return tables


def ppt_table_key_value_fields(table_rows: list[list[str]]) -> tuple[dict[str, str], dict[str, int], list[dict[str, str]]]:
    """识别PPT表格内“字段名-内容”结构，兼容两列纵表和一行多组字段。"""
    values: dict[str, str] = {}
    positions: dict[str, int] = {}
    conflicts: list[dict[str, str]] = []
    matched_pairs = 0
    for row in table_rows:
        index = 0
        while index < len(row):
            # 结构化表格优先使用精确表头，避免把普通数据误当字段名。
            key = ALIAS_INDEX.get(normalize_text(row[index]))
            if not key:
                index += 1
                continue
            end = index + 1
            parts: list[str] = []
            while end < len(row):
                if ALIAS_INDEX.get(normalize_text(row[end])):
                    break
                value = normalize_ppt_line(row[end])
                if value:
                    parts.append(value)
                end += 1
            value = "；".join(parts)
            if value:
                matched_pairs += 1
                previous = values.get(key)
                if previous and previous != value:
                    conflicts.append({"key": key, "previous": previous, "selected": value})
                elif not previous:
                    values[key] = value
                    positions[key] = index + 1
            index = max(end, index + 1)
    # 必须识别到问题描述和至少两个字段，才按键值表处理。
    if matched_pairs < 2 or not values.get("description"):
        return {}, {}, []
    return values, positions, conflicts

def collect_ppt_images(shapes: Any) -> list[dict[str, Any]]:
    images: list[dict[str, Any]] = []
    for shape in ppt_shape_iter(shapes):
        if getattr(shape, "shape_type", None) == MSO_SHAPE_TYPE.PICTURE and hasattr(shape, "image"):
            try:
                images.append({"blob": shape.image.blob, "ext": shape.image.ext or "png"})
            except Exception:
                continue
    return images


def find_date_candidate(text: str) -> tuple[str, bool, str]:
    normalized = normalize_ppt_line(text)
    patterns = [(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?", False), (r"(20\d{2})(\d{2})(\d{2})", False), (r"(?<!\d)(\d{1,2})月(\d{1,2})日?", True)]
    for pattern, inferred_year in patterns:
        match = re.search(pattern, normalized)
        if not match:
            continue
        try:
            if inferred_year:
                m, d = int(match.group(1)), int(match.group(2))
                date(2000, m, d)
                return "", True, match.group(0)
            y, m, d = int(match.group(1)), int(match.group(2)), int(match.group(3))
            return date(y, m, d).isoformat(), False, match.group(0)
        except ValueError:
            continue
    parsed, ok = parse_date_text(normalized)
    return (parsed, False, normalized) if ok and parsed else ("", False, "")


def extract_labeled_fields_from_line(line: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for field in STANDARD_FIELDS:
        key = field["key"]
        aliases = [field["label"], *field.get("aliases", [])]
        for alias in aliases:
            pattern = rf"(?:^|[，,；;\s]){re.escape(alias)}\s*[:：]\s*([^，,；;]+)"
            match = re.search(pattern, line, flags=re.IGNORECASE)
            if match:
                value = normalize_ppt_line(match.group(1))
                value = re.split(r"\s+[\u4e00-\u9fa5A-Za-z]{1,12}\s*[:：]", value, maxsplit=1)[0].strip()
                if value:
                    result[key] = value
                break
    return result


def extract_person_from_filename(file_stem: str) -> str:
    """文件名仅接受分隔符后的纯中文姓名段，避免把普通标题误当巡检人。"""
    for part in reversed(re.split(r"[-_—\s]+", normalize_ppt_line(file_stem))):
        candidate = part.strip()
        if re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", candidate) and candidate not in PPT_NAME_IGNORE_WORDS:
            return candidate
    return ""

def extract_person_from_text(text: str) -> str:
    """仅识别明确标签或“消防巡检+姓名”结构，不从普通中文短语猜人名。"""
    labeled = extract_labeled_fields_from_line(text)
    if labeled.get("inspector"):
        return labeled["inspector"]
    match = re.search(
        r"(?:消防巡检|消防检查|巡检记录|检查记录)\s*[:：]?\s*([\u4e00-\u9fa5]{2,4})(?=\s|$|[-—_|/])",
        text,
    )
    return match.group(1) if match else ""


def extract_ppt_context(texts: list[str], *, allow_unlabeled: bool = True) -> tuple[dict[str, str], list[dict[str, Any]]]:
    context: dict[str, str] = {}
    issues: list[dict[str, Any]] = []
    joined = " ".join(text for text in texts if text)
    for line in texts:
        for key, value in extract_labeled_fields_from_line(line).items():
            if key in PPT_META_KEYS and value:
                context[key] = value
    # 正文可能同时包含计划日期、整改日期；只有标题或文件名允许把无标签日期解释为巡检日期。
    if allow_unlabeled:
        date_text, inferred_year, raw_date = find_date_candidate(joined)
        if date_text and not context.get("inspection_date"):
            context["inspection_date"] = date_text
        if inferred_year:
            issues.append({"issue_type": "DATE_INFERRED_YEAR", "message": f"日期“{raw_date}”缺少年份，未自动填写日期。"})
        person = extract_person_from_text(joined)
        if person and not context.get("inspector"):
            context["inspector"] = person
    level_match = re.search(r"\b([ABCabc])\s*级", joined)
    if level_match and not context.get("defect_level"):
        context["defect_level"] = level_match.group(1).upper()
    if not context.get("building"):
        building_match = re.search(r"(FAB\s*\d+|[A-Za-z0-9一二三四五六七八九十]+栋|[A-Za-z0-9一二三四五六七八九十]+号楼)", joined, flags=re.IGNORECASE)
        if building_match:
            context["building"] = re.sub(r"\s+", "", building_match.group(1)).upper()
    if not context.get("floor"):
        floor_match = re.search(r"(?<![A-Za-z0-9])(B\d+|\d{1,2}F|[一二三四五六七八九十]+层|地下\d+层)(?![A-Za-z0-9])", joined, flags=re.IGNORECASE)
        if floor_match:
            context["floor"] = floor_match.group(1).upper()
    if not context.get("system_name"):
        for name in ["火灾报警", "消防水", "喷淋", "消火栓", "消防泵", "防排烟", "应急照明", "气体灭火", "灭火器"]:
            if name in joined:
                context["system_name"] = name
                break
    return context, issues


def merge_ppt_context(*contexts: dict[str, str]) -> dict[str, str]:
    merged: dict[str, str] = {}
    for context in contexts:
        for key, value in context.items():
            if key in PPT_META_KEYS and value:
                merged[key] = value
    return merged


def merge_ppt_context_with_sources(
    sources: list[tuple[str, dict[str, str]]],
) -> tuple[dict[str, str], dict[str, str], list[dict[str, str]]]:
    """按文件名、首页标题、本页标题、本页正文的顺序取值，并保留冲突和来源。"""
    merged: dict[str, str] = {}
    provenance: dict[str, str] = {}
    conflicts: list[dict[str, str]] = []
    for source_name, context in sources:
        for key, value in context.items():
            if key not in PPT_META_KEYS or not value:
                continue
            previous = merged.get(key)
            if previous and previous != value:
                conflicts.append({
                    "key": key,
                    "previous": previous,
                    "previous_source": provenance[key],
                    "selected": value,
                    "selected_source": source_name,
                })
            merged[key] = value
            provenance[key] = source_name
    return merged, provenance, conflicts


def ppt_values_from_mapping(row: list[str], mapping: dict[str, int], context: dict[str, str]) -> dict[str, str]:
    values = {key: "" for key in FIELD_KEYS}
    for key in FIELD_KEYS:
        col = mapping.get(key)
        if col and col <= len(row):
            values[key] = normalize_ppt_line(row[col - 1])
    for key, value in context.items():
        if key in values and not values.get(key):
            values[key] = value
    return values


def normalize_import_record_dates(values: dict[str, str], issues: list[dict[str, Any]], sheet: str, row: int) -> None:
    for key, label in [("inspection_date", "日期"), ("completion_time", "整改完成时间"), ("due_date", "计划完成日期")]:
        values[key], ok = parse_date_text(values.get(key))
        if not ok:
            issues.append({"sheet": sheet, "row": row, "issue_type": "DATE_PARSE", "message": f"{label}无法规范化: {values.get(key)}"})


def ppt_description_candidates(lines: list[str], title: str) -> list[str]:
    cleaned: list[str] = []
    for line in lines:
        text = clean_ppt_description(line)
        if not text or text == title:
            continue
        if extract_labeled_fields_from_line(text):
            continue
        if len(text) < 4:
            continue
        cleaned.append(text)
    numbered = [line for line in cleaned if re.match(r"^([（(]?\d{1,3}[)）.、]|[①②③④⑤⑥⑦⑧⑨⑩]|[•·●◆■-])", line)]
    if len(numbered) >= 2:
        return [clean_ppt_description(line) for line in numbered]
    significant = [line for line in cleaned if any(word in line for word in PPT_DESCRIPTION_WORDS)]
    if significant:
        return ["；".join(significant[:8])]
    return ["；".join(cleaned[:8])] if cleaned else []


def merge_slide_values(target: dict[str, str], source: dict[str, str], descriptions: list[str]) -> int:
    """把PPT表格/正文信息合并到本页唯一缺失记录。"""
    filled = 0
    for key, value in source.items():
        value = normalize_ppt_line(value)
        if not value:
            continue
        if key == "description":
            if value not in descriptions:
                descriptions.append(value)
            filled += 1
            continue
        if key in target and not target.get(key):
            target[key] = value
            filled += 1
    return filled


def pptx_rows(path: Path, mapping_override: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """PPT按“一页一条缺失”导入；本页标题、正文、表格和图片合并为同一条记录。"""
    overrides = normalize_mapping_override(mapping_override)
    presentation = Presentation(str(path))
    if len(presentation.slides) > MAX_PPT_SLIDES:
        raise ValueError(f"PPT 超过 {MAX_PPT_SLIDES} 页限制。")
    sheet_results: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    first_title = ppt_slide_title(presentation.slides[0]) if len(presentation.slides) else ""
    file_context, file_issues = extract_ppt_context([Path(path).stem])
    file_inspector = extract_person_from_filename(Path(path).stem)
    if file_inspector and not file_context.get("inspector"):
        file_context["inspector"] = file_inspector
    first_context, first_issues = extract_ppt_context([first_title])
    for issue in [*file_issues, *first_issues]:
        issue.setdefault("sheet", "PPT")
        issue.setdefault("row", None)
        issues.append(issue)

    for slide_index, slide in enumerate(presentation.slides, start=1):
        sheet_name = f"PPT第{slide_index}页"
        title = ppt_slide_title(slide)
        shape_count = sum(1 for _ in ppt_shape_iter(slide.shapes))
        if shape_count > MAX_PPT_SHAPES_PER_SLIDE:
            raise ValueError(f"{sheet_name}对象数量超过 {MAX_PPT_SHAPES_PER_SLIDE} 个限制。")
        text_blocks = ppt_text_blocks_from_shapes(slide.shapes)
        text_lines = ppt_text_lines_from_shapes(slide.shapes, include_tables=False)
        if sum(len(line) for line in text_lines) > MAX_PPT_TEXT_PER_SLIDE:
            raise ValueError(f"{sheet_name}文字内容过多，已停止解析。")
        title_context, title_issues = extract_ppt_context([title])
        body_lines = [line for line in text_lines if line != title]
        body_context, body_issues = extract_ppt_context(body_lines, allow_unlabeled=False)
        context, context_sources, context_conflicts = merge_ppt_context_with_sources([
            ("文件名", file_context),
            ("首页标题", first_context),
            ("本页标题", title_context),
            ("本页正文", body_context),
        ])
        images = collect_ppt_images(slide.shapes)
        if len(images) > MAX_PPT_IMAGES_PER_SLIDE:
            raise ValueError(f"{sheet_name}图片超过 {MAX_PPT_IMAGES_PER_SLIDE} 张限制。")
        tables = collect_ppt_tables(slide.shapes)
        layout_signature = ppt_layout_signature(text_blocks, tables)
        recognition_candidates: list[dict[str, Any]] = []
        for source_name, source_context, confidence in [
            ("文件名", file_context, 0.98),
            ("首页标题", first_context, 0.92),
            ("本页标题", title_context, 0.94),
            ("本页正文", body_context, 0.90),
        ]:
            for key, value in source_context.items():
                if key in FIELD_BY_KEY and value:
                    recognition_candidates.append({"key": key, "value": value, "source": source_name, "confidence": confidence, "evidence": value, "anchor": {}})
        recognition_candidates.extend(ppt_spatial_field_candidates(text_blocks))
        sheet_info = {
            "sheet": sheet_name,
            "header_row": None,
            "mapping": {},
            "headers": [],
            "data_rows": 0,
            "image_count": len(images),
            "source_title": title,
            "recognized_fields": [],
        }
        for issue in [*title_issues, *body_issues]:
            issue.setdefault("sheet", sheet_name)
            issue.setdefault("row", None)
            issues.append(issue)
        for conflict in context_conflicts:
            label = FIELD_BY_KEY.get(conflict["key"], {"label": conflict["key"]})["label"]
            issues.append({
                "sheet": sheet_name,
                "row": 1,
                "issue_type": "PPT_CONTEXT_CONFLICT",
                "message": (
                    f"{label}存在冲突：{conflict['previous_source']}为“{conflict['previous']}”，"
                    f"{conflict['selected_source']}为“{conflict['selected']}”；当前采用后者，请确认。"
                ),
            })
        inherited = [
            FIELD_BY_KEY[key]["label"]
            for key in ("inspection_date", "inspector")
            if context.get(key) and context_sources.get(key) in {"文件名", "首页标题"}
        ]
        if slide_index > 1 and inherited:
            issues.append({
                "sheet": sheet_name,
                "row": 1,
                "issue_type": "PPT_CONTEXT_INHERITED",
                "message": f"{'、'.join(inherited)}来自{context_sources.get('inspection_date') or context_sources.get('inspector')}，请确认适用于本页。",
            })

        values = {key: "" for key in FIELD_KEYS}
        descriptions: list[str] = []
        for line in text_lines:
            line_fields = extract_labeled_fields_from_line(line)
            merge_slide_values(values, line_fields, descriptions)
            for key, value in line_fields.items():
                recognition_candidates.append({"key": key, "value": value, "source": "本页正文" if key in PPT_META_KEYS else "同一文字框", "confidence": 0.97, "evidence": line, "anchor": {}})
        table_data_rows = 0

        for table_index, table_rows in enumerate(tables, start=1):
            override_mapping = overrides.get(sheet_name) or overrides.get("__all__")
            if not override_mapping:
                pair_values, pair_mapping, pair_conflicts = ppt_table_key_value_fields(table_rows)
                if pair_values:
                    merge_slide_values(values, pair_values, descriptions)
                    for key, value in pair_values.items():
                        recognition_candidates.append({"key": key, "value": value, "source": "PPT键值表", "confidence": 0.99, "evidence": f"第{table_index}个表格", "anchor": {}})
                    table_data_rows += 1
                    if not sheet_info["headers"]:
                        sheet_info["header_row"] = 1
                        sheet_info["mapping"] = pair_mapping
                        sheet_info["headers"] = table_rows[0]
                    for conflict in pair_conflicts:
                        label = FIELD_BY_KEY.get(conflict["key"], {"label": conflict["key"]})["label"]
                        issues.append({
                            "sheet": sheet_name,
                            "row": 1,
                            "issue_type": "PPT_CONTEXT_CONFLICT",
                            "message": f"{label}在本页表格中有不同内容：‘{conflict['previous']}’与‘{conflict['selected']}’；保留先出现的内容，请确认。",
                        })
                    continue
            header_row, mapping = find_header_row(table_rows)
            if header_row is None:
                for candidate_index, candidate_row in enumerate(table_rows[:5], start=1):
                    candidate_mapping: dict[str, int] = {}
                    for col_index, cell_value in enumerate(candidate_row, start=1):
                        key = match_header(cell_value)
                        if key and key not in candidate_mapping:
                            candidate_mapping[key] = col_index
                    if "description" in candidate_mapping:
                        header_row, mapping = candidate_index, candidate_mapping
                        break
            override_mapping = overrides.get(sheet_name) or overrides.get("__all__")
            if override_mapping:
                mapping = override_mapping
                header_row = header_row or 1
            if header_row is None:
                issues.append({"sheet": sheet_name, "row": None, "issue_type": "HEADER_NOT_FOUND", "message": f"第 {table_index} 个表格未找到可识别表头。"})
                continue
            if not sheet_info["headers"]:
                sheet_info["header_row"] = header_row
                sheet_info["mapping"] = mapping
                sheet_info["headers"] = table_rows[header_row - 1]
            for row in table_rows[header_row:]:
                row_values = ppt_values_from_mapping(row, mapping, context)
                if merge_slide_values(values, row_values, descriptions):
                    table_data_rows += 1
        if table_data_rows > 1:
            issues.append({"sheet": sheet_name, "row": 1, "issue_type": "PPT_PAGE_MERGED", "message": f"本页表格有 {table_data_rows} 行内容，已按“一页一条缺失”合并，请确认。"})

        spatial_description = next(
            (item.get("value") for item in recognition_candidates if item.get("key") == "description" and float(item.get("confidence") or 0) >= 0.85),
            "",
        )
        if spatial_description:
            descriptions = [normalize_ppt_line(spatial_description)]
        else:
            for desc in ppt_description_candidates(text_lines, title):
                if desc not in descriptions:
                    descriptions.append(desc)
        if descriptions:
            values["description"] = "；".join(descriptions[:8])
        for key, value in context.items():
            if key in values and not values.get(key):
                values[key] = value
        # 位置推断只补充空字段，永不改写问题描述全文。
        recognition_candidates.extend(ppt_location_candidates_from_description(values.get("description") or ""))
        for key, value in values.items():
            if value and key in FIELD_BY_KEY and not any(item.get("key") == key and item.get("value") == value for item in recognition_candidates):
                recognition_candidates.append({"key": key, "value": value, "source": "本页原生字段/表格", "confidence": 0.95, "evidence": value, "anchor": {}})
        recognition = ppt_recognition_payload(recognition_candidates, values)
        sheet_info["layout_signature"] = layout_signature
        sheet_info["recognized_fields"] = [
            {
                "key": field["key"],
                "label": field["label"],
                "value": values[field["key"]],
                "source": recognition.get(field["key"], {}).get("source") or (
                    context_sources.get(field["key"], "本页表格/字段")
                    if values[field["key"]] == context.get(field["key"])
                    else "本页表格/字段"
                ),
                "confidence": recognition.get(field["key"], {}).get("confidence", 0.95),
                "evidence": recognition.get(field["key"], {}).get("evidence", ""),
                "candidates": recognition.get(field["key"], {}).get("candidates", []),
            }
            for field in STANDARD_FIELDS
            if field["key"] in PPT_META_KEYS and values.get(field["key"])
        ]
        normalize_import_record_dates(values, issues, sheet_name, 1)

        if not is_data_record(values):
            if images:
                issues.append({"sheet": sheet_name, "row": None, "issue_type": "REQUIRED_FIELD", "message": "本页有图片但未识别到问题描述，未生成缺失记录。"})
            elif is_candidate_record(values):
                issues.append({"sheet": sheet_name, "row": 1, "issue_type": "REQUIRED_FIELD", "message": "缺少必填字段“问题描述”，该页不会入库。"})
            sheet_results.append(sheet_info)
            continue

        image_refs = [
            {
                "photo_type": "缺失照片",
                "field_key": "missing_photo",
                "image_index": index,
                "source_ref": f"{sheet_name} 图片{index}",
                "ambiguous": False,
            }
            for index in range(1, len(images) + 1)
        ]
        record = {
            "sheet": sheet_name,
            "row": 1,
            "values": values,
            "normalized_status": normalize_status(values.get("raw_status")),
            "images": image_refs,
            "fingerprint": record_fingerprint(values),
            "source_title": title,
            "recognition": {"fields": recognition, "layout_signature": layout_signature, "profile_matched": False},
        }
        records.append(record)
        sheet_info["data_rows"] = 1
        sheet_results.append(sheet_info)

    return sheet_results, records, issues


