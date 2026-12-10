# ArthRakshak

A financial-literacy platform for self-help groups (SHGs): a retrieval-augmented advisor, a WhatsApp assistant, and a trust graph built from group interactions.

**Live demo:** https://arthrakshak-three.vercel.app/

## What's inside

### Lakshmi — RAG financial advisor
- Document ingestion pulls text out of PDFs with `pdfplumber` (`agents/document_ingest.py`)
- 384-dim sentence-transformer embeddings (`agents/embeddings.py`)
- Chunks stored in PostgreSQL with **pgvector**; retrieval returns the top-3 matches
- Answers are generated from the retrieved context through a pluggable LLM client (hosted API or local `llama.cpp`)
- Served by FastAPI (`api/routes.py`); `POST /chat/stream` streams the answer over Server-Sent Events, `POST /chat` stays for non-streaming clients

### Saheli — WhatsApp financial assistant
- Twilio WhatsApp webhook (`api/saheli.py`), handling text and voice input
- Same knowledge base as the advisor, so a user without a smartphone app can still ask questions

### Temporal trust-graph scoring
- NetworkX graph of SHG members over rolling 2-hour windows (`agents/trust_graph.py`)
- Eigenvector centrality to find the connectors who actually carry information through the group

## Architecture

```
frontend/   React 19 + Vite single-page app
backend/
  main.py         FastAPI app, CORS config, /health
  api/routes.py   advisor endpoints
  api/saheli.py   Twilio webhook
  agents/         ingestion, embeddings, retrieval, LLM client, trust graph
  db/             SQLAlchemy models and pgvector setup
```

## Running locally

```bash
# backend
cd backend
pip install -r requirements.txt
# .env: DATABASE_URL=postgresql+psycopg2://..., plus the LLM provider key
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
| `EMBEDDING_BASE_URL` | OpenAI-compatible embeddings base, e.g. `https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1` |
| `EMBEDDING_API_KEY` | Token for that endpoint |
| `EMBEDDING_MODEL` | e.g. `@cf/baai/bge-small-en-v1.5` (384 dims, same as the pgvector column) |
| `HF_API_KEY` | Fallback embeddings provider, only used if the three vars above are unset |
| `API_LLM_BASE_URL` / `API_LLM_KEY` / `API_LLM_MODEL_NAME` | OpenAI-compatible LLM endpoint |
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_WHATSAPP_NUMBER` | WhatsApp webhook (optional) |
| `FRONTEND_URL` | Extra allowed CORS origin, if the frontend domain changes |

Switching embedding model means the stored vectors are no longer comparable — clear `financial_docs` and re-run `data/seed/ingest_pdfs.py`. Keep the width at 384 unless you also alter the `Vector(384)` column (`EMBEDDING_DIM` documents the expectation).

Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`. Tables and the `vector` extension are created on boot, so a fresh Supabase project works without running the seed scripts.

**Frontend (Vercel).** `VITE_API_BASE` must be set to the public backend URL — Vite inlines it at build time, so adding it does nothing until you redeploy.

**Checking a deploy.** `GET /health/deps` reports whether each dependency is configured and reachable (no secrets echoed). Free Render instances sleep after ~15 minutes idle; the first request afterwards can take 60–90 seconds, so keep a keep-alive ping running if the demo link is public.

## Stack

`Python` · `FastAPI` · `PostgreSQL` · `pgvector` · `SQLAlchemy` · `sentence-transformers` · `NetworkX` · `Twilio` · `React` · `Vite`
