# ArthRakshak

A financial-literacy platform for everyday Indian households: an AI advisor,
a goal-driven "financial twin", and a leak analysis that explains why a
savings target keeps slipping.

**Live demo:** https://arthrakshak-three.vercel.app/

Demo account: `demo@arthrakshak.in` / `demo12345` (change it with
`DEMO_USER_PASSWORD`; see Deployment).

## What's inside

### Accounts
- Email + password sign-up and login (`api/auth.py`)
- PBKDF2-HMAC-SHA256 password hashing and signed 30-day session tokens, both
  from the standard library — no external auth service
- Chat history, goals and expenses are all scoped to the logged-in account
- New accounts get a first-login setup wizard (income, fixed costs, daily
  habits, optional first goal) saved atomically via `POST /fintwin/onboarding`;
  it reappears on later logins until an income is saved, and can be skipped

### Guide — RAG financial advisor
- Document ingestion pulls text out of PDFs with `pdfplumber` (`agents/document_ingest.py`)
- 384-dim sentence-transformer embeddings (`agents/embeddings.py`)
- Chunks stored in PostgreSQL with **pgvector**; retrieval returns the top-3 matches
- Answers are generated from retrieved context through a pluggable LLM client
- `POST /chat/stream` streams the answer over Server-Sent Events; `POST /chat`
  stays for non-streaming clients and as an automatic fallback
- Keyword retrieval takes over when the embedding provider is unavailable, so
  chat degrades instead of failing

### FinTwin — the financial twin
- Tell it a target ("I want to save ₹5,000 this month") and it builds the plan:
  required monthly transfer, daily spending limit, weekly limit, and steps
- Learns income, fixed costs (rent, EMI, fees), daily habits ("₹200 on food")
  and one-off expenses from conversation, plus a quick-add expense form
- Facts are parsed with local rules (`agents/fintwin.py`), so a malformed LLM
  reply can never lose a number; the LLM only writes the reply
- The plan is recomputed from current data on every read — nothing goes stale

### Audit — money-leak analysis
- Reads the logged-in user's income, habits, logged expenses and active goal
- Finds categories above a share-of-income guideline, small frequent spends,
  and the gap between what the goal needs and what is actually free
- Examples: "food takes 38% of income, about ₹2,800 above the usual 28%",
  "12 food payments averaging ₹90 — small spends are the leak"
- Numbers are deterministic; the LLM only writes the two-sentence verdict

### WhatsApp assistant
- Twilio WhatsApp webhook (`api/whatsapp.py`) answering with the same knowledge
  base, for users without the web app

## LLM providers

`agents/llm_client.py` tries Gemini first (Google's OpenAI-compatible
endpoint) and automatically falls back to the other OpenAI-compatible provider
(Groq, OpenAI, Azure, anything compatible). Both normal and streaming replies
fall back; a stream that fails after text has already reached the browser is
raised rather than spliced with a second answer.

```
GEMINI_API_KEY / GEMINI_MODEL                          # default provider
API_LLM_BASE_URL / API_LLM_KEY / API_LLM_MODEL_NAME   # fallback (e.g. Groq)
```

## Architecture

```
frontend/   React 19 + Vite single-page app
backend/
  main.py         FastAPI app, CORS config, /health, /health/deps
  api/auth.py     signup, login, session tokens, demo-account migration
  api/routes.py   chat, FinTwin, Audit endpoints
  api/whatsapp.py Twilio WhatsApp webhook
  agents/         ingestion, embeddings, retrieval, LLM client, FinTwin, Audit
  db/             SQLAlchemy models and pgvector setup
```

## Running locally

```bash
# backend
cd backend
pip install -r requirements.txt
# .env: DATABASE_URL, AUTH_SECRET, EMBEDDING_*, API_LLM_*, GEMINI_API_KEY
uvicorn main:app --reload

# frontend
cd frontend
npm install
npm run dev
```

The front-end dev server runs on `http://localhost:5173`, which is already in the API's CORS allow-list.

## Deployment

**Backend (Render).** Set these environment variables in the service settings — the repo's `.env` is git-ignored and does not exist on the host:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Supabase connection string, `postgresql+psycopg2://...` (use the **Session pooler** host) |
| `AUTH_SECRET` | Long random string used to sign session tokens |
| `DEMO_USER_PASSWORD` | Password for `demo@arthrakshak.in` (default `demo12345`) |
| `EMBEDDING_BASE_URL` | OpenAI-compatible embeddings base, e.g. `https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1` |
| `EMBEDDING_API_KEY` | Token for that endpoint |
| `EMBEDDING_MODEL` | e.g. `@cf/baai/bge-small-en-v1.5` (384 dims, same as the pgvector column) |
| `HF_API_KEY` | Fallback embeddings provider, only used if the three vars above are unset |
| `API_LLM_BASE_URL` / `API_LLM_KEY` / `API_LLM_MODEL_NAME` | Fallback OpenAI-compatible LLM endpoint |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | Default LLM provider (default model `gemini-2.5-flash`) |
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_WHATSAPP_NUMBER` | WhatsApp webhook (optional) |
| `FRONTEND_URL` | Extra allowed CORS origin, if the frontend domain changes |

Without `AUTH_SECRET` the token secret is derived from `DATABASE_URL`, which
keeps sessions across restarts but is weaker and changes if the database URL
changes. Set it.

Switching embedding model means the stored vectors are no longer comparable — clear `financial_docs` and re-run `data/seed/ingest_pdfs.py`. Keep the width at 384 unless you also alter the `Vector(384)` column (`EMBEDDING_DIM` documents the expectation).

Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`. Tables and the `vector` extension are created on boot, so a fresh Supabase project works without running the seed scripts. `chat_sessions.user_id` is added on boot with an idempotent `ALTER TABLE`, and ownerless legacy chats are moved to the demo account.

**Frontend (Vercel).** `VITE_API_BASE` must be set to the public backend URL — Vite inlines it at build time, so adding it does nothing until you redeploy.

**Checking a deploy.** `GET /health/deps` reports whether each dependency is configured and reachable (no secrets echoed), including which LLM provider answered. Free Render instances sleep after ~15 minutes idle; the first request afterwards can take 60–90 seconds, so keep a keep-alive ping running if the demo link is public.

## Stack

`Python` · `FastAPI` · `PostgreSQL` · `pgvector` · `SQLAlchemy` · `sentence-transformers` · `Twilio` · `React` · `Vite`
