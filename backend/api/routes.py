# backend/api/routes.py
import calendar
import json
import logging
import uuid
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from agents.fintwin import (
    apply_actions,
    build_snapshot,
    get_profile,
    handle_message,
)
from agents.guide import ask_guide, stream_guide, prepare, stream_prompt, apply_guardrail
from agents.audit import analyse_user
from api.auth import get_current_user
from db.database import SessionLocal
from db.models import (
    ChatMessage,
    ChatSession,
    ExpenseLog,
    FinTwinGoal,
    User,
)

router = APIRouter()
logger = logging.getLogger(__name__)


def _sse(payload: dict) -> str:
    """One Server-Sent-Events frame."""
    return f"data: {json.dumps(payload)}\n\n"


def _title_from(message: str) -> str:
    return message[:40] + ("..." if len(message) > 40 else "")


def _owned_session(db, session_id: str, user_id: str) -> ChatSession | None:
    session = db.query(ChatSession).filter_by(id=session_id).first()
    if not session:
        return None
    if session.user_id and session.user_id != user_id:
        # Do not reveal that someone else's session exists.
        raise HTTPException(status_code=404, detail="Chat session not found.")
    if not session.user_id:
        # Legacy row created before accounts existed.
        session.user_id = user_id
        db.commit()
    return session


def _get_or_create_session(db, session_id: str, user_id: str) -> ChatSession:
    session = _owned_session(db, session_id, user_id)
    if session:
        return session

    session = ChatSession(id=session_id, title="New Chat", user_id=user_id)
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


# ── Guide chat ──────────────────────────────────────────
class ChatRequest(BaseModel):
    message: str
    session_id: str


class ChatResponse(BaseModel):
    reply: str
    agent: str
    sources: list[dict] = []


class AgentMessage(BaseModel):
    message: str


@router.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest, user: User = Depends(get_current_user)):
    db = SessionLocal()
    try:
        session = _get_or_create_session(db, req.session_id, user.id)

        db.add(ChatMessage(session_id=req.session_id, role="user", text=req.message))
        db.commit()

        result = ask_guide(req.message)

        db.add(ChatMessage(session_id=req.session_id, role="bot", text=result["reply"]))

        if session.title == "New Chat":
            session.title = _title_from(req.message)
        session.updated_at = datetime.utcnow()

        db.commit()
    finally:
        db.close()

    return ChatResponse(
        reply=result["reply"],
        agent=result["agent"],
        sources=result.get("sources", []),
    )


@router.post("/chat/stream")
def chat_stream(req: ChatRequest, user: User = Depends(get_current_user)):
    """
    Same contract as /chat, but the answer is streamed token by token as
    Server-Sent Events:

        data: {"type": "sources", "sources": [...]} (once, before the first delta;
                                                       may be [])
        data: {"type": "delta", "text": "..."}   (repeated)
        data: {"type": "done",  "reply": "..."}  (final, full text)
        data: {"type": "error", "detail": "..."} (provider failure)

    The user message is persisted immediately, so a refresh mid-answer keeps
    it. Whatever text arrived is saved even if the client disconnects.
    """
    def event_stream():
        db = SessionLocal()
        collected = []
        saved = False

        try:
            session = _get_or_create_session(db, req.session_id, user.id)

            db.add(ChatMessage(session_id=req.session_id, role="user", text=req.message))
            if session.title == "New Chat":
                session.title = _title_from(req.message)
            session.updated_at = datetime.utcnow()
            db.commit()

            try:
                # Retrieval runs before the stream starts, so citations are
                # known (and emitted) ahead of the first token.
                prompt, found = prepare(req.message)
                yield _sse({"type": "sources", "sources": found["sources"]})
                for piece in stream_prompt(prompt):
                    collected.append(piece)
                    yield _sse({"type": "delta", "text": piece})
            except Exception as exc:
                logger.exception("Streaming answer failed")
                yield _sse({
                    "type": "error",
                    "detail": f"{type(exc).__name__}: {exc}",
                })
                return

            raw = "".join(collected)
            final = apply_guardrail(raw)

            # the guardrail may append a disclaimer; deliver it as a last delta
            trailing = final[len(raw):]
            if trailing:
                yield _sse({"type": "delta", "text": trailing})

            db.add(ChatMessage(session_id=req.session_id, role="bot", text=final))
            session.updated_at = datetime.utcnow()
            db.commit()
            saved = True

            yield _sse({"type": "done", "reply": final})

        finally:
            if not saved and collected:
                try:
                    db.add(ChatMessage(
                        session_id=req.session_id,
                        role="bot",
                        text="".join(collected),
                    ))
                    db.commit()
                except Exception:
                    db.rollback()
            db.close()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # tell nginx-style proxies not to buffer the stream
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/chat/history/{session_id}")
def chat_history(session_id: str, user: User = Depends(get_current_user)):
    db = SessionLocal()
    try:
        if not _owned_session(db, session_id, user.id):
            return []

        messages = (
            db.query(ChatMessage)
            .filter_by(session_id=session_id)
            .order_by(ChatMessage.timestamp)
            .all()
        )
        return [{"role": m.role, "text": m.text} for m in messages]
    finally:
        db.close()


@router.post("/chat/sessions")
def create_session(user: User = Depends(get_current_user)):
    session_id = str(uuid.uuid4())
    db = SessionLocal()
    try:
        session = ChatSession(id=session_id, title="New Chat", user_id=user.id)
        db.add(session)
        db.commit()
        db.refresh(session)
        return {
            "id": session.id,
            "title": session.title,
            "updated_at": session.updated_at,
        }
    finally:
        db.close()


@router.get("/chat/sessions")
def list_sessions(user: User = Depends(get_current_user)):
    db = SessionLocal()
    try:
        sessions = (
            db.query(ChatSession)
            .filter_by(user_id=user.id)
            .order_by(ChatSession.updated_at.desc())
            .all()
        )
        return [
            {"id": s.id, "title": s.title, "updated_at": s.updated_at}
            for s in sessions
        ]
    finally:
        db.close()


@router.delete("/chat/sessions/{session_id}")
def delete_session(session_id: str, user: User = Depends(get_current_user)):
    db = SessionLocal()
    try:
        if not _owned_session(db, session_id, user.id):
            raise HTTPException(status_code=404, detail="Chat session not found.")

        db.query(ChatMessage).filter_by(session_id=session_id).delete()
        db.query(ChatSession).filter_by(id=session_id).delete()
        db.commit()
        return {"deleted": session_id}
    finally:
        db.close()


# ── FinTwin ──────────────────────────────────────────────
class ProfileUpdate(BaseModel):
    monthly_income: float | None = None
    payday: int | None = None
    fixed_expenses: dict[str, float] | None = None
    recurring_expenses: dict[str, float] | None = None


class GoalRequest(BaseModel):
    title: str | None = None
    target_amount: float
    saved_amount: float = 0
    deadline: date | None = None


class GoalUpdate(BaseModel):
    title: str | None = None
    target_amount: float | None = None
    saved_amount: float | None = None
    deadline: date | None = None
    status: str | None = None


class ExpenseRequest(BaseModel):
    amount: float
    category: str = "other"
    note: str | None = None
    spent_on: date | None = None


def _clean_category(raw: str) -> str:
    from agents.fintwin import CATEGORY_KEYWORDS

    value = (raw or "other").strip().lower().replace(" ", "_")
    return value if value in CATEGORY_KEYWORDS or value == "other" else "other"


def _clean_expense_map(raw: dict) -> dict:
    cleaned = {}
    for key, value in (raw or {}).items():
        category = _clean_category(key)
        try:
            amount = float(value)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=400, detail=f"Amount for {key} must be a number."
            )
        if amount < 0:
            raise HTTPException(
                status_code=400, detail=f"Amount for {key} cannot be negative."
            )
        cleaned[category] = round(cleaned.get(category, 0) + amount, 2)
    return cleaned


@router.get("/fintwin")
def fintwin_snapshot(user: User = Depends(get_current_user)):
    db = SessionLocal()
    try:
        return build_snapshot(db, user.id)
    finally:
        db.close()


@router.put("/fintwin/profile")
def update_fintwin_profile(
    req: ProfileUpdate, user: User = Depends(get_current_user)
):
    db = SessionLocal()
    try:
        profile = get_profile(db, user.id)

        if req.monthly_income is not None:
            if req.monthly_income < 0:
                raise HTTPException(
                    status_code=400, detail="Income cannot be negative."
                )
            profile.monthly_income = round(req.monthly_income, 2)

        if req.payday is not None:
            if not 1 <= req.payday <= 28:
                raise HTTPException(
                    status_code=400, detail="Payday must be between 1 and 28."
                )
            profile.payday = req.payday

        if req.fixed_expenses is not None:
            profile.fixed_expenses = _clean_expense_map(req.fixed_expenses)

        if req.recurring_expenses is not None:
            profile.recurring_expenses = _clean_expense_map(req.recurring_expenses)

        profile.onboarding_complete = (profile.monthly_income or 0) > 0
        db.commit()

        return build_snapshot(db, user.id)
    finally:
        db.close()


class OnboardingRequest(BaseModel):
    monthly_income: float = 0
    payday: int = 1
    fixed_expenses: dict[str, float] = {}
    recurring_expenses: dict[str, float] = {}
    goal_target: float | None = None
    goal_deadline: date | None = None


@router.post("/fintwin/onboarding")
def complete_onboarding(
    req: OnboardingRequest, user: User = Depends(get_current_user)
):
    """
    One-shot first-login setup: income, fixed costs, habits and an optional
    first goal in a single transaction, so a new account never lands in a
    half-filled state. Skipping is allowed; the UI asks again next login until
    an income is saved.
    """
    if req.monthly_income < 0:
        raise HTTPException(status_code=400, detail="Income cannot be negative.")
    if not 1 <= req.payday <= 28:
        raise HTTPException(
            status_code=400, detail="Payday must be between 1 and 28."
        )
    if req.goal_target is not None and req.goal_target <= 0:
        raise HTTPException(
            status_code=400, detail="Goal target must be greater than 0."
        )

    db = SessionLocal()
    try:
        profile = get_profile(db, user.id)
        profile.monthly_income = round(req.monthly_income, 2)
        profile.payday = req.payday
        profile.fixed_expenses = _clean_expense_map(req.fixed_expenses)
        profile.recurring_expenses = _clean_expense_map(req.recurring_expenses)
        profile.onboarding_complete = req.monthly_income > 0

        goal_id = None
        if req.goal_target:
            db.query(FinTwinGoal).filter_by(
                user_id=user.id, status="active"
            ).update({"status": "paused"}, synchronize_session=False)

            today = date.today()
            deadline = req.goal_deadline or date(
                today.year,
                today.month,
                calendar.monthrange(today.year, today.month)[1],
            )
            goal = FinTwinGoal(
                user_id=user.id,
                title=f"₹{req.goal_target:,.0f} savings goal",
                target_amount=round(req.goal_target, 2),
                saved_amount=0,
                deadline=deadline,
                status="active",
            )
            db.add(goal)
            db.flush()
            goal_id = goal.id

        db.commit()
        return {"goal_id": goal_id, "snapshot": build_snapshot(db, user.id)}
    finally:
        db.close()


@router.post("/fintwin/chat")
def fintwin_chat(req: AgentMessage, user: User = Depends(get_current_user)):
    db = SessionLocal()
    try:
        return handle_message(db, user.id, req.message)
    finally:
        db.close()


@router.get("/fintwin/expenses")
def list_expenses(days: int = 30, user: User = Depends(get_current_user)):
    days = max(1, min(days, 365))
    since = date.today() - timedelta(days=days - 1)

    db = SessionLocal()
    try:
        rows = (
            db.query(ExpenseLog)
            .filter(ExpenseLog.user_id == user.id, ExpenseLog.spent_on >= since)
            .order_by(ExpenseLog.spent_on.desc(), ExpenseLog.id.desc())
            .limit(200)
            .all()
        )
        return [
            {
                "id": row.id,
                "amount": round(row.amount, 2),
                "category": row.category,
                "note": row.note,
                "spent_on": row.spent_on.isoformat(),
                "source": row.source,
            }
            for row in rows
        ]
    finally:
        db.close()


@router.post("/fintwin/expenses")
def add_expense(req: ExpenseRequest, user: User = Depends(get_current_user)):
    if req.amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be greater than 0.")
    if req.amount > 10_000_000:
        raise HTTPException(status_code=400, detail="That amount looks too large.")

    db = SessionLocal()
    try:
        db.add(ExpenseLog(
            user_id=user.id,
            amount=round(req.amount, 2),
            category=_clean_category(req.category),
            note=(req.note or "").strip()[:200] or None,
            spent_on=req.spent_on or date.today(),
            source="quick_add",
        ))
        db.commit()
        return {"snapshot": build_snapshot(db, user.id)}
    finally:
        db.close()


@router.delete("/fintwin/expenses/{expense_id}")
def delete_expense(expense_id: int, user: User = Depends(get_current_user)):
    db = SessionLocal()
    try:
        row = db.query(ExpenseLog).filter(
            ExpenseLog.id == expense_id, ExpenseLog.user_id == user.id
        ).first()
        if not row:
            raise HTTPException(status_code=404, detail="Expense not found.")
        db.delete(row)
        db.commit()
        return {"snapshot": build_snapshot(db, user.id)}
    finally:
        db.close()


@router.post("/fintwin/goal")
def create_goal(req: GoalRequest, user: User = Depends(get_current_user)):
    if req.target_amount <= 0:
        raise HTTPException(status_code=400, detail="Target must be greater than 0.")
    if req.saved_amount < 0:
        raise HTTPException(status_code=400, detail="Saved amount cannot be negative.")

    db = SessionLocal()
    try:
        db.query(FinTwinGoal).filter_by(
            user_id=user.id, status="active"
        ).update({"status": "paused"}, synchronize_session=False)

        deadline = req.deadline or date(
            date.today().year,
            date.today().month,
            calendar.monthrange(date.today().year, date.today().month)[1],
        )

        goal = FinTwinGoal(
            user_id=user.id,
            title=(req.title or f"₹{req.target_amount:,.0f} savings goal").strip(),
            target_amount=round(req.target_amount, 2),
            saved_amount=round(req.saved_amount, 2),
            deadline=deadline,
            status="active",
        )
        db.add(goal)
        db.commit()

        return {"snapshot": build_snapshot(db, user.id)}
    finally:
        db.close()


@router.patch("/fintwin/goal/{goal_id}")
def update_goal(
    goal_id: int, req: GoalUpdate, user: User = Depends(get_current_user)
):
    db = SessionLocal()
    try:
        goal = db.query(FinTwinGoal).filter(
            FinTwinGoal.id == goal_id, FinTwinGoal.user_id == user.id
        ).first()
        if not goal:
            raise HTTPException(status_code=404, detail="Goal not found.")

        fields = req.model_fields_set

        if "title" in fields and req.title:
            goal.title = req.title.strip()[:120]

        if "target_amount" in fields and req.target_amount is not None:
            if req.target_amount <= 0:
                raise HTTPException(
                    status_code=400, detail="Target must be greater than 0."
                )
            goal.target_amount = round(req.target_amount, 2)

        if "saved_amount" in fields and req.saved_amount is not None:
            if req.saved_amount < 0:
                raise HTTPException(
                    status_code=400, detail="Saved amount cannot be negative."
                )
            goal.saved_amount = round(req.saved_amount, 2)

        if "deadline" in fields and req.deadline is not None:
            goal.deadline = req.deadline

        if "status" in fields and req.status in ("active", "paused", "achieved"):
            goal.status = req.status

        if goal.target_amount and goal.saved_amount >= goal.target_amount:
            goal.status = "achieved"

        db.commit()
        return {"snapshot": build_snapshot(db, user.id)}
    finally:
        db.close()


@router.delete("/fintwin/goal/{goal_id}")
def delete_goal(goal_id: int, user: User = Depends(get_current_user)):
    db = SessionLocal()
    try:
        goal = db.query(FinTwinGoal).filter(
            FinTwinGoal.id == goal_id, FinTwinGoal.user_id == user.id
        ).first()
        if not goal:
            raise HTTPException(status_code=404, detail="Goal not found.")
        db.delete(goal)
        db.commit()
        return {"snapshot": build_snapshot(db, user.id)}
    finally:
        db.close()


@router.post("/fintwin/actions")
def run_actions(
    payload: dict, user: User = Depends(get_current_user)
):
    """Lets the UI apply a structured action without going through chat."""
    actions = payload.get("actions") or []
    if not isinstance(actions, list):
        raise HTTPException(status_code=400, detail="actions must be a list.")

    for action in actions:
        if not isinstance(action, dict) or "type" not in action:
            raise HTTPException(status_code=400, detail="Each action needs a type.")

    db = SessionLocal()
    try:
        applied = apply_actions(db, user.id, actions)
        return {"applied": applied, "snapshot": build_snapshot(db, user.id)}
    finally:
        db.close()


# ── Audit ────────────────────────────────────────────────
@router.get("/audit/analysis")
def audit_analysis(user: User = Depends(get_current_user)):
    db = SessionLocal()
    try:
        return analyse_user(db, user.id)
    finally:
        db.close()
