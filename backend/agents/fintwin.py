# backend/agents/fintwin.py
"""
FinTwin — the agent that turns a sentence into a working savings plan.

Design notes
------------
* Facts are extracted with rules, not by asking the LLM to emit JSON. On a
  free LLM tier a malformed JSON reply silently loses the user's numbers;
  "I spend 200 daily on food" is unambiguous enough to parse locally.
* The LLM is used only for the conversational reply, and a deterministic
  fallback exists, so planning keeps working when both providers are down.
* Every number in the plan is derived, never stored, so it stays correct as
  expenses or income change.
"""

import calendar
import json
import logging
import re
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import func

from agents.llm_client import get_llm_client
from db.models import ExpenseLog, FinTwinGoal, FinTwinProfile

logger = logging.getLogger(__name__)

DAILY_FACTOR = 30.0
WEEKLY_FACTOR = 30.0 / 7.0
MONTHS_PER_YEAR = 12

# Share-of-income guidelines for variable spending in an Indian household.
# They are rules of thumb for spotting leaks, not prescriptions.
BENCHMARKS = {
    "food": 0.28,
    "transport": 0.08,
    "utilities": 0.05,
    "education": 0.08,
    "health": 0.05,
    "shopping": 0.07,
    "entertainment": 0.04,
    "tobacco_alcohol": 0.02,
    "other": 0.04,
}

CATEGORY_KEYWORDS = {
    "food": [
        "food", "chai", "tea", "coffee", "snack", "snacks", "lunch", "dinner",
        "breakfast", "grocery", "groceries", "vegetables", "milk", "eat",
        "restaurant", "swiggy", "zomato", "mess", "khana",
    ],
    "transport": [
        "transport", "bus", "auto", "rickshaw", "petrol", "fuel", "diesel",
        "cab", "uber", "ola", "train", "metro", "travel", "commute", "bike",
    ],
    "rent": ["rent", "kiraya", "landlord"],
    "utilities": [
        "electricity", "water", "gas", "lpg", "internet", "wifi", "broadband",
        "recharge", "mobile", "phone bill", "bill",
    ],
    "emi": ["emi", "loan", "installment", "instalment", "kist"],
    "education": ["school", "fees", "tuition", "books", "college", "coaching"],
    "health": ["medicine", "doctor", "hospital", "health", "medical", "tablet"],
    "shopping": [
        "shopping", "clothes", "shoes", "amazon", "flipkart", "myntra",
        "shopping", "gift",
    ],
    "entertainment": [
        "movie", "entertainment", "subscription", "netflix", "prime", "game",
        "outing", "party",
    ],
    "tobacco_alcohol": [
        "cigarette", "cigarettes", "alcohol", "liquor", "beer", "wine",
        "gutka", "tobacco", "smoking", "sharab",
    ],
}

FIXED_WORDS = (
    "rent", "house rent", "kiraya", "emi", "loan installment",
    "school fees", "tuition fees", "college fees", "internet bill",
    "electricity bill", "water bill", "gas bill",
)

MONTHS = {
    name.lower(): index
    for index, name in enumerate(calendar.month_name)
    if name
}

_AMOUNT_RE = re.compile(
    r"(?:₹|rs\.?|inr)?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*"
    r"(thousand|hundred|k|lakh|lacs?|लाख|हज़ार|हजार)?",
    re.IGNORECASE,
)


# ── Parsing helpers ───────────────────────────────────────
def parse_amount(text: str) -> float | None:
    """'₹5,000', '5k', '2.5 lakh' -> 5000.0, 5000.0, 250000.0"""
    match = _AMOUNT_RE.search(text)
    if not match:
        return None

    try:
        value = float(match.group(1).replace(",", ""))
    except ValueError:
        return None

    suffix = (match.group(2) or "").lower()
    if suffix in ("k", "thousand"):
        value *= 1_000
    elif suffix == "hundred":
        value *= 100
    elif suffix in ("lakh", "lac", "lacs", "लाख"):
        value *= 100_000
    elif suffix in ("हज़ार", "हजार"):
        value *= 1_000

    return round(value, 2)


def detect_category(text: str) -> str | None:
    lowered = text.lower()
    for category, words in CATEGORY_KEYWORDS.items():
        for word in words:
            if re.search(rf"\b{re.escape(word)}\b", lowered):
                return category
    return None


def detect_period(text: str) -> tuple[float, str] | None:
    """Returns (monthly multiplier, label)."""
    lowered = text.lower()
    if re.search(r"\b(daily|every day|per day|each day|roz|rozana)\b", lowered):
        return DAILY_FACTOR, "daily"
    if re.search(r"\b(weekly|every week|per week|each week|hafte)\b", lowered):
        return WEEKLY_FACTOR, "weekly"
    if re.search(r"\b(yearly|annual|every year|per year)\b", lowered):
        return 1.0 / MONTHS_PER_YEAR, "yearly"
    if re.search(
        r"\b(monthly|every month|per month|each month|a month|mahine|mahina)\b",
        lowered,
    ):
        return 1.0, "monthly"
    return None


def _last_day_of_month(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def parse_deadline(text: str, today: date | None = None) -> date:
    today = today or date.today()
    lowered = text.lower()

    match = re.search(r"in\s+(\d+)\s*(day|week|month|year)s?", lowered)
    if match:
        count = int(match.group(1))
        unit = match.group(2)
        if unit == "day":
            return today + timedelta(days=count)
        if unit == "week":
            return today + timedelta(weeks=count)
        if unit == "month":
            return today + timedelta(days=round(count * 30.44))
        return today + timedelta(days=365 * count)

    if "next month" in lowered:
        year = today.year + (1 if today.month == 12 else 0)
        month = 1 if today.month == 12 else today.month + 1
        return _last_day_of_month(year, month)

    if "next week" in lowered:
        return today + timedelta(days=7)

    if "this week" in lowered:
        return today + timedelta(days=6 - today.weekday())

    match = re.search(
        r"by\s+(january|february|march|april|may|june|july|august|"
        r"september|october|november|december)",
        lowered,
    )
    if match:
        month = MONTHS[match.group(1)]
        year = today.year
        deadline = _last_day_of_month(year, month)
        if deadline < today:
            deadline = _last_day_of_month(year + 1, month)
        return deadline

    # "this month", "end of month", or no date at all
    return _last_day_of_month(today.year, today.month)


def parse_intents(message: str, today: date | None = None) -> list[dict]:
    """
    Turns one sentence into zero or more structured actions.

    Each action is a plain dict so it can be logged, replayed, or tested
    without a database.
    """
    lowered = message.lower()
    # "save 5000 in 3 months" — drop the duration so 3 is not read as the amount.
    amount_text = re.sub(
        r"\b(in|after|for)\s+\d+\s*(day|week|month|year)s?\b", " ", lowered
    )
    amount = parse_amount(amount_text)
    if amount is None or amount <= 0:
        return []

    if re.search(r"\b(saved|set aside|put aside|put away|kept aside)\b", lowered):
        return [{"type": "saved", "amount": amount}]

    if re.search(
        r"\b(save|saving|savings|goal|target|emergency fund|corpus)\b", lowered
    ):
        return [{
            "type": "goal",
            "amount": amount,
            "deadline": parse_deadline(lowered, today),
        }]

    is_expense_verb = re.search(r"\b(spend|spends|spent|pay|paid|buy|bought|cost)\b", lowered)
    month_income = re.search(
        r"\b(salary|income|earn|earns|earning|take home|pension)\b", lowered
    ) or (
        re.search(r"\bmake\b", lowered)
        and re.search(r"\b(per month|a month|monthly)\b", lowered)
    )
    if month_income and not is_expense_verb:
        return [{"type": "income", "amount": amount}]

    category = detect_category(lowered)
    period = detect_period(lowered)

    if any(word in lowered for word in FIXED_WORDS):
        return [{
            "type": "fixed",
            "amount": amount,
            "category": category or "other",
        }]

    if is_expense_verb:
        if period:
            multiplier, label = period
            return [{
                "type": "recurring",
                "amount": round(amount * multiplier, 2),
                "category": category or "other",
                "raw_amount": amount,
                "period": label,
            }]
        return [{
            "type": "expense",
            "amount": amount,
            "category": category or "other",
        }]

    # "food 200 daily" — habit stated without a verb
    if period and category:
        multiplier, label = period
        return [{
            "type": "recurring",
            "amount": round(amount * multiplier, 2),
            "category": category,
            "raw_amount": amount,
            "period": label,
        }]

    return []


# ── DB access ────────────────────────────────────────────
def get_profile(db, user_id: str) -> FinTwinProfile:
    profile = db.query(FinTwinProfile).filter_by(user_id=user_id).first()
    if not profile:
        profile = FinTwinProfile(
            user_id=user_id,
            monthly_income=0,
            fixed_expenses={},
            recurring_expenses={},
        )
        db.add(profile)
        db.commit()
        db.refresh(profile)
    return profile


def get_active_goal(db, user_id: str) -> FinTwinGoal | None:
    return (
        db.query(FinTwinGoal)
        .filter_by(user_id=user_id, status="active")
        .order_by(FinTwinGoal.created_at.desc(), FinTwinGoal.id.desc())
        .first()
    )


def category_totals(db, user_id: str, days: int = 30) -> dict:
    since = date.today() - timedelta(days=days - 1)
    rows = (
        db.query(
            ExpenseLog.category,
            func.coalesce(func.sum(ExpenseLog.amount), 0.0),
            func.count(ExpenseLog.id),
        )
        .filter(ExpenseLog.user_id == user_id, ExpenseLog.spent_on >= since)
        .group_by(ExpenseLog.category)
        .all()
    )
    totals = defaultdict(lambda: {"amount": 0.0, "count": 0})
    for category, amount, count in rows:
        totals[category or "other"] = {
            "amount": round(float(amount or 0), 2),
            "count": int(count or 0),
        }
    return dict(totals)


def apply_actions(db, user_id: str, actions: list[dict]) -> list[str]:
    """Persists parsed actions and returns human-readable confirmations."""
    profile = get_profile(db, user_id)
    applied = []

    for action in actions:
        kind = action["type"]

        if kind == "income":
            profile.monthly_income = action["amount"]
            profile.onboarding_complete = True
            applied.append(
                f"Income set to ₹{action['amount']:,.0f} per month"
            )

        elif kind == "fixed":
            current = dict(profile.fixed_expenses or {})
            current[action["category"]] = round(action["amount"], 2)
            profile.fixed_expenses = current
            profile.onboarding_complete = True
            applied.append(
                f"Set fixed {action['category']} costs to "
                f"₹{action['amount']:,.0f}/month"
            )

        elif kind == "recurring":
            current = dict(profile.recurring_expenses or {})
            current[action["category"]] = round(action["amount"], 2)
            profile.recurring_expenses = current
            profile.onboarding_complete = True
            applied.append(
                f"Set {action['category']} spending to ₹{action['raw_amount']:,.0f} "
                f"{action['period']} (₹{action['amount']:,.0f}/month)"
            )

        elif kind == "expense":
            db.add(ExpenseLog(
                user_id=user_id,
                amount=action["amount"],
                category=action["category"],
                note=None,
                spent_on=date.today(),
                source="chat",
            ))
            applied.append(
                f"Logged ₹{action['amount']:,.0f} on {action['category']}"
            )

        elif kind == "goal":
            target = action["amount"]
            deadline = action["deadline"]
            existing = get_active_goal(db, user_id)

            if (
                existing
                and existing.deadline
                and existing.deadline.year == deadline.year
                and existing.deadline.month == deadline.month
            ):
                existing.target_amount = target
                existing.deadline = deadline
                applied.append(
                    f"Goal target set to ₹{target:,.0f} by "
                    f"{deadline.strftime('%d %b %Y')}"
                )
            else:
                if existing:
                    existing.status = "paused"
                db.add(FinTwinGoal(
                    user_id=user_id,
                    title=f"₹{target:,.0f} savings goal",
                    target_amount=target,
                    saved_amount=0,
                    deadline=deadline,
                    status="active",
                ))
                applied.append(
                    f"Goal created: save ₹{target:,.0f} by "
                    f"{deadline.strftime('%d %b %Y')}"
                )

        elif kind == "saved":
            goal = get_active_goal(db, user_id)
            if not goal:
                applied.append(
                    f"Noted ₹{action['amount']:,.0f} saved, but there is no "
                    "goal yet — tell me the amount you want to reach"
                )
            else:
                goal.saved_amount = round(
                    (goal.saved_amount or 0) + action["amount"], 2
                )
                if goal.target_amount and goal.saved_amount >= goal.target_amount:
                    goal.status = "achieved"
                applied.append(
                    f"Added ₹{action['amount']:,.0f} to savings "
                    f"(₹{goal.saved_amount:,.0f} of ₹{goal.target_amount:,.0f})"
                )

    db.commit()
    return applied


# ── Plan maths (pure, testable) ───────────────────────────
def compute_plan(
    *,
    income: float,
    fixed_total: float,
    recurring_total: float,
    logged_total: float,
    goal: dict | None,
    logged_recently: bool,
    today: date | None = None,
) -> dict:
    today = today or date.today()

    committed = fixed_total + recurring_total
    spend_total = committed + logged_total
    capacity = income - committed
    surplus = income - spend_total

    if income <= 0:
        return {
            "status": "needs_income",
            "income": 0,
            "committed": round(committed, 2),
            "spend_total": round(spend_total, 2),
            "surplus": round(surplus, 2),
            "required_monthly": None,
            "daily_safe_to_spend": None,
            "weekly_safe_to_spend": None,
            "gap": None,
            "projection_months": None,
            "steps": [{
                "title": "Tell FinTwin your income",
                "detail": (
                    "Say something like “I earn ₹25,000 a month” so the plan "
                    "can be calculated."
                ),
            }],
        }

    required_monthly = None
    gap = 0.0
    projection_months = None
    days_left = None

    if goal and goal.get("target_amount"):
        remaining = max(goal["target_amount"] - (goal.get("saved_amount") or 0), 0)
        deadline = goal.get("deadline")
        # The snapshot serialises the deadline to an ISO string for the API, so
        # accept both a date and a string here (a str - date raises TypeError).
        if isinstance(deadline, str):
            try:
                deadline = date.fromisoformat(deadline)
            except ValueError:
                deadline = None
        if deadline:
            days_left = (deadline - today).days
            months_left = max(days_left, 1) / 30.44
        else:
            months_left = 1.0
        required_monthly = round(remaining / months_left, 2) if remaining > 0 else 0.0
        gap = round(max(required_monthly - capacity, 0), 2)
        if surplus > 0 and remaining > 0:
            projection_months = round(remaining / surplus, 1)

    saving_budget = required_monthly or 0.0
    daily_safe = max((capacity - saving_budget) / 30.0, 0.0)

    steps = []
    if goal:
        if required_monthly and required_monthly > 0:
            steps.append({
                "title": f"Move ₹{required_monthly:,.0f} to savings on payday",
                "detail": (
                    "Treat it like a bill: transfer it the day your income "
                    "arrives, not at month end."
                ),
            })
        else:
            steps.append({
                "title": "Goal already funded",
                "detail": "Increase the target or start a second goal.",
            })
        steps.append({
            "title": f"Keep daily spending under ₹{daily_safe:,.0f}",
            "detail": (
                f"That leaves ₹{daily_safe * 7:,.0f} a week for variable "
                "expenses after fixed costs and the savings transfer."
            ),
        })
        if gap > 0:
            steps.append({
                "title": f"Close the ₹{gap:,.0f} monthly gap",
                "detail": (
                    "Either extend the deadline, lower the target, or cut this "
                    "amount from your largest non-essential category."
                ),
            })
    else:
        steps.append({
            "title": "Create a savings goal",
            "detail": "Say “I want to save ₹10,000 in 3 months” to start.",
        })
        steps.append({
            "title": f"Keep daily spending under ₹{daily_safe:,.0f}",
            "detail": "That is what is left after your committed monthly costs.",
        })

    if not logged_recently:
        steps.append({
            "title": "Log every expense for the next 3 days",
            "detail": (
                "Even small ones. Three days of data shows where money leaks, "
                "which is what Saheli analyses."
            ),
        })

    return {
        "status": (
            "on_track" if goal and gap == 0
            else "off_track" if goal and gap > 0
            else "no_goal"
        ),
        "income": round(income, 2),
        "committed": round(committed, 2),
        "spend_total": round(spend_total, 2),
        "surplus": round(surplus, 2),
        "capacity": round(capacity, 2),
        "required_monthly": required_monthly,
        "daily_safe_to_spend": round(daily_safe, 2),
        "weekly_safe_to_spend": round(daily_safe * 7, 2),
        "gap": gap,
        "days_left": days_left,
        "projection_months": projection_months,
        "steps": steps,
    }


def build_snapshot(db, user_id: str) -> dict:
    profile = get_profile(db, user_id)
    goal = get_active_goal(db, user_id)
    totals = category_totals(db, user_id)

    fixed_total = round(sum((profile.fixed_expenses or {}).values()), 2)
    recurring_total = round(sum((profile.recurring_expenses or {}).values()), 2)
    logged_total = round(sum(item["amount"] for item in totals.values()), 2)

    since = date.today() - timedelta(days=6)
    logged_recently = (
        db.query(func.count(ExpenseLog.id))
        .filter(ExpenseLog.user_id == user_id, ExpenseLog.spent_on >= since)
        .scalar() or 0
    ) > 0

    goal_dict = None
    if goal:
        goal_dict = {
            "id": goal.id,
            "title": goal.title,
            "target_amount": round(goal.target_amount or 0, 2),
            "saved_amount": round(goal.saved_amount or 0, 2),
            "deadline": goal.deadline.isoformat() if goal.deadline else None,
            "status": goal.status,
            "progress_pct": round(
                (goal.saved_amount or 0) / goal.target_amount * 100, 1
            ) if goal.target_amount else 0.0,
        }

    plan = compute_plan(
        income=profile.monthly_income or 0,
        fixed_total=fixed_total,
        recurring_total=recurring_total,
        logged_total=logged_total,
        goal=goal_dict,
        logged_recently=logged_recently,
    )

    today_spend = (
        db.query(func.coalesce(func.sum(ExpenseLog.amount), 0.0))
        .filter(ExpenseLog.user_id == user_id, ExpenseLog.spent_on == date.today())
        .scalar()
    )

    return {
        "profile": {
            "monthly_income": round(profile.monthly_income or 0, 2),
            "payday": profile.payday or 1,
            "fixed_expenses": profile.fixed_expenses or {},
            "recurring_expenses": profile.recurring_expenses or {},
            "onboarding_complete": bool(profile.onboarding_complete),
        },
        "goal": goal_dict,
        "monthly": {
            "fixed_total": fixed_total,
            "recurring_total": recurring_total,
            "logged_total": logged_total,
            "spend_total": plan["spend_total"],
            "spent_today": round(float(today_spend or 0), 2),
        },
        "categories": totals,
        "benchmarks": BENCHMARKS,
        "plan": plan,
    }


# ── Conversational reply ─────────────────────────────────
def fallback_reply(applied: list[str], snapshot: dict) -> str:
    plan = snapshot["plan"]
    goal = snapshot.get("goal")

    if applied:
        lines = ["Done — " + "; ".join(applied).lower() + "."]
    else:
        lines = ["I could not pick out an amount in that message."]

    if plan["status"] == "needs_income":
        lines.append(
            "To build your plan I still need your monthly income. "
            "Say something like “I earn ₹25,000 a month”."
        )
    elif goal and plan.get("required_monthly") is not None:
        lines.append(
            f"To reach ₹{goal['target_amount']:,.0f} by "
            f"{goal['deadline']}, set aside ₹{plan['required_monthly']:,.0f} "
            f"a month and keep spending under "
            f"₹{plan['daily_safe_to_spend']:,.0f} a day."
        )
        if plan.get("gap"):
            lines.append(
                f"You are ₹{plan['gap']:,.0f} short each month at the current "
                "income — want to extend the deadline or cut a category?"
            )
    else:
        lines.append(
            f"You have ₹{plan['daily_safe_to_spend']:,.0f} a day free after "
            "committed costs. Tell me a savings target and I will turn it "
            "into a plan."
        )

    lines.append(
        "Next step: log today's small spends — chai, auto, snacks — so Saheli "
        "can find the leaks."
    )
    return " ".join(lines)


def conversational_reply(message: str, applied: list[str], snapshot: dict) -> str:
    """
    Uses the LLM for tone, never for facts. Any failure returns a
    deterministic reply built from the snapshot.
    """
    state = {
        "profile": snapshot["profile"],
        "goal": snapshot["goal"],
        "plan": snapshot["plan"],
        "categories": snapshot["categories"],
    }

    prompt = f"""You are FinTwin, an AI financial twin for an Indian user.
You speak in simple English, use ₹, and never recommend specific financial
products, funds, stocks or companies.

Current state (JSON):
{json.dumps(state, default=str)[:4000]}

Actions just applied from the user's message: {applied or "none"}

User said: "{message}"

Reply in at most 120 words:
1. If actions were applied, confirm them in plain language with the rupee amounts.
2. Give the single most useful next step.
3. If income is 0, ask for monthly income instead of inventing numbers.
4. Never invent a number that is not in the state above.
"""

    try:
        answer = get_llm_client().generate(prompt, max_tokens=350, temperature=0.4)
        if answer.strip():
            return answer.strip()
    except Exception as exc:
        logger.warning("FinTwin reply fell back to deterministic text: %s", exc)

    return fallback_reply(applied, snapshot)


def handle_message(db, user_id: str, message: str) -> dict:
    actions = parse_intents(message)
    applied = apply_actions(db, user_id, actions)
    snapshot = build_snapshot(db, user_id)
    reply = conversational_reply(message, applied, snapshot)
    return {"reply": reply, "applied": applied, "snapshot": snapshot}
