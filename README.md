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
  and chunks it on **structure, not character count**: headings start a new
  chunk (and are stored as the chunk's section, prefixed onto the chunk body),
  table rows and list items are atomic blocks, and a chunk never spans pages
- Each chunk stores its `source`, `page`, `section`, `chunk_index` and the
  `embedding_model` that produced its vector; legacy chunks with NULL metadata
  remain retrievable
- 384-dim embeddings (`agents/embeddings.py`); chunks live in PostgreSQL with
  **pgvector**
- Retrieval (`agents/retrieval.py`) is a five-step pipeline:
  1. fetch a wide candidate pool (15) by cosine distance;
  2. drop anything below `RETRIEVAL_MIN_SIMILARITY` (default 0.30), so an
     out-of-scope question gets *no* context instead of three irrelevant chunks;
  3. rerank survivors with BM25 keyword blending (or an optional local
     cross-encoder when `RERANK_MODEL` is set);
  4. pick the final top-k with **MMR** so near-duplicate chunks from one page
     cannot crowd out complementary ones;
  5. return numbered citations `[1] (file.pdf, page 4 — 2. Loans)`
- Answers are instructed to cite blocks inline and to say "I don't have that in
  my knowledge base" when the blocks do not cover the question; `POST /chat`
  and the `sources` SSE event expose the source list to the UI, which renders
  it under the answer
- `POST /chat/stream` streams the answer over Server-Sent Events; `POST /chat`
  stays for non-streaming clients and as an automatic fallback
- Keyword retrieval takes over when the embedding provider is unavailable, so
  chat degrades instead of failing
- **Retrieval eval**: `data/eval/retrieval_cases.json` holds 20 hand-labelled
  cases (17 in-domain, 3 out-of-scope refusals). `python backend/eval_retrieval.py`
  reports hit@1, hit@3, MRR, precision and refusal rate of the live pipeline;
  `--save --label <name>` records a run, `--compare` diffs the last two
- **Embedding A/B**: set `HF_EMBEDDING_MODEL=BAAI/bge-small-en-v1.5` (also
  384-dim, so no schema change), clear `financial_docs`, re-run the ingest
  script, and compare eval scores against the MiniLM baseline. Retrieval warns
  when stored vectors were built with a different model than the active one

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
| `HF_EMBEDDING_MODEL` | HuggingFace embeddings model (default `sentence-transformers/all-MiniLM-L6-v2`; `BAAI/bge-small-en-v1.5` is the 384-dim alternative) |
| `RETRIEVAL_TOP_K` / `RETRIEVAL_POOL` | Final chunks in the prompt (3) / candidates fetched first (15) |
| `RETRIEVAL_MIN_SIMILARITY` | Cosine similarity cut-off (default 0.30) |
| `RETRIEVAL_MMR_LAMBDA` | MMR relevance-vs-diversity trade-off (default 0.7) |
| `RERANK_MODEL` | Optional local cross-encoder (e.g. `cross-encoder/ms-marco-MiniLM-L-6-v2`); off by default because torch + model is ~400MB RAM, which does not fit a 512MB free Render instance alongside FastAPI. Without it the BM25 blend is used |
| `API_LLM_BASE_URL` / `API_LLM_KEY` / `API_LLM_MODEL_NAME` | Fallback OpenAI-compatible LLM endpoint |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | Default LLM provider (default model `gemini-2.5-flash`) |
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_WHATSAPP_NUMBER` | WhatsApp webhook (optional) |
| `FRONTEND_URL` | Extra allowed CORS origin, if the frontend domain changes |

Without `AUTH_SECRET` the token secret is derived from `DATABASE_URL`, which
keeps sessions across restarts but is weaker and changes if the database URL
changes. Set it.

Switching embedding model means the stored vectors are no longer comparable — clear `financial_docs` and re-run `data/seed/ingest_pdfs.py`. Keep the width at 384 unless you also alter the `Vector(384)` column (`EMBEDDING_DIM` documents the expectation). Chunks ingested before chunk metadata existed have NULL `page`/`section`; re-running the ingest script backfills them with the new structure-aware chunker. The new columns are added on boot with idempotent `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, so deploying needs no manual migration.

Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`. Tables and the `vector` extension are created on boot, so a fresh Supabase project works without running the seed scripts. `chat_sessions.user_id` is added on boot with an idempotent `ALTER TABLE`, and ownerless legacy chats are moved to the demo account.

**Frontend (Vercel).** `VITE_API_BASE` must be set to the public backend URL — Vite inlines it at build time, so adding it does nothing until you redeploy.

**Checking a deploy.** `GET /health/deps` reports whether each dependency is configured and reachable (no secrets echoed), including which LLM provider answered. Free Render instances sleep after ~15 minutes idle; the first request afterwards can take 60–90 seconds, so keep a keep-alive ping running if the demo link is public.

## Stack

`Python` · `FastAPI` · `PostgreSQL` · `pgvector` · `SQLAlchemy` · `sentence-transformers` · `Twilio` · `React` · `Vite`
