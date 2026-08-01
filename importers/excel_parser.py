from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Callable

import openpyxl


MAX_IMPORT_ROWS = 50_000
MAX_IMPORT_COLUMNS = 200
MAX_IMPORT_CELLS = 2_000_000
MAX_CELL_CHARACTERS = 10_000


class ExcelImportParser:
    """Excel/CSV保守解析器；业务规则通过构造参数注入，避免依赖主程序。"""

    def __init__(
        self,
        *,
        fields: list[dict[str, Any]],
        photo_fields: dict[str, str],
        normalize_text: Callable[[Any], str],
        display_value: Callable[[Any], str],
        parse_date_text: Callable[[Any], tuple[str, bool]],
        normalize_status: Callable[[Any], str],
        is_data_record: Callable[[dict[str, str]], bool],
        is_candidate_record: Callable[[dict[str, str]], bool],
        record_fingerprint: Callable[[dict[str, Any]], str],
    ) -> None:
        self.fields = fields
        self.field_by_key = {field["key"]: field for field in fields}
        self.field_keys = [field["key"] for field in fields]
        self.photo_fields = photo_fields
        self.normalize_text = normalize_text
        self.display_value = display_value
        self.parse_date_text = parse_date_text
        self.normalize_status = normalize_status
        self.is_data_record = is_data_record
        self.is_candidate_record = is_candidate_record
        self.record_fingerprint = record_fingerprint

    def checked_display(self, value: Any) -> str:
        """限制单元格文本长度，避免异常表格占用过多内存。"""
        text = self.display_value(value)
        if len(text) > MAX_CELL_CHARACTERS:
            raise ValueError(f"单元格文本超过 {MAX_CELL_CHARACTERS} 字限制。")
        return text

    def score_header_candidates(self, value: Any) -> list[dict[str, Any]]:
        text = self.normalize_text(value)
        if not text:
            return []
        best_by_key: dict[str, dict[str, Any]] = {}
        for field in self.fields:
            for alias in [field["label"], *field["aliases"]]:
                normalized_alias = self.normalize_text(alias)
                if not normalized_alias:
                    continue
                score, reason = 0, ""
                if text == normalized_alias:
                    score, reason = 100, "exact"
                elif len(normalized_alias) >= 2 and normalized_alias in text:
                    score, reason = 82, "alias_in_header"
                elif len(text) >= 2 and text in normalized_alias:
                    score, reason = 74, "header_in_alias"
                if score and (field["key"] not in best_by_key or score > best_by_key[field["key"]]["score"]):
                    best_by_key[field["key"]] = {"key": field["key"], "label": field["label"], "score": score, "reason": reason, "alias": alias}
        return sorted(best_by_key.values(), key=lambda item: (-item["score"], item["label"]))

    def analyze_header_rows(self, rows: list[list[Any]]) -> dict[str, Any]:
        best: dict[str, Any] | None = None
        for row_index, row in enumerate(rows[:30], start=1):
            columns: list[dict[str, Any]] = []
            exact_by_key: dict[str, list[int]] = {}
            for col_index, value in enumerate(row, start=1):
                candidates = self.score_header_candidates(value)
                exact = [item for item in candidates if item["score"] == 100]
                selected_key = exact[0]["key"] if len(exact) == 1 else None
                if selected_key:
                    exact_by_key.setdefault(selected_key, []).append(col_index)
                columns.append({"column": col_index, "header": self.checked_display(value), "candidates": candidates[:5], "selected_key": selected_key, "confidence": "certain" if selected_key else ("suspected" if candidates else "none")})
            conflicts = {key for key, indexes in exact_by_key.items() if len(indexes) > 1}
            mapping: dict[str, int] = {}
            for column in columns:
                key = column["selected_key"]
                if key in conflicts:
                    column["selected_key"] = None
                    column["confidence"] = "suspected"
                elif key:
                    mapping[key] = column["column"]
            candidate_columns = sum(1 for column in columns if column["candidates"])
            rank = (len(mapping), candidate_columns, 1 if "description" in mapping else 0, -row_index)
            candidate = {"header_row": row_index, "mapping": mapping, "mapping_candidates": columns, "conflicts": sorted(conflicts), "candidate_columns": candidate_columns, "rank": rank}
            if best is None or candidate["rank"] > best["rank"]:
                best = candidate
        if best is None or best["candidate_columns"] < 2:
            return {"header_row": None, "mapping": {}, "mapping_candidates": [], "conflicts": [], "mapping_confidence": "none"}
        certain = len(best["mapping"]) >= 3 and "description" in best["mapping"] and not best["conflicts"]
        best["mapping_confidence"] = "certain" if certain else "suspected"
        best.pop("rank", None)
        return best

    def find_header_row(self, rows: list[list[Any]]) -> tuple[int | None, dict[str, int]]:
        analysis = self.analyze_header_rows(rows)
        if analysis["mapping_confidence"] != "certain":
            return None, {}
        return analysis["header_row"], analysis["mapping"]

    def normalize_mapping_override(self, mapping_override: dict[str, Any] | None) -> dict[str, dict[str, int]]:
        normalized: dict[str, dict[str, int]] = {}
        if not mapping_override:
            return normalized
        for sheet, mapping in mapping_override.items():
            if not isinstance(mapping, dict):
                continue
            clean: dict[str, int] = {}
            for key, value in mapping.items():
                if key not in self.field_by_key:
                    continue
                try:
                    col = int(value)
                except (TypeError, ValueError):
                    continue
                if col > 0:
                    clean[key] = col
            if clean:
                normalized[str(sheet)] = clean
        return normalized

    def collect_image_map(self, ws: Any, header_row: int, mapping: dict[str, int]) -> dict[int, list[dict[str, Any]]]:
        image_map: dict[int, list[dict[str, Any]]] = {}
        photo_cols = {col: key for key, col in mapping.items() if key in self.photo_fields}
        for index, image in enumerate(getattr(ws, "_images", []), start=1):
            marker = getattr(getattr(image, "anchor", None), "_from", None)
            if marker is None:
                continue
            row_number, col_number = int(marker.row) + 1, int(marker.col) + 1
            if row_number <= header_row:
                continue
            photo_key = photo_cols.get(col_number)
            ambiguous = False
            if not photo_key:
                nearest = min(photo_cols.items(), key=lambda item: abs(item[0] - col_number), default=None)
                photo_key = nearest[1] if nearest and abs(nearest[0] - col_number) <= 1 else "missing_photo"
                ambiguous = True
            image_map.setdefault(row_number, []).append({"photo_type": self.photo_fields.get(photo_key, "缺失照片"), "field_key": photo_key, "image_index": index, "source_ref": f"{ws.title}!R{row_number}C{col_number}", "ambiguous": ambiguous, "anchor_row": row_number, "anchor_col": col_number})
        return image_map

    @staticmethod
    def attach_orphan_row_images(records: list[dict[str, Any]], image_map: dict[int, list[dict[str, Any]]], issues: list[dict[str, Any]], sheet_name: str) -> None:
        if not records:
            return
        by_row = {int(record["row"]): record for record in records}
        for anchor_row, refs in image_map.items():
            if anchor_row in by_row:
                continue
            nearest_row = min(by_row, key=lambda row: (abs(row - anchor_row), 0 if row <= anchor_row else 1))
            if abs(nearest_row - anchor_row) > 2:
                issues.append({"sheet": sheet_name, "row": anchor_row, "issue_type": "PHOTO_ROW_UNMATCHED", "message": "图片锚点附近没有有效缺失记录，图片不会入库。"})
                continue
            target = by_row[nearest_row]
            for ref in refs:
                ref["ambiguous"] = True
                ref["source_ref"] += f"→记录R{nearest_row}"
                target.setdefault("images", []).append(ref)
            issues.append({"sheet": sheet_name, "row": nearest_row, "issue_type": "PHOTO_ROW_INFERRED", "message": f"{len(refs)}张图片锚定在第{anchor_row}行，已暂时关联到第{nearest_row}行，请确认。"})

    def workbook_rows(self, path: Path, mapping_override: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        overrides = self.normalize_mapping_override(mapping_override)
        wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
        sheet_results: list[dict[str, Any]] = []
        all_records: list[dict[str, Any]] = []
        all_issues: list[dict[str, Any]] = []
        for ws in wb.worksheets:
            max_row = int(ws.max_row or 0)
            max_column = int(ws.max_column or 1)
            if max_row > MAX_IMPORT_ROWS or max_column > MAX_IMPORT_COLUMNS:
                raise ValueError(
                    f"工作表“{ws.title}”范围超过 {MAX_IMPORT_ROWS} 行或 {MAX_IMPORT_COLUMNS} 列限制。"
                )
            if max_row * max_column > MAX_IMPORT_CELLS:
                raise ValueError(f"工作表“{ws.title}”有效单元格范围过大。")
            raw_rows = [
                [cell.value for cell in row]
                for row in ws.iter_rows(
                    min_row=1,
                    max_row=min(max_row, 30),
                    max_col=max_column,
                )
            ]
            analysis = self.analyze_header_rows(raw_rows)
            header_row, mapping = analysis["header_row"], analysis["mapping"]
            override_mapping = overrides.get(ws.title) or overrides.get("__all__")
            confidence = analysis["mapping_confidence"]
            if override_mapping:
                mapping, header_row, confidence = override_mapping, header_row or 1, "manual"
            sheet_info = {"sheet": ws.title, "header_row": header_row, "mapping": mapping, "mapping_confidence": confidence, "mapping_candidates": analysis["mapping_candidates"], "mapping_conflicts": analysis["conflicts"], "headers": [], "data_rows": 0, "image_count": len(getattr(ws, "_images", [])), "hidden": ws.sheet_state != "visible", "included_default": ws.sheet_state == "visible" and confidence in {"certain", "manual"}, "invalid_records": []}
            if header_row is None:
                all_issues.append({"sheet": ws.title, "row": None, "issue_type": "HEADER_NOT_FOUND", "message": "未找到可识别的表头，需人工映射。"})
                sheet_results.append(sheet_info)
                continue
            sheet_info["headers"] = [self.checked_display(value) for value in raw_rows[header_row - 1]]
            if confidence == "suspected":
                all_issues.append({"sheet": ws.title, "row": header_row, "issue_type": "MAPPING_REVIEW_REQUIRED", "message": "表头存在疑似或冲突字段，默认不导入；请人工确认字段映射。"})
            image_map = self.collect_image_map(ws, header_row, mapping)
            start = len(all_records)
            for row_number in range(header_row + 1, (ws.max_row or header_row) + 1):
                values = {key: self.checked_display(ws.cell(row_number, mapping.get(key)).value if mapping.get(key) else None) for key in self.field_keys}
                for photo_key in self.photo_fields:
                    if values.get(photo_key, "").startswith("#"):
                        all_issues.append({"sheet": ws.title, "row": row_number, "issue_type": "PHOTO_UNREADABLE", "message": f"{self.photo_fields[photo_key]}不可读取，单元格值为 {values[photo_key]}。"})
                        values[photo_key] = ""
                if not self.is_data_record(values):
                    if self.is_candidate_record(values):
                        invalid_record = {
                            "sheet": ws.title,
                            "row": row_number,
                            "values": values,
                            "normalized_status": self.normalize_status(values.get("raw_status")),
                            "images": image_map.get(row_number, []),
                            "fingerprint": self.record_fingerprint(values),
                        }
                        sheet_info["invalid_records"].append(invalid_record)
                        all_issues.append({"sheet": ws.title, "row": row_number, "issue_type": "REQUIRED_FIELD", "message": "缺少必填字段“问题描述”，请修正后纳入或明确忽略。"})
                    continue
                values["inspection_date"], ok_date = self.parse_date_text(values.get("inspection_date"))
                values["completion_time"], ok_completion = self.parse_date_text(values.get("completion_time"))
                record = {"sheet": ws.title, "row": row_number, "values": values, "normalized_status": self.normalize_status(values.get("raw_status")), "images": image_map.get(row_number, []), "fingerprint": self.record_fingerprint(values)}
                all_records.append(record); sheet_info["data_rows"] += 1
                if not ok_date:
                    all_issues.append({"sheet": ws.title, "row": row_number, "issue_type": "DATE_PARSE", "message": f"日期无法规范化: {values.get('inspection_date')}"})
                if not ok_completion:
                    all_issues.append({"sheet": ws.title, "row": row_number, "issue_type": "DATE_PARSE", "message": f"整改完成时间无法规范化: {values.get('completion_time')}"})
            sheet_records = all_records[start:]
            invalid_anchor_rows = {int(item["row"]) for item in sheet_info["invalid_records"]}
            orphan_image_map = {row: refs for row, refs in image_map.items() if row not in invalid_anchor_rows}
            self.attach_orphan_row_images(sheet_records, orphan_image_map, all_issues, ws.title)
            for record in sheet_records:
                for ref in record.get("images", []):
                    if ref.get("ambiguous"):
                        all_issues.append({"sheet": ws.title, "row": record["row"], "issue_type": "PHOTO_ASSIGNMENT_REVIEW", "message": f"图片 {ref.get('source_ref')} 暂按缺失照片处理，请确认归属。"})
            sheet_results.append(sheet_info)
        wb.close()
        return sheet_results, all_records, all_issues

    def csv_rows(self, path: Path, mapping_override: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        overrides = self.normalize_mapping_override(mapping_override)
        raw_rows: list[list[str]] | None = None
        csv.field_size_limit(MAX_CELL_CHARACTERS * 4)
        for encoding in ("utf-8-sig", "gbk"):
            try:
                candidate_rows: list[list[str]] = []
                cell_count = 0
                with path.open("r", encoding=encoding, newline="") as stream:
                    for row_number, row in enumerate(csv.reader(stream), start=1):
                        if row_number > MAX_IMPORT_ROWS:
                            raise ValueError(f"CSV 超过 {MAX_IMPORT_ROWS} 行限制。")
                        if len(row) > MAX_IMPORT_COLUMNS:
                            raise ValueError(f"CSV 第 {row_number} 行超过 {MAX_IMPORT_COLUMNS} 列限制。")
                        if any(len(value) > MAX_CELL_CHARACTERS for value in row):
                            raise ValueError(f"CSV 第 {row_number} 行包含超长单元格。")
                        cell_count += len(row)
                        if cell_count > MAX_IMPORT_CELLS:
                            raise ValueError("CSV 单元格总数超过安全限制。")
                        candidate_rows.append(row)
                raw_rows = candidate_rows
                break
            except UnicodeDecodeError:
                continue
            except csv.Error as exc:
                raise ValueError(f"CSV 结构无效：{exc}") from exc
        if raw_rows is None:
            raise ValueError("CSV 不是有效的 UTF-8 或 GBK 文件。")
        analysis = self.analyze_header_rows(raw_rows)
        header_row, mapping = analysis["header_row"], analysis["mapping"]
        override_mapping = overrides.get("CSV") or overrides.get("__all__")
        confidence = analysis["mapping_confidence"]
        if override_mapping:
            mapping, header_row, confidence = override_mapping, header_row or 1, "manual"
        sheet_info = {"sheet": "CSV", "header_row": header_row, "mapping": mapping, "mapping_confidence": confidence, "mapping_candidates": analysis["mapping_candidates"], "mapping_conflicts": analysis["conflicts"], "headers": raw_rows[header_row - 1] if header_row else [], "data_rows": 0, "image_count": 0, "hidden": False, "included_default": confidence in {"certain", "manual"}, "invalid_records": []}
        records: list[dict[str, Any]] = []; issues: list[dict[str, Any]] = []
        if header_row is None:
            issues.append({"sheet": "CSV", "row": None, "issue_type": "HEADER_NOT_FOUND", "message": "未找到可识别的表头。"})
            return [sheet_info], records, issues
        if confidence == "suspected":
            issues.append({"sheet": "CSV", "row": header_row, "issue_type": "MAPPING_REVIEW_REQUIRED", "message": "表头存在疑似或冲突字段，默认不导入；请人工确认字段映射。"})
        for row_number, row in enumerate(raw_rows[header_row:], start=header_row + 1):
            values = {key: self.checked_display(row[col - 1]) if (col := mapping.get(key)) and col <= len(row) else "" for key in self.field_keys}
            for photo_key in self.photo_fields:
                if values.get(photo_key, "").startswith("#"):
                    issues.append({"sheet": "CSV", "row": row_number, "issue_type": "PHOTO_UNREADABLE", "message": f"{self.photo_fields[photo_key]}不可读取，单元格值为 {values[photo_key]}。"}); values[photo_key] = ""
            if not self.is_data_record(values):
                if self.is_candidate_record(values):
                    sheet_info["invalid_records"].append({"sheet": "CSV", "row": row_number, "values": values, "normalized_status": self.normalize_status(values.get("raw_status")), "images": [], "fingerprint": self.record_fingerprint(values)})
                    issues.append({"sheet": "CSV", "row": row_number, "issue_type": "REQUIRED_FIELD", "message": "缺少必填字段“问题描述”，请修正后纳入或明确忽略。"})
                continue
            values["inspection_date"], ok_date = self.parse_date_text(values.get("inspection_date")); values["completion_time"], ok_completion = self.parse_date_text(values.get("completion_time"))
            records.append({"sheet": "CSV", "row": row_number, "values": values, "normalized_status": self.normalize_status(values.get("raw_status")), "images": [], "fingerprint": self.record_fingerprint(values)})
            sheet_info["data_rows"] += 1
            if not ok_date or not ok_completion: issues.append({"sheet": "CSV", "row": row_number, "issue_type": "DATE_PARSE", "message": "日期字段无法规范化。"})
        return [sheet_info], records, issues
