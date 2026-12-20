# backend/main.py

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from api.routes import router
from api.whatsapp import router as whatsapp_router
from api.auth import router as auth_router, ensure_demo_account

import logging
import os
import traceback

logger = logging.getLogger("arthrakshak")
logging.basicConfig(level=logging.INFO)


app = FastAPI(
    title="ArthRakshak API",
    version="0.3.0"
)


# ── Error visibility ───────────────────────────────────────
# Without this, any unhandled exception escapes as a bare 500 from
# Starlette's outermost ServerErrorMiddleware, which sits *above* the CORS
# layer — so the response carries no Access-Control-Allow-Origin header and
# the browser reports a generic "Failed to fetch" / "Backend not reachable"
# even though the server answered. This middleware is registered BEFORE CORS,
# which makes CORS the outer wrapper, so real error details reach the client.
class SafeErrorsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        try:
            return await call_next(request)
        except Exception as exc:
            traceback.print_exc()
            logger.error(
                "Unhandled error on %s %s", request.method, request.url.path,
                exc_info=True
            )
            return JSONResponse(
                status_code=500,
                content={
                    "detail": f"{type(exc).__name__}: {exc}",
                    "path": request.url.path,
                },
            )


app.add_middleware(SafeErrorsMiddleware)


# Allowed frontend origins
# No trailing slash in origins.
allowed_origins = [
    "http://localhost:5173",
    "https://arthrakshak-three.vercel.app",
    "https://arthrakshak-aia271xby-shreyanshgupta1579-9505s-projects.vercel.app",
]


# Optional Render environment variable
frontend_url = os.getenv("FRONTEND_URL")

if frontend_url:
    frontend_url = frontend_url.rstrip("/")
    allowed_origins.append(frontend_url)


app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# API routes
app.include_router(auth_router)
app.include_router(router)
app.include_router(whatsapp_router)


# ── Schema bootstrap ──────────────────────────────────────
# A fresh Supabase project has an empty schema: the vector extension and all
# tables must exist before any query runs. Create them on boot (idempotent),
# but never let a failure here take the whole service down — /health/deps
# reports the real reason instead.
@app.on_event("startup")
def bootstrap_database():
    try:
        from db.models import init_db
        init_db()
        logger.info("Database schema ready.")
        # PGVector creates its own langchain_pg_* tables and collection.
        from agents.vectorstore import get_vectorstore
        get_vectorstore()
        logger.info("LangChain vector store ready.")
    except Exception as exc:
        logger.error("Database bootstrap failed: %s: %s", type(exc).__name__, exc)
        traceback.print_exc()
        return

    # One-time backfill: give ownerless chat sessions an owner and create the
    # demo account. A failure here must not stop the service from booting.
    try:
        summary = ensure_demo_account()
        logger.info(
            "Demo account ready (created=%s, sessions_claimed=%s, seeded=%s).",
            summary["user_created"], summary["sessions_claimed"],
            summary["demo_seeded"],
        )
    except Exception as exc:
        logger.error("Demo account setup failed: %s: %s", type(exc).__name__, exc)


# Health check
@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "ArthSaathi"
    }


# ── Dependency diagnostics ────────────────────────────────
# Reports, per dependency, whether it is configured and reachable — without
# echoing any secret values. Hit this first when the frontend "cannot connect":
# it distinguishes a platform/cold-start problem from a bad key.
CONFIG_KEYS = [
    "DATABASE_URL",
    "AUTH_SECRET",
    "EMBEDDING_BASE_URL",
    "EMBEDDING_API_KEY",
    "EMBEDDING_MODEL",
    "HF_API_KEY",
    "API_LLM_BASE_URL",
    "API_LLM_KEY",
    "API_LLM_MODEL_NAME",
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "TWILIO_ACCOUNT_SID",
    "TWILIO_AUTH_TOKEN",
    "TWILIO_WHATSAPP_NUMBER",
    "FRONTEND_URL",
]


def _redact(message: str) -> str:
    """Strip credentials that some driver errors echo back."""
    dsn = os.getenv("DATABASE_URL")
    if dsn and dsn in message:
        message = message.replace(dsn, "<DATABASE_URL>")
    return message[:400]


@app.get("/health/deps")
def health_deps():
    from sqlalchemy import text

    result = {
        "config": {k: bool(os.getenv(k)) for k in CONFIG_KEYS},
        "dependencies": {},
    }

    # 1. Database round-trip
    try:
        from db.database import engine
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        result["dependencies"]["database"] = {"ok": True}
    except Exception as exc:
        result["dependencies"]["database"] = {
            "ok": False, "error": _redact(f"{type(exc).__name__}: {exc}")
        }

    # 2. Embeddings provider (also proves the key works, not just exists)
    try:
        from agents.embeddings import get_embeddings, active_model
        embeddings = get_embeddings()
        vector = embeddings.embed_documents(["ping"])[0]
        result["dependencies"]["embeddings"] = {
            "ok": True, "dim": len(vector), "provider": embeddings.active_provider(),
            "model": active_model(),
        }
    except Exception as exc:
        result["dependencies"]["embeddings"] = {
            "ok": False, "error": _redact(f"{type(exc).__name__}: {exc}")
        }

    # 3. LLM provider
    # max_tokens must stay large enough for models that spend part of the
    # budget on hidden reasoning tokens; at 5 the content came back empty and
    # the check reported a healthy provider as down.
    try:
        from langchain_core.output_parsers import StrOutputParser
        from agents.llm_client import (
            active_llm_provider, configured_providers, get_chat_model,
        )
        answer = (
            get_chat_model(max_tokens=128, temperature=0)
            | StrOutputParser()
        ).invoke("Reply with the single word: ok").strip()
        result["dependencies"]["llm"] = {
            "ok": bool(answer),
            "sample": answer[:60],
            "provider": active_llm_provider(),
            "configured": configured_providers(),
        }
        if not answer:
            result["dependencies"]["llm"]["hint"] = (
                "provider answered with empty content; it may be using the "
                "whole token budget for reasoning"
            )
    except Exception as exc:
        result["dependencies"]["llm"] = {
            "ok": False, "error": _redact(f"{type(exc).__name__}: {exc}")
        }

    result["ok"] = all(d.get("ok") for d in result["dependencies"].values())
    return result
