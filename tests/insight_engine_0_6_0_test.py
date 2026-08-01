from __future__ import annotations

import os
import tempfile
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def row(record_id: int, day: date, contractor: str = "包商甲", system: str = "喷淋系统") -> dict[str, object]:
    return {
        "id": record_id,
        "inspection_date": day.isoformat(),
        "created_at": day.isoformat() + "T09:00:00+08:00",
        "due_date": (day - timedelta(days=1)).isoformat(),
        "normalized_status": "整改中",
        "defect_level": "A",
        "contractor_name": contractor,
        "system_name": system,
        "description": "喷头未设置，现场缺少喷头标识",
    }


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="missing-summary-insight-") as temp_name:
        temp = Path(temp_name)
        os.environ["MISSING_SUMMARY_DATA_DIR"] = str(temp / "data")
        os.environ["LOCALAPPDATA"] = str(temp / "local")
        os.environ["NO_BROWSER"] = "1"
        import app

        monday = date(2026, 7, 6)
        records = [
            row(1, monday),
            row(2, monday + timedelta(days=7)), row(3, monday + timedelta(days=7)),
            row(4, monday + timedelta(days=14)), row(5, monday + timedelta(days=14)), row(6, monday + timedelta(days=14)),
            {"id": 7, "inspection_date": "", "created_at": "", "due_date": "", "normalized_status": "整改中", "defect_level": "B", "contractor_name": "包商乙", "system_name": "报警系统", "description": "资料不全"},
        ]
        trend = {"items": [
            {"label": "W27", "backlog": 1}, {"label": "W28", "backlog": 2}, {"label": "W29", "backlog": 5},
        ]}
        insights = app.build_local_insights(records, trend, today=date(2026, 7, 28))
        assert any(item["rule_id"] == "contractor_open_increasing" for item in insights), insights
        assert all(item["action"] and item["evidence"] for item in insights), insights

        app.ensure_dirs()
        app.init_db()
        output = app.make_weekly_review_ppt({}, "8w")
        assert output.is_file() and output.stat().st_size > 0
        presentation = app.Presentation(str(output))
        assert len(presentation.slides) == 4
    print("INSIGHT_ENGINE_0_6_0_OK")


if __name__ == "__main__":
    main()
