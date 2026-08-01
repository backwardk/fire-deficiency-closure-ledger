from __future__ import annotations

# 0.6.4：本地工程核查与已关闭相似项仅作只读建议，不产生状态写入。
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def row(record_id: int, status: str, description: str, **extra: str) -> dict[str, object]:
    return {
        "id": record_id,
        "normalized_status": status,
        "defect_level": extra.get("defect_level", "B"),
        "description": description,
        "system_name": extra.get("system_name", "喷淋系统"),
        "building": extra.get("building", "FAB2"),
        "position": extra.get("position", "1F A区"),
        "responsible_name": extra.get("responsible_name", "张工"),
        "responsible_user_id": extra.get("responsible_user_id", "7"),
        "due_date": extra.get("due_date", "2026-07-31"),
    }


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="missing-summary-local-support-") as temp_name:
        temp = Path(temp_name)
        os.environ["MISSING_SUMMARY_DATA_DIR"] = str(temp / "data")
        os.environ["LOCALAPPDATA"] = str(temp / "local")
        os.environ["NO_BROWSER"] = "1"
        import app

        rows = [
            row(1, "待复查", "喷头标识缺失，支吊架设置不规范", defect_level="A", responsible_name="", responsible_user_id="", due_date="", position=""),
            row(2, "已关闭", "喷头标识缺失，支吊架设置已整改完成", defect_level="B"),
            row(3, "整改中", "喷头标识缺失，支吊架设置不规范", defect_level="B"),
            row(4, "整改中", "喷淋末端试水装置标识缺失", defect_level="B"),
        ]
        support = app.build_local_engineering_support(rows)
        titles = {item["title"] for item in support["checks"]}
        assert "先完成待复查资料的人工核对" in titles
        assert "补齐责任人或计划完成日期" in titles
        assert "补充系统或位置定位信息" in titles
        assert support["similar_closed_cases"], "应找到同系统且问题文本相近的已关闭参考项"
        case = support["similar_closed_cases"][0]
        assert case["source_id"] == 1 and case["reference_id"] == 2
        assert any("同系统" in evidence for evidence in case["evidence"])
        assert "不调用 AI" in support["mode"]
        assert all(item["filter_key"] != "status" or item["filter_value"] == "待复查" for item in support["checks"])
    print("LOCAL_ENGINEERING_SUPPORT_0_6_4_OK")


if __name__ == "__main__":
    main()
