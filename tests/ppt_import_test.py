from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image
from pptx import Presentation
from pptx.util import Inches

import app


def add_table_defect(slide, row_values):
    table = slide.shapes.add_table(2, 7, Inches(0.5), Inches(1.3), Inches(9.0), Inches(1.0)).table
    headers = ["栋号", "楼层", "系统", "问题描述", "缺失等级", "责任单位", "计划完成日期"]
    for col, value in enumerate(headers):
        table.cell(0, col).text = value
    for col, value in enumerate(row_values):
        table.cell(1, col).text = value


def build_sample_pptx(path: Path) -> None:
    prs = Presentation()
    image_path = path.with_suffix('.png')
    Image.new('RGB', (80, 60), '#cc3333').save(image_path)

    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "2026.07.07 消防巡检 张三 FAB2"
    add_table_defect(slide, ["A栋", "2F", "喷淋", "末端试水装置标识缺失", "A", "机电维保", "2026/07/12"])
    slide.shapes.add_picture(str(image_path), Inches(0.5), Inches(3.1), width=Inches(1.2))

    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "2026.07.08 消防巡检 李四 B栋"
    box = slide.shapes.add_textbox(Inches(0.5), Inches(1.3), Inches(8.0), Inches(1.2))
    box.text_frame.text = "问题描述：消火栓箱门玻璃破损\n楼层：1F\n系统：消火栓\n缺失等级：B\n责任单位：厂务\n计划完成日期：2026年7月15日"
    slide.shapes.add_picture(str(image_path), Inches(0.5), Inches(3.1), width=Inches(1.2))

    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "FAB3 3F 火灾报警 点检人：王五 检查时间：2026.07.09"
    box = slide.shapes.add_textbox(Inches(0.5), Inches(1.3), Inches(8.0), Inches(1.2))
    box.text_frame.text = "缺陷内容：手报按钮外壳破损\n风险等级：A\n整改厂商：消防维保\n目标完成日期：2026-07-16"
    prs.save(path)


def build_merged_table_pptx(path: Path) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "2026.07.09 消防巡检 王五 C栋"
    table = slide.shapes.add_table(3, 2, Inches(0.5), Inches(1.3), Inches(8.0), Inches(1.2)).table
    table.cell(0, 0).text = "问题描述"
    table.cell(0, 1).text = "缺失等级"
    table.cell(1, 0).text = "防火门闭门器损坏"
    table.cell(1, 1).text = "A"
    table.cell(2, 0).text = "门禁旁消防标识缺失"
    table.cell(2, 1).text = "B"
    prs.save(path)



def build_vertical_business_table_pptx(path: Path) -> None:
    """模拟现场常见的左侧字段名、右侧内容PPT表格。"""
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "消防缺失整改记录"
    rows = [
        ("时间", "2026-07-18"),
        ("位置", "FAB2 2F 消防泵房"),
        ("责任", "运营消防"),
        ("包商", "星火消防"),
        ("问题描述", "消防泵控制柜标识缺失"),
        ("建议", "补充永久标识"),
        ("整改时间", "2026-07-19"),
        ("状态", "已完成"),
        ("整改人", "王师傅"),
        ("对接人", "李工"),
    ]
    table = slide.shapes.add_table(len(rows), 2, Inches(0.5), Inches(1.0), Inches(9.0), Inches(5.8)).table
    for row_index, (label, value) in enumerate(rows):
        table.cell(row_index, 0).text = label
        table.cell(row_index, 1).text = value
    prs.save(path)


def build_horizontal_business_table_pptx(path: Path) -> None:
    """模拟横向表头PPT表格，覆盖用户提供的简版字段。"""
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "消防缺失汇总"
    headers = ["时间", "位置", "责任", "包商", "对接人", "问题描述", "建议", "状态"]
    values = ["2026/07/20", "FAB3 1F", "基建消防", "安泰消防", "周工", "防火门闭门器失效", "调整并复测", "整改中"]
    table = slide.shapes.add_table(2, len(headers), Inches(0.2), Inches(1.3), Inches(9.6), Inches(1.3)).table
    for col, value in enumerate(headers):
        table.cell(0, col).text = value
    for col, value in enumerate(values):
        table.cell(1, col).text = value
    prs.save(path)

def build_separated_textbox_pptx(path: Path) -> None:
    """覆盖标签和值分开、文件名日期姓名、问题描述内位置提取。"""
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "消防缺失记录"
    fields = [
        ("问题描述", "FAB6 2F 消防控制室内声光报警器损坏"),
        ("系统", "火灾报警"),
        ("责任", "运营消防"),
        ("包商", "星火消防"),
    ]
    for index, (label, value) in enumerate(fields):
        y = Inches(1.0 + index * 0.72)
        slide.shapes.add_textbox(Inches(0.5), y, Inches(1.3), Inches(0.4)).text_frame.text = label
        slide.shapes.add_textbox(Inches(2.0), y, Inches(5.8), Inches(0.4)).text_frame.text = value
    prs.save(path)

def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        pptx_path = Path(tmp) / "消防缺失-2026.07.07-张三.pptx"
        build_sample_pptx(pptx_path)
        sheets, records, issues = app.parse_source_file(pptx_path)
        assert len(sheets) == 3, sheets
        assert len(records) == 3, records
        first = records[0]["values"]
        second = records[1]["values"]
        assert first["inspection_date"] == "2026-07-07", first
        assert first["inspector"] == "张三", first
        assert first["building"] == "A栋", first
        assert first["system_name"] == "喷淋", first
        assert first["description"] == "末端试水装置标识缺失", first
        assert first["defect_level"] == "A", first
        assert first["responsible_unit"] == "机电维保", first
        assert first["due_date"] == "2026-07-12", first
        assert second["inspection_date"] == "2026-07-08", second
        assert second["inspector"] == "李四", second
        assert second["description"] == "消火栓箱门玻璃破损", second
        assert second["due_date"] == "2026-07-15", second
        third = records[2]["values"]
        assert third["inspection_date"] == "2026-07-09", third
        assert third["inspector"] == "王五", third
        assert third["building"] == "FAB3", third
        assert third["floor"] == "3F", third
        assert third["system_name"] == "火灾报警", third
        assert third["description"] == "手报按钮外壳破损", third
        assert third["defect_level"] == "A", third
        assert third["responsible_unit"] == "消防维保", third
        assert third["due_date"] == "2026-07-16", third
        assert len(records[0].get("images", [])) == 1, records[0]
        assert len(records[1].get("images", [])) == 1, records[1]
        images = app.extract_images_for_commit(pptx_path)
        assert ("PPT第1页", 1) in images and ("PPT第2页", 1) in images, images
        assert not [issue for issue in issues if issue.get("issue_type") == "REQUIRED_FIELD"], issues
        assert any(issue.get("issue_type") == "PPT_CONTEXT_CONFLICT" for issue in issues), issues
        second_sources = {item["key"]: item["source"] for item in sheets[1]["recognized_fields"]}
        assert second_sources["inspection_date"] == "本页标题", second_sources
        assert second_sources["inspector"] == "本页标题", second_sources
        assert second_sources["building"] == "本页标题", second_sources
        assert second_sources["system_name"] == "本页正文", second_sources

        merged_path = Path(tmp) / "单页多行-2026.07.09-王五.pptx"
        build_merged_table_pptx(merged_path)
        _, merged_records, merged_issues = app.parse_source_file(merged_path)
        assert len(merged_records) == 1, merged_records
        assert "防火门闭门器损坏" in merged_records[0]["values"]["description"], merged_records
        assert "门禁旁消防标识缺失" in merged_records[0]["values"]["description"], merged_records
        assert any(issue.get("issue_type") == "PPT_PAGE_MERGED" for issue in merged_issues), merged_issues

        vertical_path = Path(tmp) / "纵向字段表.pptx"
        build_vertical_business_table_pptx(vertical_path)
        vertical_sheets, vertical_records, vertical_issues = app.parse_source_file(vertical_path)
        assert len(vertical_records) == 1, (vertical_records, vertical_issues)
        vertical = vertical_records[0]["values"]
        assert vertical["inspection_date"] == "2026-07-18", vertical
        assert vertical["position"] == "FAB2 2F 消防泵房", vertical
        assert vertical["responsible_unit"] == "运营消防", vertical
        assert vertical["contractor_name"] == "星火消防", vertical
        assert vertical["description"] == "消防泵控制柜标识缺失", vertical
        assert vertical["suggestion"] == "补充永久标识", vertical
        assert vertical["completion_time"] == "2026-07-19", vertical
        assert vertical["raw_status"] == "已完成", vertical
        assert vertical["rectifier_name"] == "王师傅", vertical
        assert vertical["liaison_name"] == "李工", vertical
        assert vertical_sheets[0]["mapping"]["description"] == 1, vertical_sheets

        horizontal_path = Path(tmp) / "横向字段表.pptx"
        build_horizontal_business_table_pptx(horizontal_path)
        _, horizontal_records, horizontal_issues = app.parse_source_file(horizontal_path)
        assert len(horizontal_records) == 1, (horizontal_records, horizontal_issues)
        horizontal = horizontal_records[0]["values"]
        assert horizontal["inspection_date"] == "2026-07-20", horizontal
        assert horizontal["responsible_unit"] == "基建消防", horizontal
        assert horizontal["contractor_name"] == "安泰消防", horizontal
        assert horizontal["liaison_name"] == "周工", horizontal
        assert horizontal["description"] == "防火门闭门器失效", horizontal
        assert horizontal["suggestion"] == "调整并复测", horizontal
        assert horizontal["raw_status"] == "整改中", horizontal

        separated_path = Path(tmp) / "消防缺失-2026.07.22-Orion Jiang.pptx"
        build_separated_textbox_pptx(separated_path)
        separated_sheets, separated_records, _ = app.parse_source_file(separated_path)
        assert len(separated_records) == 1, separated_records
        separated = separated_records[0]
        assert separated["values"]["inspection_date"] == "2026-07-22", separated
        assert separated["values"]["inspector"] == "Orion Jiang", separated
        assert separated["values"]["description"] == "FAB6 2F 消防控制室内声光报警器损坏", separated
        assert separated["values"]["building"] == "FAB6", separated
        assert separated["values"]["floor"] == "2F", separated
        assert separated["values"]["position"] == "消防控制室", separated
        recognition = separated["recognition"]["fields"]
        assert recognition["inspection_date"]["source"] == "文件名", recognition
        assert recognition["inspector"]["source"] == "文件名", recognition
        assert recognition["responsible_unit"]["source"] == "相邻文字框", recognition
        assert any(item["source"] == "问题描述位置提取" for item in recognition["building"]["candidates"]), recognition
        assert separated_sheets[0]["layout_signature"], separated_sheets
    print("PPT_IMPORT_OK")


if __name__ == "__main__":
    main()
