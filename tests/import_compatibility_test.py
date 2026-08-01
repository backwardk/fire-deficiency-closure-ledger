from __future__ import annotations

import csv
import io
import tempfile
import zipfile
from pathlib import Path

from PIL import Image
from openpyxl import Workbook
from openpyxl.drawing.image import Image as ExcelImage

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app


def build_office_compatible_workbook(path: Path) -> None:
    """生成 Office/WPS 都使用的标准 OOXML 兼容样本。"""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "现场 缺失"
    sheet.merge_cells("A1:K1")
    sheet["A1"] = "2026年消防巡检缺失汇总"
    headers = ["序号", "巡检日期", "巡检人", "栋号", "楼层", "位置", "系统", "问题描述", "缺失等级", "缺失照片", "整改照片"]
    for column, value in enumerate(headers, start=1):
        sheet.cell(3, column, value)
    long_description = "防火门闭门器动作异常；" + "需要现场核对。" * 80
    values = [1, "2026/07/14", "测试人员", "FAB8", "2F", "东侧通道", "防排烟", long_description, "A", "", ""]
    for column, value in enumerate(values, start=1):
        sheet.cell(4, column, value)
    invalid = [2, "日期待定", "测试人员", "FAB8", "3F", "西侧通道", "消防报警", "", "B", "#VALUE!", ""]
    for column, value in enumerate(invalid, start=1):
        sheet.cell(5, column, value)

    image_a = path.with_name("兼容图片A.png")
    image_b = path.with_name("兼容图片B.png")
    Image.new("RGB", (96, 72), "#b93a32").save(image_a)
    Image.new("RGB", (96, 72), "#34758b").save(image_b)
    sheet.add_image(ExcelImage(str(image_a)), "J4")
    sheet.add_image(ExcelImage(str(image_b)), "K4")

    hidden = workbook.create_sheet("隐藏模板")
    for column, value in enumerate(headers, start=1):
        hidden.cell(1, column, value)
    hidden.cell(2, 8, "隐藏工作表记录")
    hidden.sheet_state = "hidden"
    workbook.save(path)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="missing-summary-compat-") as directory:
        root = Path(directory)
        workbook_path = root / "WPS Office兼容 样本.XLSX"
        build_office_compatible_workbook(workbook_path)
        app.validate_import_file(workbook_path, ".xlsx")
        sheets, records, issues = app.parse_source_file(workbook_path)
        assert len(sheets) == 2 and sheets[0]["included_default"] is True
        assert sheets[1]["hidden"] is True and sheets[1]["included_default"] is False
        assert len(records) == 2
        visible = next(record for record in records if record["sheet"] == "现场 缺失")
        assert visible["values"]["inspection_date"] == "2026-07-14"
        assert len(visible["images"]) == 2
        assert {image["photo_type"] for image in visible["images"]} == {"缺失照片", "整改照片"}
        issue_types = {issue["issue_type"] for issue in issues}
        assert {"REQUIRED_FIELD", "PHOTO_UNREADABLE"}.issubset(issue_types)

        csv_path = root / "UTF8-BOM兼容.csv"
        with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["检查时间", "检查人员", "建筑", "楼层", "缺陷内容", "风险等级"])
            writer.writerow(["2026-07-14", "测试人员", "FAB9", "1F", "消火栓箱标识缺失", "B"])
        csv_sheets, csv_records, _ = app.parse_source_file(csv_path)
        assert csv_sheets[0]["mapping_confidence"] == "certain"
        assert len(csv_records) == 1 and csv_records[0]["values"]["building"] == "FAB9"

        corrupt = root / "损坏文件.xlsx"
        corrupt.write_bytes(b"PK\x03\x04not-a-valid-zip")
        try:
            app.validate_import_file(corrupt, ".xlsx")
            raise AssertionError("损坏ZIP未被拒绝")
        except ValueError as exc:
            assert "压缩结构损坏" in str(exc)

        incomplete = root / "结构缺失.xlsx"
        with zipfile.ZipFile(incomplete, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types />")
        try:
            app.validate_import_file(incomplete, ".xlsx")
            raise AssertionError("结构缺失文件未被拒绝")
        except ValueError as exc:
            assert "内部结构不完整" in str(exc)

        encrypted = root / "加密或旧版.xlsx"
        encrypted.write_bytes(b"\xd0\xcf\x11\xe0" + b"0" * 64)
        try:
            app.validate_import_file(encrypted, ".xlsx")
            raise AssertionError("OLE文件未被拒绝")
        except ValueError as exc:
            assert "打开密码" in str(exc) and "旧版" in str(exc)

        groups = app.group_import_issues([
            {"sheet": "S1", "row": 3, "issue_type": "DATE_PARSE", "message": "日期错误"},
            {"sheet": "S1", "row": 4, "issue_type": "REQUIRED_FIELD", "message": "缺少描述"},
        ])
        assert groups[0]["severity"] == "error" and groups[0]["action"]
        assert groups[1]["severity"] == "warning" and groups[1]["action"]
    print("IMPORT_COMPATIBILITY_0_3_13_OK")


if __name__ == "__main__":
    main()