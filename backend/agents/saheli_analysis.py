# backend/agents/saheli_analysis.py
"""
Saheli's money-leak analysis.

Replaces the old trust graph: instead of scoring who influences whom in a
WhatsApp group, this reads the logged-in person's FinTwin data and explains
where money is going, why the goal is slipping, and what to change first.

The numbers are deterministic; the LLM only writes the summary paragraph.
"""

import json
import logging
from collections import defaultdict
from datetime import date

from agents.fintwin import BENCHMARKS, build_snapshot
from agents.llm_client import get_llm_client

logger = logging.getLogger(__name__)


def _money(value: float) -> str:
    return f"₹{value:,.0f}"


def _observed_spending(snapshot: dict) -> dict:
    """
    Merges habitual monthly spend with what was actually logged in the last
    30 days. Fixed commitments (rent, EMI) are excluded: they are not leaks.
    """
    observed = defaultdict(lambda: {"amount": 0.0, "count": 0})

    for category, amount in (snapshot["profile"]["recurring_expenses"] or {}).items():
        observed[category]["amount"] += float(amount or 0)

    for category, item in (snapshot["categories"] or {}).items():
        observed[category]["amount"] += float(item.get("amount") or 0)
        observed[category]["count"] += int(item.get("count") or 0)

    return dict(observed)


def _detect_leaks(income: float, observed: dict) -> list[dict]:
    leaks = []
    for category, item in observed.items():
        amount = item["amount"]
        if amount <= 0:
            continue

        share = amount / income * 100 if income else 0
        benchmark_pct = BENCHMARKS.get(category, BENCHMARKS["other"]) * 100
        excess = amount - (benchmark_pct / 100 * income)
        threshold = max(200.0, income * 0.01)

        if excess >= threshold:
            leaks.append({
                "category": category,
                "amount": round(amount, 2),
                "share_pct": round(share, 1),
                "benchmark_pct": round(benchmark_pct, 1),
                "excess": round(excess, 2),
                "transactions": item["count"],
            })

    return sorted(leaks, key=lambda item: item["excess"], reverse=True)


def _find_small_spend_patterns(observed: dict) -> list[dict]:
    patterns = []
    for category, item in observed.items():
        count = item["count"]
        if count < 5:
            continue
        average = item["amount"] / count
        if average <= 250:
            patterns.append({
                "category": category,
                "transactions": count,
                "average": round(average, 2),
                "total": round(item["amount"], 2),
            })
    return sorted(patterns, key=lambda item: item["total"], reverse=True)


def analyse(snapshot: dict) -> dict:
    income = snapshot["plan"].get("income") or 0
    profile = snapshot["profile"]
    plan = snapshot["plan"]
    goal = snapshot.get("goal")
    observeds = _observed_spending(snapshot)

    fixed_total = sum((profile["fixed_expenses"] or {}).values())
    observed_total = sum(item["amount"] for item in observeds.values())
    spend_total = fixed_total + observed_total

    missing = []
    if income <= 0:
        missing.append("income")
    if observed_total <= 0:
        missing.append("expenses")

    base = {
        "ready": not missing,
        "missing": missing,
        "stats": {
            "income": round(income, 2),
            "spend_total": round(spend_total, 2),
            "fixed_total": round(fixed_total, 2),
            "variable_total": round(observed_total, 2),
            "surplus": round(income - spend_total, 2),
            "savings_rate_pct": round(
                max(income - spend_total, 0) / income * 100, 1
            ) if income else 0,
            "daily_safe": plan.get("daily_safe_to_spend"),
            "required_monthly": plan.get("required_monthly"),
            "gap": plan.get("gap"),
        },
        "observed": observeds,
        "plan": plan,
        "goal": goal,
    }

    if missing:
        base["summary"] = (
            "Tell FinTwin your monthly income and a few daily expenses first — "
            "there is not enough data to find where money leaks yet."
        )
        base["leaks"] = []
        base["causes"] = []
        base["fixes"] = []
        return base

    leaks = _detect_leaks(income, observeds)
    small_spends = _find_small_spend_patterns(observeds)

    causes = []
    if income - spend_total < 0:
        causes.append(
            f"Spending is {_money(spend_total - income)} more than income every "
            "month, so nothing can be saved until that gap closes."
        )
    elif base["stats"]["savings_rate_pct"] < 20:
        causes.append(
            f"Only {base['stats']['savings_rate_pct']}% of income is left after "
            "spending; a 20% margin is what makes goals survive a bad month."
        )

    if leaks:
        top = leaks[0]
        causes.append(
            f"{top['category'].replace('_', ' ')} takes {top['share_pct']}% of "
            f"income ({_money(top['amount'])}), above the usual "
            f"{top['benchmark_pct']}% guideline — about "
            f"{_money(top['excess'])} more than needed."
        )

    if small_spends:
        pattern = small_spends[0]
        causes.append(
            f"{pattern['transactions']} small "
            f"{pattern['category'].replace('_', ' ')} payments averaging "
            f"{_money(pattern['average'])} each. Small, frequent spends are "
            "easy to miss and hard to cut later."
        )

    if goal and plan.get("gap"):
        causes.append(
            f"The goal needs {_money(plan['required_monthly'])} a month but only "
            f"{_money(plan.get('capacity', 0))} is free, leaving a "
            f"{_money(plan['gap'])} shortfall."
        )

    if not snapshot["categories"]:
        causes.append(
            "No one-off expenses have been logged — only habits are known, so "
            "the picture is incomplete."
        )

    fixes = []
    if leaks:
        top = leaks[0]
        target = top["amount"] - top["excess"]
        fixes.append(
            f"Cap {top['category'].replace('_', ' ')} at {_money(max(target, 0))}"
            f"/month — that frees {_money(top['excess'])}."
        )

    if goal and plan.get("required_monthly"):
        fixes.append(
            f"Move {_money(plan['required_monthly'])} to savings on payday, "
            "before any spending."
        )

    if plan.get("daily_safe_to_spend"):
        fixes.append(
            f"Keep variable spending under {_money(plan['daily_safe_to_spend'])} "
            f"a day ({_money(plan['weekly_safe_to_spend'])} a week)."
        )

    if small_spends:
        pattern = small_spends[0]
        halved = pattern["total"] * 0.5
        fixes.append(
            f"Halve the {pattern['transactions']} small "
            f"{pattern['category'].replace('_', ' ')} purchases to keep "
            f"{_money(halved)} a month."
        )

    if not snapshot["categories"]:
        fixes.append(
            "Log every expense for 3 days, including ₹10 chai, so the leak "
            "analysis is based on facts."
        )

    base["leaks"] = leaks
    base["small_spends"] = small_spends
    base["causes"] = causes[:4]
    base["fixes"] = fixes[:4]
    base["summary"] = _summary(base, leaks, goal)
    return base


def _deterministic_summary(result: dict, leaks: list, goal: dict | None) -> str:
    stats = result["stats"]
    if not leaks:
        verdict = (
            f"Nothing stands out: you spend {_money(stats['spend_total'])} of "
            f"{_money(stats['income'])} and keep "
            f"{stats['savings_rate_pct']}%."
        )
    else:
        top = leaks[0]
        verdict = (
            f"Your biggest leak is {top['category'].replace('_', ' ')} at "
            f"{_money(top['amount'])} a month — {_money(top['excess'])} more "
            "than the usual guideline."
        )

    if goal and result["plan"].get("gap"):
        return (
            f"{verdict} At this pace the goal slips by "
            f"{_money(result['plan']['gap'])} a month."
        )
    if goal:
        return f"{verdict} The goal is still reachable if the savings transfer happens on payday."
    return f"{verdict} Set a target and I can turn this into a monthly plan."


def _summary(result: dict, leaks: list, goal: dict | None) -> str:
    fallback = _deterministic_summary(result, leaks, goal)

    prompt = f"""You are Saheli, a warm but honest money coach for an Indian user.
Using ONLY the numbers below, write 2 sentences (max 55 words) naming the
biggest reason the person is not reaching their savings goal. Plain English,
₹ amounts, no product recommendations, no judgement.

Income: {result['stats']['income']}
Spending: {result['stats']['spend_total']}
Surplus: {result['stats']['surplus']}
Savings rate: {result['stats']['savings_rate_pct']}%
Goal: {json.dumps(goal, default=str) if goal else "none"}
Leaks: {json.dumps(leaks[:3], default=str)}
Required per month: {result['plan'].get('required_monthly')}
Monthly gap: {result['plan'].get('gap')}
Small frequent spends: {json.dumps(result.get('small_spends', [])[:2], default=str)}

Return only the two sentences.
"""

    try:
        answer = get_llm_client().generate(prompt, max_tokens=180, temperature=0.4)
        if answer.strip():
            return answer.strip()
    except Exception as exc:
        logger.warning("Saheli summary fell back to deterministic text: %s", exc)

    return fallback


def analyse_user(db, user_id: str) -> dict:
    snapshot = build_snapshot(db, user_id)
    result = analyse(snapshot)
    result["generated_on"] = date.today().isoformat()
    return result
