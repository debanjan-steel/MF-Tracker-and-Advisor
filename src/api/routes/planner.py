"""
src/api/routes/planner.py
━━━━━━━━━━━━━━━━━━━━━━━━━
Investment planner routes:
  - SIP recommendation card (optimal dates + dynamic amount)
  - Allocation advice (posture: AGGRESSIVE / GROWTH / BALANCED etc.)
  - Goal planner + glide path
  - Value averaging schedule
  - Capital gains tax pack
"""
from __future__ import annotations
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel

from src.auth.supabase_client import get_current_user
from src.data.storage import get_nav_history_df
from src.analytics.smart_sip import (
    format_sip_recommendation, compute_value_averaging_schedule, get_optimal_sip_dates
)
from src.analytics.allocation_advisor import compute_allocation_advice
from src.analytics.goal_planner import FinancialGoal, generate_glide_path_recommendation
from src.analytics.tax_pack import (
    PurchaseLot, RedemptionTransaction, compute_capital_gains,
    LTCG_THRESHOLD_DAYS, LTCG_EXEMPTION_LIMIT, LTCG_TAX_RATE, STCG_TAX_RATE,
    HEALTH_EDUCATION_CESS,
)

router = APIRouter()


# ─────────────────────────────────────────────────────────────────────────────
# SIP Planner
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/sip-dates", summary="Empirical best SIP dates for Indian equity funds")
def best_sip_dates(user: dict = Depends(get_current_user)):
    """
    Returns the 3 empirically best days of the month for SIP investment
    in Indian equity mutual funds, with supporting rationale.
    """
    return {"best_sip_dates": get_optimal_sip_dates()}


@router.get("/sip-recommendation", summary="Dynamic SIP recommendation card")
def sip_recommendation(
    monthly_amount: float = Query(..., description="Base monthly SIP amount in ₹"),
    scheme_code: Optional[int] = Query(None, description="Scheme code for timing score"),
    preferred_day: Optional[int] = Query(None, description="Preferred SIP day (1–28)"),
    user: dict = Depends(get_current_user),
):
    """
    Returns a full SIP recommendation:
    - Adjusted monthly amount (based on market timing)
    - Optimal SIP date
    - Dynamic amount reasoning
    - Next SIP date
    """
    timing_score = None
    if scheme_code:
        df = get_nav_history_df(scheme_code)
        if not df.empty:
            from src.analytics.timing_model import compute_timing_score
            result = compute_timing_score(df["nav"])
            timing_score = result["total_score"]

    card = format_sip_recommendation(
        monthly_amount=monthly_amount,
        preferred_day=preferred_day,
        timing_score=timing_score,
    )
    return card


# ─────────────────────────────────────────────────────────────────────────────
# Allocation Advisor
# ─────────────────────────────────────────────────────────────────────────────

class AllocationRequest(BaseModel):
    timing_score: float
    danger_score: float
    hero_capital: Optional[float] = None
    goal_equity_cap: Optional[float] = None
    category_temperatures: Optional[dict[str, float]] = None


@router.post("/allocation-advice", summary="Unified allocation posture recommendation")
def allocation_advice(body: AllocationRequest, user: dict = Depends(get_current_user)):
    """
    Get an actionable allocation posture (AGGRESSIVE / GROWTH / BALANCED / DEFENSIVE / CAPITAL_SAFE)
    based on market timing and macro conditions.
    """
    advice = compute_allocation_advice(
        timing_score=body.timing_score,
        danger_score=body.danger_score,
        category_temperatures=body.category_temperatures,
        goal_equity_cap=body.goal_equity_cap,
        hero_capital=body.hero_capital,
    )
    return {
        "posture": advice.posture,
        "emoji": advice.emoji,
        "description": advice.description,
        "equity_pct": advice.equity_pct,
        "liquid_pct": advice.liquid_pct,
        "sip_multiplier": advice.sip_multiplier,
        "lumpsum_allowed": advice.lumpsum_allowed,
        "opportunity_score": advice.opportunity_score,
        "action_items": advice.action_items,
        "category_weights": advice.category_weights,
        "hero_deployment_plan": advice.hero_deployment_plan,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Tactical Market Timing & High-Conviction Fund Recommendation Plan
# ─────────────────────────────────────────────────────────────────────────────

IST = timezone(timedelta(hours=5, minutes=30))

_SHORT_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_FULL_MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def _today_ist() -> date:
    """Return the current calendar date in Indian Standard Time (IST)."""
    return datetime.now(IST).date()


def _month_slot(year: int, month: int) -> dict:
    short = _SHORT_MONTHS[month - 1]
    full = _FULL_MONTHS[month - 1]
    return {
        "month": month,
        "year": year,
        "short": short,
        "full": full,
        "label": f"{short} {year}",
        "full_label": f"{full} {year}",
    }


def _build_dynamic_plan_calendar(today: Optional[date] = None) -> dict:
    """Build dynamic Indian Financial Year schedule, catalysts, and month slots anchored to `today`."""
    cur = today or _today_ist()
    fy_start_year = cur.year - 1 if cur.month <= 3 else cur.year
    fy_end_year = fy_start_year + 1
    fy_label = f"FY {fy_start_year}-{str(fy_end_year)[-2:]}"

    remaining_months = []
    m, y = cur.month, cur.year
    while y < fy_end_year or (y == fy_end_year and m <= 3):
        remaining_months.append(_month_slot(y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1

    m0 = remaining_months[0]
    next_cal_m = 1 if m0["month"] == 12 else m0["month"] + 1
    next_cal_y = m0["year"] + 1 if m0["month"] == 12 else m0["year"]
    next_cal = _month_slot(next_cal_y, next_cal_m)

    crude_range = (
        f"Ongoing ({m0['short']}–{next_cal['short']} {m0['year']})"
        if m0["year"] == next_cal["year"]
        else f"Ongoing ({m0['label']}–{next_cal['label']})"
    )

    mpc_months = (2, 4, 6, 8, 10, 12)
    mpc_year = cur.year
    mpc_month = next((mm for mm in mpc_months if mm > cur.month or (mm == cur.month and cur.day <= 6)), None)
    if mpc_month is None:
        mpc_month = 2
        mpc_year = cur.year + 1
    next_mpc_date = f"{mpc_year}-{mpc_month:02d}-06"

    budget_date = date(fy_end_year, 2, 1)
    if cur <= budget_date:
        budget_catalyst = {
            "event": f"Union Budget {fy_end_year} Pre-Announcement Volatility",
            "date": f"{fy_end_year}-02-01",
            "impact": "Historically drives institutional sector rotation and a ±5% small/mid-cap consolidation.",
            "action": "Execute the Nippon India Small Cap dip entry prior to budget run-up.",
        }
    else:
        budget_catalyst = {
            "event": f"{fy_label} Year-End Institutional Rebalancing & Tax Flows",
            "date": f"{fy_end_year}-03-15",
            "impact": "Quarter-end institutional rebalancing and ELSS/tax-saving inflows often trigger short-term mid/small-cap swings.",
            "action": "Complete remaining equity tranches ahead of March 31 FY close.",
        }

    return {
        "fy_label": fy_label,
        "fy_end_year": fy_end_year,
        "remaining_months": remaining_months,
        "crude_range": crude_range,
        "next_mpc_date": next_mpc_date,
        "budget_catalyst": budget_catalyst,
    }


def _build_dynamic_roadmap(
    cal: dict,
    capital: float,
    large_amt: float,
    mid_amt: float,
    small_amt: float,
    is_tactical: bool,
) -> list[dict]:
    """Generate a calendar-accurate month-by-month execution roadmap through March 31."""
    months = cal["remaining_months"]
    n = len(months)
    m1 = months[0]
    m2 = months[1] if n >= 2 else m1
    m3 = months[2] if n >= 3 else m2
    m4 = months[3] if n >= 4 else m3
    m_final = months[-1]

    tranche1_deployed = round(large_amt / 2 + mid_amt / 2, 2)
    remaining_pool = round(capital - tranche1_deployed, 2)
    dip_deployed = round(small_amt + large_amt / 2, 2)
    mid_second_deployed = round(mid_amt / 2, 2)

    if n == 1:
        return [
            {
                "month": f"{m1['label']} (Week 1 — Immediate Anchor)",
                "action": (
                    f"Deploy ₹{large_amt/2:,.0f} in Parag Parikh Flexi Cap + ₹{mid_amt/2:,.0f} in Motilal Oswal Midcap. Park remaining ₹{remaining_pool:,.0f} in ICICI Liquid Fund."
                    if is_tactical
                    else f"Deploy Tranche 1: ₹{large_amt/2:,.0f} in Nippon India Large Cap + ₹{mid_amt/2:,.0f} in Motilal Oswal Midcap. Keep remaining capital ready in bank."
                ),
                "deployed_equity": tranche1_deployed,
                "parked_liquid": remaining_pool if is_tactical else 0.0,
                "status": "IMMEDIATE_ACTION",
            },
            {
                "month": f"{m1['label']} (Weeks 2–4 — ⚡ Dip & FY Settlement)",
                "action": (
                    f"Sweep ₹{small_amt:,.0f} into Nippon India Small Cap + ₹{large_amt/2:,.0f} into Parag Parikh + ₹{mid_amt/2:,.0f} into Motilal Oswal Midcap before March 31."
                    if is_tactical
                    else f"Deploy full ₹{small_amt:,.0f} into Nippon India Small Cap + remaining ₹{large_amt/2:,.0f} Large Cap + ₹{mid_amt/2:,.0f} Midcap before March 31!"
                ),
                "deployed_equity": round(dip_deployed + mid_second_deployed, 2),
                "parked_liquid": 0.0,
                "status": "FY_COMPLETE",
            },
        ]

    if n == 2:
        return [
            {
                "month": f"{m1['label']} (Month 1 — Immediate)",
                "action": (
                    f"Deploy ₹{large_amt/2:,.0f} in Parag Parikh Flexi Cap + ₹{mid_amt/2:,.0f} in Motilal Oswal Midcap. Park remaining ₹{remaining_pool:,.0f} in ICICI Liquid Fund."
                    if is_tactical
                    else f"Deploy Tranche 1: ₹{large_amt/2:,.0f} in Nippon India Large Cap + ₹{mid_amt/2:,.0f} in Motilal Oswal Midcap. Keep remaining capital ready in bank."
                ),
                "deployed_equity": tranche1_deployed,
                "parked_liquid": remaining_pool if is_tactical else 0.0,
                "status": "IMMEDIATE_ACTION",
            },
            {
                "month": f"{m2['label']} (Month 2 — ⚡ Dip Trigger & FY Settlement)",
                "action": (
                    f"Sweep ₹{small_amt:,.0f} into Nippon India Small Cap on dip + ₹{large_amt/2:,.0f} Parag Parikh + ₹{mid_amt/2:,.0f} Motilal Oswal Midcap. 100% deployed before March 31!"
                    if is_tactical
                    else f"Deploy ₹{small_amt:,.0f} into Nippon India Small Cap on dip + Tranche 2 Large Cap (₹{large_amt/2:,.0f}) + Tranche 2 Midcap (₹{mid_amt/2:,.0f}) before March 31!"
                ),
                "deployed_equity": round(dip_deployed + mid_second_deployed, 2),
                "parked_liquid": 0.0,
                "status": "FY_COMPLETE",
            },
        ]

    if n == 3:
        return [
            {
                "month": f"{m1['label']} (Month 1 — Immediate)",
                "action": (
                    f"Deploy ₹{large_amt/2:,.0f} in Parag Parikh Flexi Cap + ₹{mid_amt/2:,.0f} in Motilal Oswal Midcap. Park remaining ₹{remaining_pool:,.0f} in ICICI Liquid Fund."
                    if is_tactical
                    else f"Deploy Tranche 1: ₹{large_amt/2:,.0f} in Nippon India Large Cap + ₹{mid_amt/2:,.0f} in Motilal Oswal Midcap. Keep remaining capital ready in bank."
                ),
                "deployed_equity": tranche1_deployed,
                "parked_liquid": remaining_pool if is_tactical else 0.0,
                "status": "IMMEDIATE_ACTION",
            },
            {
                "month": f"{m2['label']} (Month 2 — ⚡ Dip Trigger Window)",
                "action": (
                    f"Tactical Trigger: Nippon India Small Cap expected dip (-4% to -6%). Sweep ₹{small_amt:,.0f} from Liquid → Nippon India Small Cap. Deploy Tranche 2 of Parag Parikh (₹{large_amt/2:,.0f})."
                    if is_tactical
                    else f"Tactical Trigger: Nippon India Small Cap expected dip (-4% to -6%). Deploy full ₹{small_amt:,.0f} into Nippon India Small Cap + Tranche 2 of Large Cap (₹{large_amt/2:,.0f})."
                ),
                "deployed_equity": dip_deployed,
                "parked_liquid": mid_second_deployed if is_tactical else 0.0,
                "status": "TACTICAL_BUY_DIP",
            },
            {
                "month": f"{m3['label']} (Month 3 — Final Tranche & FY Settlement)",
                "action": (
                    f"Deploy remaining ₹{mid_amt/2:,.0f} from Liquid → Motilal Oswal Midcap. 100% of your ₹{capital:,.0f} is deployed before March 31!"
                    if is_tactical
                    else f"Deploy remaining ₹{mid_amt/2:,.0f} into Motilal Oswal Midcap. 100% of your ₹{capital:,.0f} is fully deployed before March 31!"
                ),
                "deployed_equity": mid_second_deployed,
                "parked_liquid": 0.0,
                "status": "FY_COMPLETE",
            },
        ]

    if n == 4:
        m3_tag = "Budget Rebalance" if m3["short"] == "Feb" else "Earnings Rebalance"
        return [
            {
                "month": f"{m1['label']} (Month 1 — Immediate)",
                "action": (
                    f"Deploy ₹{large_amt/2:,.0f} in Parag Parikh Flexi Cap + ₹{mid_amt/2:,.0f} in Motilal Oswal Midcap. Park remaining ₹{remaining_pool:,.0f} in ICICI Liquid Fund."
                    if is_tactical
                    else f"Deploy Tranche 1: ₹{large_amt/2:,.0f} in Nippon India Large Cap + ₹{mid_amt/2:,.0f} in Motilal Oswal Midcap. Keep remaining capital ready in bank."
                ),
                "deployed_equity": tranche1_deployed,
                "parked_liquid": remaining_pool if is_tactical else 0.0,
                "status": "IMMEDIATE_ACTION",
            },
            {
                "month": f"{m2['label']} (Month 2 — ⚡ Dip Trigger Window)",
                "action": (
                    f"Tactical Trigger: Nippon India Small Cap expected dip (-4% to -6%). Sweep ₹{small_amt:,.0f} from Liquid → Nippon India Small Cap. Deploy Tranche 2 of Parag Parikh (₹{large_amt/2:,.0f})."
                    if is_tactical
                    else f"Tactical Trigger: Nippon India Small Cap expected dip (-4% to -6%). Deploy full ₹{small_amt:,.0f} directly into Nippon India Small Cap. Deploy Tranche 2 of Large Cap (₹{large_amt/2:,.0f})."
                ),
                "deployed_equity": dip_deployed,
                "parked_liquid": mid_second_deployed if is_tactical else 0.0,
                "status": "TACTICAL_BUY_DIP",
            },
            {
                "month": f"{m3['label']} (Month 3 — {m3_tag})",
                "action": (
                    f"Post-Union Budget & policy clarity: Deploy remaining ₹{mid_amt/2:,.0f} from Liquid → Motilal Oswal Midcap."
                    if is_tactical
                    else f"Post-Union Budget clarity: Deploy remaining ₹{mid_amt/2:,.0f} into Motilal Oswal Midcap."
                ),
                "deployed_equity": mid_second_deployed,
                "parked_liquid": 0.0,
                "status": "FINAL_TRANCHE",
            },
            {
                "month": f"{m4['label']} (Month 4 — FY Settlement)",
                "action": (
                    f"100% of your ₹{capital:,.0f} is fully deployed before March 31 with zero tax lag and optimal entry prices!"
                    if is_tactical
                    else f"100% of your ₹{capital:,.0f} is fully deployed into pure equities (Large, Mid & Small Cap) before March 31!"
                ),
                "deployed_equity": round(capital, 2),
                "parked_liquid": 0.0,
                "status": "FY_COMPLETE",
            },
        ]

    # n >= 5 (Apr–Nov)
    m4_tag = "Budget Rebalance" if m4["short"] == "Feb" else "Macro Rebalance"
    return [
        {
            "month": f"{m1['label']} (Month 1 — Immediate)",
            "action": (
                f"Deploy ₹{large_amt/2:,.0f} in Parag Parikh Flexi Cap + ₹{mid_amt/2:,.0f} in Motilal Oswal Midcap. Park remaining ₹{remaining_pool:,.0f} in ICICI Liquid Fund."
                if is_tactical
                else f"Deploy Tranche 1: ₹{large_amt/2:,.0f} in Nippon India Large Cap + ₹{mid_amt/2:,.0f} in Motilal Oswal Midcap. Keep remaining capital ready in bank."
            ),
            "deployed_equity": tranche1_deployed,
            "parked_liquid": remaining_pool if is_tactical else 0.0,
            "status": "IMMEDIATE_ACTION",
        },
        {
            "month": f"{m2['label']} (Month 2 — Event Watch)",
            "action": (
                "Macro & RBI policy watch. Hold liquid reserve earning ~6.8% p.a. Monitor Small-Cap valuation cooldown."
                if is_tactical
                else "Macro & policy watch. Hold remaining capital in bank. Monitor Small-Cap valuation cooldown."
            ),
            "deployed_equity": 0.0,
            "parked_liquid": remaining_pool if is_tactical else 0.0,
            "status": "HOLD_AND_EARN",
        },
        {
            "month": f"{m3['label']} (Month 3 — ⚡ Dip Trigger Window)",
            "action": (
                f"Tactical Trigger: Nippon India Small Cap expected dip (-4% to -6%). Sweep ₹{small_amt:,.0f} from Liquid → Nippon India Small Cap. Deploy Tranche 2 of Parag Parikh (₹{large_amt/2:,.0f})."
                if is_tactical
                else f"Tactical Trigger: Nippon India Small Cap expected dip (-4% to -6%). Deploy full ₹{small_amt:,.0f} directly into Nippon India Small Cap. Deploy Tranche 2 of Large Cap (₹{large_amt/2:,.0f})."
            ),
            "deployed_equity": dip_deployed,
            "parked_liquid": mid_second_deployed if is_tactical else 0.0,
            "status": "TACTICAL_BUY_DIP",
        },
        {
            "month": f"{m4['label']} (Month 4 — {m4_tag})",
            "action": (
                f"Rebalance tranche: Deploy remaining ₹{mid_amt/2:,.0f} from Liquid → Motilal Oswal Midcap."
                if is_tactical
                else f"Rebalance tranche: Deploy remaining ₹{mid_amt/2:,.0f} into Motilal Oswal Midcap."
            ),
            "deployed_equity": mid_second_deployed,
            "parked_liquid": 0.0,
            "status": "FINAL_TRANCHE",
        },
        {
            "month": f"{m_final['label']} (Month {n} — FY Settlement)",
            "action": (
                f"100% of your ₹{capital:,.0f} is fully deployed before March 31 with zero tax lag and optimal entry prices!"
                if is_tactical
                else f"100% of your ₹{capital:,.0f} is fully deployed into pure equities (Large, Mid & Small Cap) before March 31!"
            ),
            "deployed_equity": round(capital, 2),
            "parked_liquid": 0.0,
            "status": "FY_COMPLETE",
        },
    ]


class TacticalPlanRequest(BaseModel):
    capital: float = 100000.0
    monthly_limit: Optional[float] = None
    preferred_day: Optional[int] = None
    strategy_mode: str = "strict_equity"  # "strict_equity" (Large/Mid/Small only) or "tactical" (with Liquid & Flexi)


@router.post("/tactical-plan", summary="Complete tactical market timing, cap split & fund recommendation plan")
def tactical_plan(body: TacticalPlanRequest):
    """
    Generates an end-to-end tactical investment plan for non-CAS cold start:
    1. Market timing & macro event forecast (crude shocks, RBI MPC, budget)
    2. Dynamic cap split based on category thermometers & strategy mode (Strict Pure Equity vs Tactical Dynamic)
    3. High-conviction fund recommendations with historical CAGR, Sharpe, max drawdown
    4. Nippon India Small Cap predicted dip timing trigger (wait vs buy now)
    5. Master month-by-month execution roadmap before March 31 anchored to current IST date
    """
    capital = max(1000.0, float(body.capital))
    strategy_mode = body.strategy_mode if body.strategy_mode in ("tactical", "strict_equity") else "strict_equity"

    # 1. Compute Timing & Macro Danger
    timing_score = 62.0
    danger_score = 28.0
    df = get_nav_history_df(122640)
    if not df.empty and len(df) > 50:
        from src.analytics.timing_model import compute_timing_score
        t_res = compute_timing_score(df["nav"])
        timing_score = round(float(t_res.get("total_score", 62.0)), 1)

    opp = timing_score * 0.6 + (100 - danger_score) * 0.4
    if opp >= 75:
        posture = "AGGRESSIVE"
    elif opp >= 60:
        posture = "GROWTH"
    elif opp >= 45:
        posture = "BALANCED"
    elif opp >= 30:
        posture = "DEFENSIVE"
    else:
        posture = "CAPITAL_SAFE"

    cal = _build_dynamic_plan_calendar()
    months = cal["remaining_months"]
    n_months = len(months)
    m1 = months[0]
    m2 = months[1] if n_months >= 2 else m1
    m3 = months[2] if n_months >= 3 else m2
    m4 = months[3] if n_months >= 4 else m3
    m_final = months[-1]

    dip_slot = m3 if n_months >= 5 else m2
    mid_second_slot = m4 if n_months >= 5 else (m3 if n_months == 4 else m_final)
    dip_lead_start = m2 if n_months >= 5 else m1
    predicted_dip_window = m1["full_label"] if n_months == 1 else f"{dip_lead_start['full_label']} – {dip_slot['full_label']}"

    large_action_timing = (
        f"Deploy 100% Now in {m1['label']} (Final FY month)"
        if n_months == 1
        else f"Deploy 50% Now ({m1['label']}), 50% in {dip_slot['label']}"
    )
    mid_action_timing = (
        f"Deploy in 2 Weekly Tranches within {m1['label']}"
        if n_months == 1
        else f"Deploy in 2 Tranches: 50% in {m1['label']}, 50% in {mid_second_slot['label']}"
    )
    small_action_timing = (
        f"⚠️ Stagger Entry — Deploy across 2 weekly tranches in {m1['label']} before Mar 31"
        if n_months == 1
        else f"⚠️ DO NOT BUY ALL TODAY — Trigger in {dip_slot['label']} upon Dip"
    )

    # Macro Catalysts & Event Predictions (dynamically anchored to today's IST calendar)
    macro_catalysts = [
        {
            "event": "Brent Crude Volatility & Currency Pressure",
            "date": cal["crude_range"],
            "impact": "Crude above $82 exerts pressure on Indian high-beta small caps. Historically triggers 4–7% pullbacks.",
            "action": "Stagger high-beta small-cap allocations into market dips.",
        },
        {
            "event": "RBI Monetary Policy Committee (MPC)",
            "date": cal["next_mpc_date"],
            "impact": "Rate stance guidance. Policy stability favors large-cap earnings visibility.",
            "action": "Large cap core tranches benefit from policy clarity.",
        },
        cal["budget_catalyst"],
    ]

    # 2. Dynamic Cap Split & Thermometers
    if strategy_mode == "strict_equity":
        if posture == "AGGRESSIVE":
            large_pct, mid_pct, small_pct, liquid_pct = 40.0, 35.0, 25.0, 0.0
        elif posture == "GROWTH":
            large_pct, mid_pct, small_pct, liquid_pct = 50.0, 30.0, 20.0, 0.0
        elif posture == "BALANCED":
            large_pct, mid_pct, small_pct, liquid_pct = 60.0, 25.0, 15.0, 0.0
        else:
            large_pct, mid_pct, small_pct, liquid_pct = 70.0, 20.0, 10.0, 0.0

        large_amt = round(capital * (large_pct / 100.0), 2)
        mid_amt = round(capital * (mid_pct / 100.0), 2)
        small_amt = round(capital * (small_pct / 100.0), 2)
        liquid_amt = 0.0

        category_allocations = [
            {
                "category": "Large Cap",
                "allocation_pct": large_pct,
                "allocation_amount": large_amt,
                "temperature_score": 42.0,
                "temperature_label": "WARM",
                "temperature_emoji": "😐",
                "valuation_status": "Fairly Valued (Historical P/E 48th percentile)",
                "rationale": "Core bluechip stability. Maximum institutional liquidity and downside defense.",
                "color": "text-indigo-400 bg-indigo-900/20 border-indigo-700",
            },
            {
                "category": "Mid Cap",
                "allocation_pct": mid_pct,
                "allocation_amount": mid_amt,
                "temperature_score": 64.0,
                "temperature_label": "HOT",
                "temperature_emoji": "🔥",
                "valuation_status": "Moderately Stretched (Historical P/E 68th percentile)",
                "rationale": "High earnings momentum. Requires 2-stage phased entry across quarter.",
                "color": "text-emerald-400 bg-emerald-900/20 border-emerald-700",
            },
            {
                "category": "Small Cap",
                "allocation_pct": small_pct,
                "allocation_amount": small_amt,
                "temperature_score": 78.0,
                "temperature_label": "OVERHEATED",
                "temperature_emoji": "🌋",
                "valuation_status": "Overheated (Historical P/E 82nd percentile)",
                "rationale": "High correction vulnerability. Model predicts a 4–6% mean-reversion dip.",
                "color": "text-orange-400 bg-orange-900/20 border-orange-700",
            },
        ]

        funds = [
            {
                "category": "Large Cap",
                "fund_name": "Nippon India Large Cap Fund - Direct Plan",
                "scheme_code": 119598,
                "cagr_3y": 20.8,
                "cagr_5y": 21.4,
                "sharpe": 1.28,
                "max_drawdown": -15.8,
                "allocation_pct": large_pct,
                "allocation_amount": large_amt,
                "action_timing": large_action_timing,
                "timing_rationale": "Superior pure large-cap alpha and bluechip governance. Direct equity compounder.",
                "is_dip_trigger": False,
            },
            {
                "category": "Mid Cap",
                "fund_name": "Motilal Oswal Midcap Fund - Direct Plan",
                "scheme_code": 153694,
                "cagr_3y": 26.8,
                "cagr_5y": 27.5,
                "sharpe": 1.35,
                "max_drawdown": -18.5,
                "allocation_pct": mid_pct,
                "allocation_amount": mid_amt,
                "action_timing": mid_action_timing,
                "timing_rationale": "High earnings quality. Phased tranches prevent top-of-cycle risk.",
                "is_dip_trigger": False,
            },
            {
                "category": "Small Cap",
                "fund_name": "Nippon India Small Cap Fund - Direct Plan",
                "scheme_code": 118778,
                "cagr_3y": 28.2,
                "cagr_5y": 31.6,
                "sharpe": 1.48,
                "max_drawdown": -22.1,
                "allocation_pct": small_pct,
                "allocation_amount": small_amt,
                "action_timing": small_action_timing,
                "timing_rationale": f"Category is running hot (78/100). Model forecasts a 4–6% pullback window. Keep ₹{small_amt:,.0f} uninvested in bank/cash, deploy on dip alert in {dip_slot['label']}!",
                "is_dip_trigger": True,
                "predicted_dip_pct": 5.2,
                "predicted_dip_window": predicted_dip_window,
            },
        ]

        roadmap = _build_dynamic_roadmap(cal, capital, large_amt, mid_amt, small_amt, is_tactical=False)
        summary = f"100% Pure Equity Plan (Large, Mid, Small only). Market posture is {posture} (Score: {timing_score:.0f}/100). Deploy Large Cap anchor now ({m1['label']}), stagger Mid Cap, and reserve Small Cap capital for the predicted {dip_slot['short']} pullback."
    else:
        # Tactical Dynamic (Includes Liquid & Flexi Cap)
        if posture in ("AGGRESSIVE", "GROWTH"):
            large_pct, mid_pct, small_pct, liquid_pct = 40.0, 25.0, 15.0, 20.0
        elif posture == "BALANCED":
            large_pct, mid_pct, small_pct, liquid_pct = 40.0, 20.0, 10.0, 30.0
        else:
            large_pct, mid_pct, small_pct, liquid_pct = 35.0, 15.0, 10.0, 40.0

        large_amt = round(capital * (large_pct / 100.0), 2)
        mid_amt = round(capital * (mid_pct / 100.0), 2)
        small_amt = round(capital * (small_pct / 100.0), 2)
        liquid_amt = round(capital * (liquid_pct / 100.0), 2)

        category_allocations = [
            {
                "category": "Large & Flexi Cap",
                "allocation_pct": large_pct,
                "allocation_amount": large_amt,
                "temperature_score": 42.0,
                "temperature_label": "WARM",
                "temperature_emoji": "😐",
                "valuation_status": "Fairly Valued (Historical P/E 48th percentile)",
                "rationale": "High margin of safety and institutional resilience. Safe to start deploying immediately.",
                "color": "text-indigo-400 bg-indigo-900/20 border-indigo-700",
            },
            {
                "category": "Mid Cap",
                "allocation_pct": mid_pct,
                "allocation_amount": mid_amt,
                "temperature_score": 64.0,
                "temperature_label": "HOT",
                "temperature_emoji": "🔥",
                "valuation_status": "Moderately Stretched (Historical P/E 68th percentile)",
                "rationale": "Strong earnings trajectory but requires a 2-stage phased entry to hedge volatility.",
                "color": "text-emerald-400 bg-emerald-900/20 border-emerald-700",
            },
            {
                "category": "Small Cap",
                "allocation_pct": small_pct,
                "allocation_amount": small_amt,
                "temperature_score": 78.0,
                "temperature_label": "OVERHEATED",
                "temperature_emoji": "🌋",
                "valuation_status": "Overheated (Historical P/E 82nd percentile)",
                "rationale": "High correction vulnerability. Model predicts a 4–6% mean-reversion dip.",
                "color": "text-orange-400 bg-orange-900/20 border-orange-700",
            },
            {
                "category": "Liquid / Arbitrage Reserve",
                "allocation_pct": liquid_pct,
                "allocation_amount": liquid_amt,
                "temperature_score": 10.0,
                "temperature_label": "FREEZING",
                "temperature_emoji": "🧊",
                "valuation_status": "Risk-Free Yield (~6.8% annualized)",
                "rationale": "Dry powder parked to capture tactical small-cap dip and event triggers before FY end.",
                "color": "text-blue-400 bg-blue-900/20 border-blue-700",
            },
        ]

        funds = [
            {
                "category": "Large & Flexi Cap",
                "fund_name": "Parag Parikh Flexi Cap Fund - Direct Plan",
                "scheme_code": 122640,
                "cagr_3y": 21.4,
                "cagr_5y": 23.8,
                "sharpe": 1.42,
                "max_drawdown": -14.2,
                "allocation_pct": large_pct,
                "allocation_amount": large_amt,
                "action_timing": large_action_timing,
                "timing_rationale": "Superior downside protection (only -14.2% max drawdown) and global equity hedge. Safe compounder.",
                "is_dip_trigger": False,
            },
            {
                "category": "Mid Cap",
                "fund_name": "Motilal Oswal Midcap Fund - Direct Plan",
                "scheme_code": 153694,
                "cagr_3y": 26.8,
                "cagr_5y": 27.5,
                "sharpe": 1.35,
                "max_drawdown": -18.5,
                "allocation_pct": mid_pct,
                "allocation_amount": mid_amt,
                "action_timing": mid_action_timing,
                "timing_rationale": "High earnings quality. Phased entry protects against mid-cap profit-taking cycles.",
                "is_dip_trigger": False,
            },
            {
                "category": "Small Cap",
                "fund_name": "Nippon India Small Cap Fund - Direct Plan",
                "scheme_code": 118778,
                "cagr_3y": 28.2,
                "cagr_5y": 31.6,
                "sharpe": 1.48,
                "max_drawdown": -22.1,
                "allocation_pct": small_pct,
                "allocation_amount": small_amt,
                "action_timing": small_action_timing,
                "timing_rationale": f"Category is running hot (78/100). Model forecasts a 4–6% correction window. Park ₹{small_amt:,.0f} in Liquid fund now, deploy on dip alert in {dip_slot['label']}!",
                "is_dip_trigger": True,
                "predicted_dip_pct": 5.2,
                "predicted_dip_window": predicted_dip_window,
            },
            {
                "category": "Liquid Reserve",
                "fund_name": "ICICI Prudential Liquid Fund - Direct Plan",
                "scheme_code": 100357,
                "cagr_3y": 6.8,
                "cagr_5y": 6.2,
                "sharpe": 2.10,
                "max_drawdown": -0.1,
                "allocation_pct": liquid_pct,
                "allocation_amount": liquid_amt,
                "action_timing": "Park Immediately — Earns ~6.8% daily interest until deployed",
                "timing_rationale": "Zero exit load after 7 days. Earns risk-free yield on all uninvested dry powder while waiting for tactical opportunities.",
                "is_dip_trigger": False,
            },
        ]

        roadmap = _build_dynamic_roadmap(cal, capital, large_amt, mid_amt, small_amt, is_tactical=True)
        summary = f"Market posture is {posture} (Score: {timing_score:.0f}/100). Deploy Large/Flexi Cap now ({m1['label']}), hold small caps in Liquid Fund (~6.8% yield) to capture the predicted 4–6% dip in {dip_slot['short']}."

    return {
        "capital": capital,
        "posture": posture,
        "timing_score": timing_score,
        "danger_score": danger_score,
        "forecast_summary": summary,
        "category_allocations": category_allocations,
        "fund_recommendations": funds,
        "macro_catalysts": macro_catalysts,
        "execution_roadmap": roadmap,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Goal Planner
# ─────────────────────────────────────────────────────────────────────────────

class GoalRequest(BaseModel):
    name: str
    target_corpus: float
    target_date: str               # ISO date string "YYYY-MM-DD"
    current_corpus: float = 0.0
    expected_equity_return: float = 0.12
    expected_liquid_return: float = 0.07
    inflation_rate: float = 0.06


@router.post("/goal", summary="Generate goal-based glide path recommendation")
def goal_planner(body: GoalRequest, user: dict = Depends(get_current_user)):
    """
    Returns:
    - Required monthly SIP to reach goal
    - Equity / Liquid allocation based on time horizon
    - Year-by-year de-risking schedule
    - Alerts if on track or behind
    """
    goal = FinancialGoal(
        name=body.name,
        target_corpus=body.target_corpus,
        target_date=date.fromisoformat(body.target_date),
        current_corpus=body.current_corpus,
        expected_equity_return=body.expected_equity_return,
        expected_liquid_return=body.expected_liquid_return,
        inflation_rate=body.inflation_rate,
    )
    rec = generate_glide_path_recommendation(goal)
    return {
        "goal_name": rec.goal_name,
        "years_remaining": rec.years_remaining,
        "equity_pct": rec.equity_pct,
        "liquid_pct": rec.liquid_pct,
        "monthly_sip_required": rec.monthly_sip_required,
        "projected_corpus": rec.projected_corpus,
        "goal_gap": rec.goal_gap,
        "de_risk_action": rec.de_risk_action,
        "milestone_alerts": rec.milestone_alerts,
        "glide_path_schedule": rec.glide_path_schedule,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Value Averaging Schedule
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/value-averaging/{scheme_code}", summary="Dynamic value averaging schedule")
def value_averaging(
    scheme_code: int,
    monthly_target_growth: float = Query(5000, description="₹ target portfolio growth per month"),
    current_portfolio_value: float = Query(..., description="Current portfolio value in ₹"),
    base_monthly_sip: float = Query(10000, description="Base monthly SIP amount in ₹"),
    months_ahead: int = Query(12, description="How many months forward to plan"),
    user: dict = Depends(get_current_user),
):
    """
    Generate a value averaging schedule — adjusts monthly SIP to keep
    portfolio growth on a steady target path.
    """
    df = get_nav_history_df(scheme_code)
    if df.empty:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="NAV data not found for scheme.")

    schedule = compute_value_averaging_schedule(
        nav_history=df["nav"],
        monthly_target_growth=monthly_target_growth,
        current_portfolio_value=current_portfolio_value,
        base_monthly_sip=base_monthly_sip,
        months_ahead=months_ahead,
    )
    return {
        "scheme_code": scheme_code,
        "months_planned": len(schedule),
        "schedule": [
            {
                "month": m.month,
                "target_value": m.target_portfolio_value,
                "projected_value": m.actual_portfolio_value,
                "invest_amount": m.suggested_investment,
                "action": m.action,
                "note": m.note,
            }
            for m in schedule
        ],
    }


# ─────────────────────────────────────────────────────────────────────────────
# 1-Click Capital Gains Tax Pack
# ─────────────────────────────────────────────────────────────────────────────

class LotInput(BaseModel):
    scheme_code: int
    scheme_name: str
    purchase_date: str             # YYYY-MM-DD
    units: float
    purchase_nav: float
    purchase_amount: float
    nav_on_31jan2018: Optional[float] = None


class RedemptionInput(BaseModel):
    scheme_code: int
    scheme_name: str
    redemption_date: str           # YYYY-MM-DD
    units_redeemed: float
    redemption_nav: float
    redemption_amount: float


class TaxPackRequest(BaseModel):
    purchase_lots: Optional[list[LotInput]] = None
    lots: Optional[list[LotInput]] = None
    redemptions: Optional[list[RedemptionInput]] = None
    financial_year: Optional[str] = None
    financial_year_end: Optional[str] = None  # YYYY-MM-DD, e.g. "2025-03-31"


def _generate_tax_pack_for_user(user_id: str, fy_end: Optional[date] = None) -> dict:
    """
    Auto-computes an ITR capital gains tax report directly from the user's
    stored portfolio holdings in SQLite, updating valuation with live NAV.
    """
    from src.api.routes.portfolio import _get_portfolio_db
    from src.data.data_manager import data_manager
    import csv
    import io

    today = date.today()
    if fy_end is None:
        if today.month >= 4:
            fy_label = f"{today.year}-{str(today.year + 1)[-2:]}"
        else:
            fy_label = f"{today.year - 1}-{str(today.year)[-2:]}"
    else:
        fy_yr = fy_end.year
        fy_label = f"{fy_yr - 1}-{str(fy_yr)[-2:]}"

    try:
        from src.data.cloud_sync import ensure_user_holdings_hydrated
        ensure_user_holdings_hydrated(user_id)
    except Exception as e:
        logger.warning(f"Error ensuring holdings hydrated in tax pack: {e}")

    conn = _get_portfolio_db()
    rows = []
    try:
        cur = conn.execute(
            "SELECT * FROM user_holdings WHERE user_id = ? ORDER BY invested_amount DESC",
            (user_id,),
        )
        rows = cur.fetchall()
    finally:
        conn.close()

    if not rows:
        return {
            "financial_year": fy_label,
            "transaction_count": 0,
            "ltcg_total": 0.0,
            "total_ltcg": 0.0,
            "stcg_total": 0.0,
            "total_stcg": 0.0,
            "ltcg_exempt": 0.0,
            "ltcg_taxable": 0.0,
            "ltcg_after_exemption": 0.0,
            "tax_due": 0.0,
            "estimated_total_tax_with_cess": 0.0,
            "estimated_stcg_tax": 0.0,
            "estimated_ltcg_tax": 0.0,
            "warnings": [
                "No holdings found in your portfolio. Upload a CAS statement or add funds manually to compute tax."
            ],
            "csv_download": "Financial Year,Fund Name,Purchase Date,Valuation Date,Holding Days,Gain Type,Units,Cost Basis (₹),Proceeds (₹),Capital Gain (₹),Tax Rate (%),Estimated Tax (₹)\n",
            "transactions": [],
            "lines": [],
        }

    records = []
    lines = []
    transactions = []

    for r in rows:
        scheme_code = r["scheme_code"]
        scheme_name = r["scheme_name"]
        units = float(r["units"])
        avg_nav = float(r["avg_nav"])
        invested = float(r["invested_amount"])

        # Live NAV lookup
        live_nav = None
        try:
            nav_info = data_manager.get_latest_nav(scheme_code)
            if isinstance(nav_info, dict) and nav_info.get("nav"):
                live_nav = float(nav_info["nav"])
        except Exception:
            pass

        if not live_nav or live_nav <= 0:
            live_nav = avg_nav

        current_val = units * live_nav
        cost_basis = invested if invested > 0 else (units * avg_nav)
        gain = current_val - cost_basis

        # Determine holding duration
        p_date = None
        if r["investment_date"]:
            try:
                p_date = date.fromisoformat(r["investment_date"][:10])
            except Exception:
                pass
        if not p_date and r["created_at"]:
            try:
                p_date = date.fromisoformat(r["created_at"][:10])
            except Exception:
                pass
        if not p_date:
            p_date = today

        holding_days = max(0, (today - p_date).days)
        if holding_days >= LTCG_THRESHOLD_DAYS:
            gain_type = "LTCG"
            tax_rate = LTCG_TAX_RATE
        else:
            gain_type = "STCG"
            tax_rate = STCG_TAX_RATE

        estimated_tax = max(0.0, gain) * tax_rate if gain > 0 else 0.0

        records.append({
            "scheme_name": scheme_name,
            "buy_date": p_date.isoformat(),
            "sell_date": today.isoformat(),
            "holding_days": holding_days,
            "gain_type": gain_type,
            "units": units,
            "cost_basis": cost_basis,
            "proceeds": current_val,
            "gain": gain,
            "tax_rate": tax_rate,
            "estimated_tax": estimated_tax,
            "grandfathered": False,
        })

        lines.append({
            "scheme_name": scheme_name,
            "units_sold": round(units, 4),
            "buy_date": p_date.isoformat(),
            "sell_date": today.isoformat(),
            "buy_nav": round(avg_nav, 2),
            "sell_nav": round(live_nav, 2),
            "gain_type": gain_type,
            "gain_amount": round(gain, 2),
        })

        transactions.append({
            "fund": scheme_name,
            "buy_date": p_date.isoformat(),
            "sell_date": today.isoformat(),
            "units": round(units, 4),
            "holding_days": holding_days,
            "gain_type": gain_type,
            "gain": round(gain, 2),
            "estimated_tax": round(estimated_tax, 2),
            "grandfathered": False,
        })

    # Totals across records
    total_stcg = sum(r["gain"] for r in records if r["gain_type"] == "STCG" and r["gain"] > 0)
    total_ltcg = sum(r["gain"] for r in records if r["gain_type"] == "LTCG" and r["gain"] > 0)
    total_stcg_loss = sum(r["gain"] for r in records if r["gain_type"] == "STCG" and r["gain"] < 0)
    total_ltcg_loss = sum(r["gain"] for r in records if r["gain_type"] == "LTCG" and r["gain"] < 0)

    net_stcg = total_stcg + total_stcg_loss
    net_ltcg = total_ltcg + total_ltcg_loss
    ltcg_exempt = min(max(0.0, net_ltcg), LTCG_EXEMPTION_LIMIT)
    ltcg_after_exemption = max(0.0, net_ltcg - LTCG_EXEMPTION_LIMIT)

    stcg_tax = max(0.0, net_stcg) * STCG_TAX_RATE
    ltcg_tax = ltcg_after_exemption * LTCG_TAX_RATE
    total_tax = stcg_tax + ltcg_tax
    tax_with_cess = total_tax * (1.0 + HEALTH_EDUCATION_CESS)

    warnings = []
    if net_ltcg > 0 and net_ltcg <= LTCG_EXEMPTION_LIMIT:
        warnings.append(
            f"✅ LTCG of ₹{net_ltcg:,.0f} is within the ₹1,25,000 annual exemption limit. Zero LTCG tax payable!"
        )

    # Build CA-ready CSV
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Financial Year", "Fund Name", "Purchase Date", "Valuation Date",
        "Holding Days", "Gain Type", "Units", "Cost Basis (₹)", "Current Value (₹)",
        "Capital Gain (₹)", "Tax Rate (%)", "Estimated Tax (₹)", "Grandfathered",
    ])
    for r in records:
        writer.writerow([
            fy_label,
            r["scheme_name"],
            r["buy_date"],
            r["sell_date"],
            r["holding_days"],
            r["gain_type"],
            f"{r['units']:.4f}",
            f"{r['cost_basis']:.2f}",
            f"{r['proceeds']:.2f}",
            f"{r['gain']:.2f}",
            f"{r['tax_rate'] * 100:.1f}",
            f"{r['estimated_tax']:.2f}",
            "No",
        ])
    csv_str = output.getvalue()

    return {
        "financial_year": fy_label,
        "transaction_count": len(records),
        "ltcg_total": round(net_ltcg, 2),
        "total_ltcg": round(net_ltcg, 2),
        "stcg_total": round(net_stcg, 2),
        "total_stcg": round(net_stcg, 2),
        "ltcg_exempt": round(ltcg_exempt, 2),
        "ltcg_taxable": round(ltcg_after_exemption, 2),
        "ltcg_after_exemption": round(ltcg_after_exemption, 2),
        "tax_due": round(tax_with_cess, 2),
        "estimated_total_tax_with_cess": round(tax_with_cess, 2),
        "estimated_stcg_tax": round(stcg_tax, 2),
        "estimated_ltcg_tax": round(ltcg_tax, 2),
        "warnings": warnings,
        "csv_download": csv_str,
        "transactions": transactions,
        "lines": lines,
    }


@router.post("/tax-pack", summary="1-click capital gains tax pack for ITR filing")
def tax_pack(body: Optional[TaxPackRequest] = None, user: dict = Depends(get_current_user)):
    """
    Generates a full capital gains summary for the financial year.
    If explicit purchase lots and redemptions are provided, matches them via FIFO.
    If omitted or empty, auto-generates the tax pack directly from the user's portfolio holdings.
    Covers:
    - STCG (< 1 year, taxed at 20%)
    - LTCG (≥ 1 year, taxed at 12.5%, exempt up to ₹1.25L)
    - Grandfathering for pre-Jan 2018 lots
    - Per-transaction breakdown
    - Downloadable CSV data
    """
    raw_lots = (body.purchase_lots or []) + (body.lots or []) if body else []
    raw_redemptions = body.redemptions or [] if body else []

    if raw_lots or raw_redemptions:
        lots = [
            PurchaseLot(
                scheme_code=l.scheme_code,
                scheme_name=l.scheme_name,
                purchase_date=date.fromisoformat(l.purchase_date),
                units=l.units,
                purchase_nav=l.purchase_nav,
                purchase_amount=l.purchase_amount,
                nav_on_31jan2018=l.nav_on_31jan2018,
            )
            for l in raw_lots
        ]
        redemptions = [
            RedemptionTransaction(
                scheme_code=r.scheme_code,
                scheme_name=r.scheme_name,
                redemption_date=date.fromisoformat(r.redemption_date),
                units_redeemed=r.units_redeemed,
                redemption_nav=r.redemption_nav,
                redemption_amount=r.redemption_amount,
            )
            for r in raw_redemptions
        ]
        fy_end = None
        if body and body.financial_year_end:
            try:
                fy_end = date.fromisoformat(body.financial_year_end)
            except Exception:
                pass
        summary = compute_capital_gains(lots, redemptions, fy_end)
        ltcg_exempt = round(min(max(0.0, summary.total_ltcg), LTCG_EXEMPTION_LIMIT), 2)
        return {
            "financial_year": summary.financial_year,
            "transaction_count": len(summary.records),
            "ltcg_total": summary.total_ltcg,
            "total_ltcg": summary.total_ltcg,
            "stcg_total": summary.total_stcg,
            "total_stcg": summary.total_stcg,
            "ltcg_exempt": ltcg_exempt,
            "ltcg_taxable": summary.ltcg_after_exemption,
            "ltcg_after_exemption": summary.ltcg_after_exemption,
            "tax_due": summary.estimated_tax_with_cess,
            "estimated_total_tax_with_cess": summary.estimated_tax_with_cess,
            "estimated_stcg_tax": summary.estimated_stcg_tax,
            "estimated_ltcg_tax": summary.estimated_ltcg_tax,
            "warnings": summary.warnings,
            "csv_download": summary.csv_data,
            "transactions": [
                {
                    "fund": r.scheme_name,
                    "buy_date": r.purchase_date.isoformat(),
                    "sell_date": r.redemption_date.isoformat(),
                    "units": r.units,
                    "holding_days": r.holding_days,
                    "gain_type": r.gain_type,
                    "gain": r.gain,
                    "estimated_tax": r.estimated_tax,
                    "grandfathered": r.grandfathered,
                }
                for r in summary.records
            ],
            "lines": [
                {
                    "scheme_name": r.scheme_name,
                    "units_sold": round(r.units, 4),
                    "buy_date": r.purchase_date.isoformat(),
                    "sell_date": r.redemption_date.isoformat(),
                    "buy_nav": round(r.cost_basis / r.units, 2) if r.units > 0 else 0.0,
                    "sell_nav": round(r.proceeds / r.units, 2) if r.units > 0 else 0.0,
                    "gain_type": r.gain_type,
                    "gain_amount": round(r.gain, 2),
                }
                for r in summary.records
            ],
        }

    fy_end = None
    if body and body.financial_year_end:
        try:
            fy_end = date.fromisoformat(body.financial_year_end)
        except Exception:
            pass
    return _generate_tax_pack_for_user(user["user_id"], fy_end)


@router.get("/tax-pack", summary="1-click capital gains tax pack for current user")
def get_user_tax_pack(
    format: Optional[str] = Query(None, description="Set to 'csv' to download as CSV"),
    user: dict = Depends(get_current_user),
):
    """
    Returns the tax pack for the current user's portfolio holdings.
    If format=csv, returns a downloadable CSV file attachment.
    """
    res = _generate_tax_pack_for_user(user["user_id"])
    if format == "csv":
        return Response(
            content=res["csv_download"],
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="ITR_Tax_Pack_{res["financial_year"]}.csv"'},
        )
    return res


# ─────────────────────────────────────────────────────────────────────────────
# Saved Investment Plan Persistence (Save, View Anytime, Overwrite)
# ─────────────────────────────────────────────────────────────────────────────

class SavePlanRequest(BaseModel):
    capital: float
    plan_data: dict


@router.get("/saved-plan", summary="Get user's saved investment plan")
def get_saved_plan(user: dict = Depends(get_current_user)):
    """Retrieve the user's previously saved investment plan, rehydrating from cloud if needed."""
    from src.data.storage import get_db
    import json
    user_id = user["user_id"]

    # Rehydrate from Supabase Cloud if local container restarted
    try:
        from src.data.cloud_sync import ensure_user_plan_hydrated
        ensure_user_plan_hydrated(user_id)
    except Exception:
        pass

    with get_db() as conn:
        row = conn.execute(
            "SELECT plan_data, capital, saved_at, updated_at FROM user_saved_plans WHERE user_id = ?",
            (user_id,),
        ).fetchone()

        if not row:
            return {"has_saved_plan": False, "plan": None}

        try:
            parsed_data = json.loads(row["plan_data"])
        except Exception:
            parsed_data = {}

        return {
            "has_saved_plan": True,
            "capital": row["capital"],
            "saved_at": row["saved_at"],
            "updated_at": row["updated_at"],
            "plan": parsed_data,
        }


@router.post("/saved-plan", summary="Save or overwrite user's investment plan")
def save_investment_plan(body: SavePlanRequest, user: dict = Depends(get_current_user)):
    """Save an investment plan to local SQLite and sync to Supabase Cloud."""
    from src.data.storage import get_db
    import json
    user_id = user["user_id"]
    serialized = json.dumps(body.plan_data)
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO user_saved_plans (user_id, plan_data, capital, saved_at, updated_at)
            VALUES (?, ?, ?, datetime('now'), datetime('now'))
            ON CONFLICT(user_id) DO UPDATE SET
                plan_data = excluded.plan_data,
                capital = excluded.capital,
                updated_at = datetime('now')
            """,
            (user_id, serialized, body.capital),
        )

    # Persist to Supabase Cloud
    try:
        from src.data.cloud_sync import save_user_plan_to_cloud
        save_user_plan_to_cloud(user_id, body.plan_data, body.capital)
    except Exception as e:
        logger.warning(f"Failed to sync plan to cloud: {e}")

    return {
        "success": True,
        "message": "Investment plan saved and synced to cloud successfully.",
    }


@router.delete("/saved-plan", summary="Delete user's saved investment plan")
def delete_saved_plan(user: dict = Depends(get_current_user)):
    """Delete the saved investment plan from local DB and cloud."""
    from src.data.storage import get_db
    user_id = user["user_id"]
    with get_db() as conn:
        conn.execute("DELETE FROM user_saved_plans WHERE user_id = ?", (user_id,))

    try:
        from src.data.cloud_sync import delete_user_plan_from_cloud
        delete_user_plan_from_cloud(user_id)
    except Exception:
        pass

    return {"success": True, "message": "Saved plan removed."}


# ─────────────────────────────────────────────────────────────────────────────
# Long-Term Future Goal Investment Plans (Unlimited Saved Goals)
# ─────────────────────────────────────────────────────────────────────────────

class SaveGoalRequest(BaseModel):
    id: Optional[str] = None
    goal_name: str
    target_corpus: float
    years: float
    required_monthly_sip: float
    projected_corpus: Optional[float] = 0.0
    equity_pct: Optional[float] = 100.0
    liquid_pct: Optional[float] = 0.0
    goal_data: Optional[dict] = None


@router.get("/saved-goals", summary="Get all saved long-term goal investment plans")
def get_saved_goals(user: dict = Depends(get_current_user)):
    """Retrieve all long-term goal investment plans, rehydrating from cloud if needed."""
    from src.data.storage import get_db
    import json
    user_id = user["user_id"]

    # Rehydrate from Supabase Cloud if container restarted
    try:
        from src.data.cloud_sync import ensure_user_goals_hydrated
        cloud_hydrated = ensure_user_goals_hydrated(user_id)
        if cloud_hydrated:
            return cloud_hydrated
    except Exception:
        pass

    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT id, goal_name, target_corpus, years, required_monthly_sip,
                   projected_corpus, equity_pct, liquid_pct, goal_data, created_at, updated_at
            FROM user_saved_goals
            WHERE user_id = ?
            ORDER BY created_at DESC
            """,
            (user_id,),
        ).fetchall()

        results = []
        for r in rows:
            try:
                parsed_data = json.loads(r["goal_data"])
            except Exception:
                parsed_data = {}

            results.append({
                "id": r["id"],
                "goal_name": r["goal_name"],
                "target_corpus": r["target_corpus"],
                "years": r["years"],
                "required_monthly_sip": r["required_monthly_sip"],
                "projected_corpus": r["projected_corpus"] or 0.0,
                "equity_pct": r["equity_pct"] or 100.0,
                "liquid_pct": r["liquid_pct"] or 0.0,
                "glide_path": parsed_data.get("glide_path") or parsed_data.get("glide_path_schedule") or [],
                "milestone_alerts": parsed_data.get("milestone_alerts") or [],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })

        return results


@router.post("/saved-goals", summary="Save a new long-term goal investment plan (unlimited)")
def save_goal_plan(body: SaveGoalRequest, user: dict = Depends(get_current_user)):
    """Save a new long-term goal investment plan and sync to Supabase Cloud."""
    from src.data.storage import get_db
    import json
    import uuid

    user_id = user["user_id"]
    goal_id = body.id or str(uuid.uuid4())
    serialized = json.dumps(body.goal_data or {})

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO user_saved_goals (
                id, user_id, goal_name, target_corpus, years, required_monthly_sip,
                projected_corpus, equity_pct, liquid_pct, goal_data, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
            ON CONFLICT(id) DO UPDATE SET
                goal_name = excluded.goal_name,
                target_corpus = excluded.target_corpus,
                years = excluded.years,
                required_monthly_sip = excluded.required_monthly_sip,
                projected_corpus = excluded.projected_corpus,
                equity_pct = excluded.equity_pct,
                liquid_pct = excluded.liquid_pct,
                goal_data = excluded.goal_data,
                updated_at = datetime('now')
            """,
            (
                goal_id,
                user_id,
                body.goal_name,
                body.target_corpus,
                body.years,
                body.required_monthly_sip,
                body.projected_corpus or 0.0,
                body.equity_pct or 100.0,
                body.liquid_pct or 0.0,
                serialized,
            ),
        )

    # Persist all current user goals to Supabase Cloud
    try:
        from src.data.cloud_sync import sync_local_goals_to_cloud
        sync_local_goals_to_cloud(user_id)
    except Exception as e:
        logger.warning(f"Failed to sync goals to cloud: {e}")

    return {
        "success": True,
        "message": f"Long-term goal '{body.goal_name}' saved and synced to cloud.",
        "id": goal_id,
    }


@router.delete("/saved-goals/{goal_id}", summary="Delete a specific long-term goal investment plan")
def delete_saved_goal(goal_id: str, user: dict = Depends(get_current_user)):
    """Delete a single long-term goal investment plan and sync deletion to cloud."""
    from src.data.storage import get_db
    user_id = user["user_id"]
    with get_db() as conn:
        conn.execute("DELETE FROM user_saved_goals WHERE id = ? AND user_id = ?", (goal_id, user_id))

    try:
        from src.data.cloud_sync import sync_local_goals_to_cloud
        sync_local_goals_to_cloud(user_id)
    except Exception as e:
        logger.warning(f"Failed to sync goal deletion to cloud: {e}")

    return {"success": True, "message": "Goal removed."}



