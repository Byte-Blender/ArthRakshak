# backend/agents/retrieval.py
"""
The retrieval half of RAG: find chunks, decide whether they are good enough,
diversify them, and hand back citations.

Pipeline:
  1. embed the query and pull a *wide* candidate pool (default 15) by cosine
     distance — cheap, and wide enough for reranking to have something to do;
  2. drop candidates below MIN_SIMILARITY, so an out-of-scope question returns
     nothing instead of three irrelevant chunks;
  3. rerank the survivors: a local cross-encoder when RERANK_MODEL is set,
     otherwise a BM25 keyword blend over the candidate pool. Vector similarity
     answers "is this topically related"; a reranker answers "does this
     actually answer the question";
  4. pick the final k with MMR so three near-duplicate chunks from one page
     cannot crowd out complementary ones;
  5. return the chunks with source / page / section so the answer can cite
     them, and a `degraded` flag when semantic search was unavailable.
"""
import logging
import math
import os
import re
from collections import Counter

from sqlalchemy import or_, select

from agents.embeddings import active_model, embed_text
from db.database import SessionLocal
from db.models import FinancialDoc

logger = logging.getLogger(__name__)

# How many chunks the prompt gets, how many candidates we look at first, and
# how sure a chunk has to be before it is allowed into the prompt at all.
TOP_K = int(os.getenv("RETRIEVAL_TOP_K", "3"))
CANDIDATE_POOL = int(os.getenv("RETRIEVAL_POOL", "15"))
# Cosine similarity, not distance. 0.30 is deliberately permissive: all-MiniLM
# puts unrelated financial text around 0.05-0.25 and a real match at 0.45+.
MIN_SIMILARITY = float(os.getenv("RETRIEVAL_MIN_SIMILARITY", "0.30"))
# 1.0 = pure relevance, 0.0 = pure diversity. 0.7 keeps the best chunk first
# while still refusing to fill the prompt with near-duplicates.
MMR_LAMBDA = float(os.getenv("RETRIEVAL_MMR_LAMBDA", "0.7"))

_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with",
    "is", "are", "was", "were", "be", "been", "do", "does", "did", "can",
    "could", "should", "would", "what", "how", "why", "when", "where", "who",
    "my", "me", "i", "you", "your", "it", "this", "that", "these", "those",
    "if", "at", "by", "from", "as", "about", "into", "than", "then", "there",
}

_cross_encoder = None


# ── Candidate generation ──────────────────────────────────
def _as_list(vector) -> list:
    """pgvector hands back numpy arrays or lists depending on the driver."""
    if vector is None:
        return []
    if hasattr(vector, "tolist"):
        return vector.tolist()
    return list(vector)


def _cosine(a: list, b: list) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def _semantic_candidates(query: str, pool: int) -> list[dict]:
    query_embedding = embed_text(query, kind="query")
    distance = FinancialDoc.embedding.cosine_distance(query_embedding).label("distance")

    db = SessionLocal()
    try:
        rows = db.execute(
            select(FinancialDoc, distance).order_by(distance).limit(pool)
        ).all()
    finally:
        db.close()

    candidates = []
    for doc, dist in rows:
        similarity = 1.0 - float(dist)
        candidates.append({
            "id": doc.id,
            "content": doc.content,
            "source": doc.source,
            "page": doc.page,
            "section": doc.section,
            "similarity": round(similarity, 4),
            "embedding": _as_list(doc.embedding),
            "stored_model": doc.embedding_model,
        })
    return candidates


def _keyword_candidates(query: str, pool: int) -> list[dict]:
    """
    Degraded retrieval used when the embeddings provider is unavailable (no
    credits, network down, bad key). Ranks chunks by keyword overlap so answers
    stay grounded instead of the whole chat failing.
    """
    terms = [t.lower() for t in re.findall(r"[A-Za-z]{3,}", query)][:6]
    if not terms:
        return []

    db = SessionLocal()
    try:
        docs = db.scalars(
            select(FinancialDoc)
            .where(or_(*[FinancialDoc.content.ilike(f"%{t}%") for t in terms]))
            .limit(60)
        ).all()
    finally:
        db.close()

    scored = []
    for doc in docs:
        lowered = doc.content.lower()
        hits = sum(1 for t in terms if t in lowered)
        # A single incidental word is not a match; require a third of the
        # terms (or the only term, for a one-word query).
        if hits < min(2, len(terms)):
            continue
        scored.append({
            "id": doc.id,
            "content": doc.content,
            "source": doc.source,
            "page": doc.page,
            "section": doc.section,
            "similarity": None,
            "embedding": [],
            "keyword_hits": hits,
        })

    scored.sort(key=lambda c: c["keyword_hits"], reverse=True)
    return scored[:pool]


# ── Reranking ─────────────────────────────────────────────
def _tokens(text: str) -> list[str]:
    return [
        t for t in re.findall(r"[a-z0-9]+", text.lower())
        if len(t) >= 3 and t not in _STOPWORDS
    ]


def _bm25_scores(query: str, texts: list[str]) -> list[float]:
    """Okapi BM25 over the candidate pool, normalised to 0..1."""
    query_terms = set(_tokens(query))
    if not query_terms or not texts:
        return [0.0] * len(texts)

    doc_tokens = [_tokens(t) for t in texts]
    total = len(doc_tokens)
    avg_len = (sum(len(d) for d in doc_tokens) / total) or 1.0

    doc_freq = Counter()
    for tokens in doc_tokens:
        for term in set(tokens):
            doc_freq[term] += 1

    k1, b = 1.5, 0.75
    scores = []
    for tokens in doc_tokens:
        freq = Counter(tokens)
        score = 0.0
        for term in query_terms:
            if term not in freq:
                continue
            idf = math.log(1 + (total - doc_freq[term] + 0.5) / (doc_freq[term] + 0.5))
            score += idf * (freq[term] * (k1 + 1)) / (
                freq[term] + k1 * (1 - b + b * len(tokens) / avg_len)
            )
        scores.append(score)

    peak = max(scores) or 0.0
    return [s / peak for s in scores] if peak else scores


def _cross_encoder_scores(query: str, texts: list[str]):
    """
    Optional local cross-encoder (RERANK_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2).
    Off by default: torch plus the model is ~400MB of RAM, which does not fit
    comfortably in a 512MB Render free instance next to FastAPI. When it is
    unavailable the BM25 blend below is used instead.
    """
    global _cross_encoder
    model_name = os.getenv("RERANK_MODEL", "").strip()
    if not model_name or not texts:
        return None

    try:
        if _cross_encoder is None:
            from sentence_transformers import CrossEncoder

            _cross_encoder = CrossEncoder(model_name)
        raw = _cross_encoder.predict([(query, text) for text in texts])
        values = [float(v) for v in raw]
    except Exception as exc:  # model download, OOM, torch missing
        logger.warning("Cross-encoder rerank unavailable (%s) — using BM25 blend", exc)
        return None

    low, high = min(values), max(values)
    if high - low < 1e-9:
        return [0.5] * len(values)
    return [(v - low) / (high - low) for v in values]


def rerank(query: str, candidates: list[dict]) -> list[dict]:
    """Blends vector similarity with a lexical/cross-encoder score in place."""
    if not candidates:
        return candidates

    texts = [c["content"] for c in candidates]
    lexical = _cross_encoder_scores(query, texts)
    if lexical is not None:
        for candidate, score in zip(candidates, lexical):
            similarity = candidate["similarity"] or 0.0
            candidate["score"] = round(0.7 * score + 0.3 * similarity, 4)
        return candidates

    bm25 = _bm25_scores(query, texts)
    for candidate, score in zip(candidates, bm25):
        similarity = candidate["similarity"]
        if similarity is None:  # keyword fallback has no vector score
            candidate["score"] = round(score, 4)
        else:
            candidate["score"] = round(0.65 * similarity + 0.35 * score, 4)
    return candidates


# ── Diversity ─────────────────────────────────────────────
def mmr(candidates: list[dict], k: int, lam: float = MMR_LAMBDA) -> list[dict]:
    """
    Maximal Marginal Relevance: repeatedly take the candidate with the best
    relevance-vs-similarity-to-already-picked trade-off. Candidates without
    vectors (keyword fallback) are ranked on relevance alone.
    """
    pool = sorted(candidates, key=lambda c: c["score"], reverse=True)
    selected: list[dict] = []

    while pool and len(selected) < k:
        best_index, best_value = 0, -math.inf
        for index, candidate in enumerate(pool):
            relevance = candidate["score"]
            redundancy = 0.0
            if candidate["embedding"] and selected:
                picked = [p["embedding"] for p in selected if p["embedding"]]
                if picked:
                    redundancy = max(
                        _cosine(candidate["embedding"], vector) for vector in picked
                    )
            value = lam * relevance - (1 - lam) * redundancy
            if value > best_value:
                best_index, best_value = index, value

        selected.append(pool.pop(best_index))

    return selected


# ── Public API ────────────────────────────────────────────
def _public(candidate: dict) -> dict:
    return {
        "id": candidate["id"],
        "source": candidate["source"],
        "page": candidate["page"],
        "section": candidate["section"],
        "similarity": candidate["similarity"],
        "score": candidate.get("score"),
        "content": candidate["content"],
    }


def retrieve(query: str, k: int = TOP_K, pool: int = CANDIDATE_POOL,
             min_similarity: float = MIN_SIMILARITY) -> dict:
    """
    Returns {"chunks", "context", "sources", "degraded", "reason"}.
    `chunks` is empty when nothing is relevant enough — that is a real answer
    ("I don't have this in my knowledge base"), not an error.
    """
    try:
        candidates = _semantic_candidates(query, pool)
    except Exception as exc:
        logger.warning("Semantic retrieval unavailable (%s) — using keyword fallback", exc)
        candidates = _keyword_candidates(query, pool)
        if not candidates:
            return {
                "chunks": [], "context": "", "sources": [],
                "degraded": True,
                "reason": f"embeddings unavailable and no keyword match: {exc}",
            }
        ranked = mmr(rerank(query, candidates), k)
        return {
            "chunks": ranked,
            "context": format_context(ranked),
            "sources": [_source(index, c) for index, c in enumerate(ranked, start=1)],
            "degraded": True,
            "reason": "embeddings unavailable; keyword retrieval used",
        }

    stale = {
        c["stored_model"] for c in candidates
        if c["stored_model"] and c["stored_model"] != active_model()
    }

    relevant = [
        c for c in candidates
        if c["similarity"] is not None and c["similarity"] >= min_similarity
    ]

    if not relevant:
        return {
            "chunks": [], "context": "", "sources": [],
            "degraded": False,
            "reason": (
                f"no chunk above similarity {min_similarity:.2f} "
                f"(best {max((c['similarity'] for c in candidates), default=0):.2f})"
            ),
        }

    ranked = mmr(rerank(query, relevant), k)
    reason = None
    if stale:
        reason = (
            "stored chunks were embedded with "
            f"{', '.join(sorted(stale))} but the active model is "
            f"{active_model()} — re-ingest financial_docs"
        )
        logger.warning("Embedding model mismatch: %s", reason)

    return {
        "chunks": ranked,
        "context": format_context(ranked),
        "sources": [_source(index, c) for index, c in enumerate(ranked, start=1)],
        "degraded": False,
        "reason": reason,
    }


def _source(index: int, candidate: dict) -> dict:
    return {
        "index": index,
        "source": candidate["source"] or "knowledge base",
        "page": candidate["page"],
        "section": candidate["section"],
        "similarity": candidate["similarity"],
    }


def format_context(chunks: list[dict]) -> str:
    """Numbered, cited blocks the prompt can refer to as [1], [2], …"""
    blocks = []
    for index, chunk in enumerate(chunks, start=1):
        location = chunk["source"] or "knowledge base"
        if chunk["page"]:
            location += f", page {chunk['page']}"
        if chunk["section"]:
            location += f" — {chunk['section']}"
        blocks.append(f"[{index}] ({location})\n{chunk['content']}")
    return "\n\n".join(blocks)


def retrieve_context(query: str, n_results: int = TOP_K) -> str:
    """Backwards-compatible string-only entry point."""
    return retrieve(query, k=n_results)["context"]
