"""
tests/test_fixes.py
━━━━━━━━━━━━━━━━━━━
Regression tests for:
1. Dynamic calendar/clock in tactical planner across all FY months (no past months).
2. Parallel + cached Portfolio & Mutual Fund Forecaster.
"""

from datetime import date, datetime, timedelta, timezone
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi.testclient import TestClient
from src.api.main import app
from src.api.routes.planner import _build_dynamic_plan_calendar, _build_dynamic_roadmap
from src.auth.supabase_client import get_current_user
from src.data.storage import init_db

init_db()
app.dependency_overrides[get_current_user] = lambda: {
    "user_id": "test-user-fixes",
    "email": "test@example.com",
}
client = TestClient(app)


def test_dynamic_calendar_december():
    cal = _build_dynamic_plan_calendar(date(2026, 12, 8))
    labels = [m["label"] for m in cal["remaining_months"]]
    assert labels == ["Dec 2026", "Jan 2027", "Feb 2027", "Mar 2027"], labels
    assert cal["fy_label"] == "FY 2026-27"
    assert cal["crude_range"] == "Ongoing (Dec 2026–Jan 2027)"
    assert cal["next_mpc_date"] == "2027-02-06"
    assert cal["budget_catalyst"]["date"] == "2027-02-01"

    roadmap = _build_dynamic_roadmap(cal, 300000, 150000, 90000, 60000, is_tactical=False)
    assert len(roadmap) == 4
    assert roadmap[0]["month"].startswith("Dec 2026")
    assert roadmap[1]["month"].startswith("Jan 2027")
    assert roadmap[2]["month"].startswith("Feb 2027")
    assert roadmap[3]["month"].startswith("Mar 2027")
    assert all("Nov 2026" not in step["month"] for step in roadmap)


def test_dynamic_calendar_all_fy_edge_cases():
    # Jan -> 3 months (Jan, Feb, Mar)
    cal_jan = _build_dynamic_plan_calendar(date(2027, 1, 15))
    assert [m["label"] for m in cal_jan["remaining_months"]] == ["Jan 2027", "Feb 2027", "Mar 2027"]
    assert len(_build_dynamic_roadmap(cal_jan, 300000, 150000, 90000, 60000, True)) == 3

    # Feb -> 2 months (Feb, Mar), post-budget Feb 10 switches budget catalyst to year-end flows
    cal_feb = _build_dynamic_plan_calendar(date(2027, 2, 10))
    assert [m["label"] for m in cal_feb["remaining_months"]] == ["Feb 2027", "Mar 2027"]
    assert cal_feb["budget_catalyst"]["date"] == "2027-03-15"
    assert len(_build_dynamic_roadmap(cal_feb, 300000, 150000, 90000, 60000, False)) == 2

    # Mar -> 1 month (Mar)
    cal_mar = _build_dynamic_plan_calendar(date(2027, 3, 5))
    assert [m["label"] for m in cal_mar["remaining_months"]] == ["Mar 2027"]
    assert len(_build_dynamic_roadmap(cal_mar, 300000, 150000, 90000, 60000, True)) == 2

    # Apr -> 12 months (5 milestone steps ending Mar next year)
    cal_apr = _build_dynamic_plan_calendar(date(2027, 4, 2))
    assert len(cal_apr["remaining_months"]) == 12
    rm_apr = _build_dynamic_roadmap(cal_apr, 300000, 150000, 90000, 60000, False)
    assert len(rm_apr) == 5
    assert rm_apr[0]["month"].startswith("Apr 2027")
    assert rm_apr[-1]["month"].startswith("Mar 2028")


def test_tactical_plan_endpoint_uses_current_ist_month():
    ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    cur_label = ist_now.strftime("%b %Y")
    for mode in ("strict_equity", "tactical"):
        res = client.post("/planner/tactical-plan", json={"capital": 300000, "strategy_mode": mode})
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["execution_roadmap"][0]["month"].startswith(cur_label), (
            f"Expected roadmap to start in {cur_label}, got {data['execution_roadmap'][0]['month']}"
        )
        for ev in data["macro_catalysts"]:
            assert "Nov–Dec 2026" not in ev["date"]
            assert ev["date"] != "2026-12-04"


def test_portfolio_forecast_25_lakh_portfolio():
    payload = {
        "holdings": [
            {
                "scheme_code": 122640,
                "scheme_name": "Parag Parikh Flexi Cap Fund - Direct Plan",
                "units": 12000.0,
                "invested": 850000.0,
                "current_value": 1100000.0,
                "current_nav": 91.67,
                "category": "Flexi Cap",
            },
            {
                "scheme_code": 153694,
                "scheme_name": "Motilal Oswal Midcap Fund - Direct Plan",
                "units": 8000.0,
                "invested": 600000.0,
                "current_value": 850000.0,
                "current_nav": 106.25,
                "category": "Mid Cap",
            },
            {
                "scheme_code": 118778,
                "scheme_name": "Nippon India Small Cap Fund - Direct Plan",
                "units": 3000.0,
                "invested": 400000.0,
                "current_value": 550000.0,
                "current_nav": 183.33,
                "category": "Small Cap",
            },
        ]
    }
    res = client.post("/analytics/portfolio-forecast", json=payload)
    assert res.status_code == 200, res.text
    f_data = res.json()
    assert f_data.get("empty") is not True
    assert f_data["total_portfolio"]["funds_count"] == 3
    assert f_data["total_portfolio"]["current_value"] == 2500000.0
    assert len(f_data["funds"]) == 3
    assert len(f_data["total_portfolio"]["milestones"]) == 6
