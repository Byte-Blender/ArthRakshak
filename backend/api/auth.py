# backend/api/auth.py
"""
Email + password accounts.

No external auth service and no new dependencies: passwords are hashed with
PBKDF2-HMAC-SHA256 (stdlib) and the session token is a compact, signed
HS256 token in the same shape as a JWT, verified with hmac.compare_digest.

Set AUTH_SECRET in the environment. Without it a stable secret is derived
from DATABASE_URL so a restart does not log everyone out, but rotating
DATABASE_URL would invalidate every session and the derived value is far
weaker than a real random secret.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy.orm import Session

from db.database import SessionLocal
from db.models import ChatSession, User

logger = logging.getLogger(__name__)

router = APIRouter()

TOKEN_TTL_SECONDS = 30 * 24 * 60 * 60   # 30 days

PBKDF2_ITERATIONS = 200_000
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ── Secret ────────────────────────────────────────────────
def _load_secret() -> str:
    secret = os.getenv("AUTH_SECRET")
    if secret:
        return secret

    seed = os.getenv("DATABASE_URL") or "arthrakshak-local-dev"
    logger.warning(
        "AUTH_SECRET is not set; deriving one from DATABASE_URL. Set "
        "AUTH_SECRET in the environment for a properly random secret."
    )
    return hashlib.sha256(f"arthrakshak-auth::{seed}".encode()).hexdigest()


_SECRET = _load_secret()


# ── Password hashing ──────────────────────────────────────
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return "pbkdf2_sha256${}${}${}".format(
        PBKDF2_ITERATIONS,
        base64.b64encode(salt).decode(),
        base64.b64encode(digest).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_b64, digest_b64 = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, int(iterations)
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


# ── Session tokens ────────────────────────────────────────
def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64d(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def create_token(user_id: str, ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    now = int(time.time())
    payload = {"sub": user_id, "iat": now, "exp": now + ttl_seconds}
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    signature = hmac.new(
        _SECRET.encode(), body.encode(), hashlib.sha256
    ).digest()
    return f"{body}.{_b64e(signature)}"


def decode_token(token: str) -> str:
    """Returns the user id, or raises HTTP 401."""
    try:
        body, signature = token.split(".")
        expected = hmac.new(
            _SECRET.encode(), body.encode(), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(expected, _b64d(signature)):
            raise ValueError("bad signature")

        payload = json.loads(_b64d(body))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise HTTPException(
                status_code=401, detail="Session expired — please log in again."
            )
        user_id = payload.get("sub")
        if not user_id:
            raise ValueError("missing subject")
        return user_id
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid session token.")


_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> User:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=401, detail="Not logged in."
        )

    user_id = decode_token(credentials.credentials)

    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            raise HTTPException(
                status_code=401, detail="Account no longer exists."
            )
        db.expunge(user)
        return user
    finally:
        db.close()


# ── Helpers ───────────────────────────────────────────────
def _normalise_email(email: str) -> str:
    return (email or "").strip().lower()


def clean_phone(raw: str | None) -> str | None:
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("91") and len(digits) > 10:
        digits = digits[2:]
    digits = digits[-10:]
    return digits or None


def public_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "phone": user.phone,
        "created_at": user.created_at,
    }


def _validate_signup(name: str, email: str, password: str):
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    if len(password) < 8:
        raise HTTPException(
            status_code=400, detail="Password must be at least 8 characters."
        )
    if len(name.strip()) < 2:
        raise HTTPException(status_code=400, detail="Enter your name.")


# ── Endpoints ─────────────────────────────────────────────
class SignupRequest(BaseModel):
    name: str
    email: str
    password: str
    phone: str | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileRequest(BaseModel):
    name: str | None = None
    phone: str | None = None


@router.post("/auth/signup")
def signup(req: SignupRequest):
    email = _normalise_email(req.email)
    _validate_signup(req.name, email, req.password)

    phone = clean_phone(req.phone)

    db: Session = SessionLocal()
    try:
        if db.query(User).filter_by(email=email).first():
            raise HTTPException(
                status_code=409, detail="An account with this email already exists."
            )
        if phone and db.query(User).filter_by(phone=phone).first():
            raise HTTPException(
                status_code=409,
                detail="This phone number is already linked to another account.",
            )

        user = User(
            id=uuid.uuid4().hex,
            email=email,
            name=req.name.strip(),
            password_hash=hash_password(req.password),
            phone=phone,
            last_login_at=datetime.utcnow(),
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return {"token": create_token(user.id), "user": public_user(user)}
    finally:
        db.close()


@router.post("/auth/login")
def login(req: LoginRequest):
    email = _normalise_email(req.email)

    db: Session = SessionLocal()
    try:
        user = db.query(User).filter_by(email=email).first()
        if not user or not verify_password(req.password, user.password_hash):
            raise HTTPException(
                status_code=401, detail="Email or password is incorrect."
            )

        user.last_login_at = datetime.utcnow()
        db.commit()
        db.refresh(user)
        return {"token": create_token(user.id), "user": public_user(user)}
    finally:
        db.close()


@router.get("/auth/me")
def me(user: User = Depends(get_current_user)):
    return {"user": public_user(user)}


@router.patch("/auth/profile")
def update_profile(
    req: ProfileRequest,
    user: User = Depends(get_current_user),
):
    db: Session = SessionLocal()
    try:
        row = db.query(User).filter_by(id=user.id).first()

        if req.name is not None:
            name = req.name.strip()
            if len(name) < 2:
                raise HTTPException(status_code=400, detail="Enter your name.")
            row.name = name

        if req.phone is not None and req.phone.strip():
            phone = clean_phone(req.phone)
            clash = db.query(User).filter(
                User.phone == phone, User.id != user.id
            ).first()
            if clash:
                raise HTTPException(
                    status_code=409,
                    detail="This phone number is already linked to another account.",
                )
            row.phone = phone

        db.commit()
        db.refresh(row)
        return {"user": public_user(row)}
    finally:
        db.close()


# ── One-time migration / demo account ─────────────────────
DEMO_EMAIL = "demo@arthrakshak.in"


def ensure_demo_account() -> dict:
    """
    Gives pre-accounts chat sessions an owner so they are not invisible.

    - creates demo@arthrakshak.in if missing (password: DEMO_USER_PASSWORD,
      default "demo12345" — set the env var on the server to change it)
    - moves every ownerless chat session onto it
    - seeds a small FinTwin history so the Saheli analysis has something to
      show on a fresh database
    """
    from db.models import ExpenseLog, FinTwinGoal, FinTwinProfile
    from datetime import date, timedelta

    password = os.getenv("DEMO_USER_PASSWORD", "demo12345")

    db = SessionLocal()
    try:
        user = db.query(User).filter_by(email=DEMO_EMAIL).first()
        created = False
        if not user:
            user = User(
                id=uuid.uuid4().hex,
                email=DEMO_EMAIL,
                name="Demo User",
                password_hash=hash_password(password),
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            created = True

        claimed = db.query(ChatSession).filter(
            ChatSession.user_id.is_(None)
        ).update({ChatSession.user_id: user.id}, synchronize_session=False)
        db.commit()

        # Demo financial history, only if this account has never had any.
        seeded = False
        if not db.query(FinTwinProfile).filter_by(user_id=user.id).first():
            profile = FinTwinProfile(
                user_id=user.id,
                monthly_income=28000,
                payday=1,
                fixed_expenses={"rent": 8500, "emi": 2500, "utilities": 1200},
                recurring_expenses={"food": 6000, "transport": 1600},
                onboarding_complete=True,
            )
            db.add(profile)
            db.add(FinTwinGoal(
                user_id=user.id,
                title="₹50,000 emergency fund",
                target_amount=50000,
                saved_amount=6500,
                deadline=date.today() + timedelta(days=180),
                status="active",
            ))
            today = date.today()
            demo_spends = [
                (250, "food", "groceries", 1), (120, "food", "chai and snacks", 2),
                (1800, "shopping", "clothes", 4), (450, "food", "dinner out", 6),
                (90, "food", "chai", 7), (2600, "entertainment", "movie + dinner", 9),
                (300, "transport", "auto", 10), (150, "food", "snacks", 12),
                (1200, "shopping", "online order", 14), (60, "food", "chai", 15),
                (800, "health", "medicines", 18), (140, "food", "chai", 20),
                (700, "shopping", "gift", 22), (200, "transport", "bus pass", 24),
            ]
            for amount, category, note, ago in demo_spends:
                db.add(ExpenseLog(
                    user_id=user.id, amount=float(amount), category=category,
                    note=note, spent_on=today - timedelta(days=ago),
                    source="quick_add",
                ))
            db.commit()
            seeded = True

        return {
            "user_created": created,
            "sessions_claimed": claimed,
            "demo_seeded": seeded,
            "email": DEMO_EMAIL,
        }
    finally:
        db.close()
