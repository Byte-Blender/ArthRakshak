# backend/agents/retrieval.py
"""
The retrieval half of RAG, built as LangChain runnables over PGVector.

Pipeline:
  1. `GuideRetriever` (a LangChain `BaseRetriever`) embeds the query and
     fetches a wide candidate pool (default 15) from the PGVector store —
     cheap, and wide enough for reranking to have something to do;
  2. `SimilarityThresholdCompressor` drops candidates below MIN_SIMILARITY,
     so an out-of-scope question returns nothing instead of three irrelevant
     chunks;
  3. `RerankCompressor` reranks the survivors: a local cross-encoder when
     RERANK_MODEL is set, otherwise a BM25 keyword blend over the pool;
  4. `MmrCompressor` picks the final k with maximal marginal relevance, using
     the stored vectors (fetched by id) so near-duplicate chunks from one page
     cannot crowd out complementary ones;
  5. `retrieve()` returns the chunks with source / page / section so the
     answer can cite them, and a `degraded` flag when semantic search was
     unavailable.
"""

import logging
import math
import os
import re
from collections import Counter

from langchain_core.documents import BaseDocumentCompressor, Document
from langchain_core.retrievers import BaseRetriever
from pydantic import PrivateAttr

from agents.embeddings import active_model
from agents.vectorstore import (
    embeddings_for_ids,
    get_vectorstore,
    keyword_search_documents,
)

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
def _cosine(a: list, b: list) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def _semantic_documents(query: str, pool: int) -> list[Document]:
    """Vector candidate fetch through the PGVector store."""
    rows = get_vectorstore().similarity_search_with_score(query, k=pool)
    documents = []
    for doc, distance in rows:
        metadata = dict(doc.metadata or {})
        metadata["similarity"] = round(1.0 - float(distance), 4)
        documents.append(
            Document(id=str(doc.id) if doc.id is not None else None,
                     page_content=doc.page_content, metadata=metadata)
        )
    return documents


def _keyword_documents(query: str, pool: int) -> list[Document]:
    """
    Degraded retrieval used when the embeddings provider is unavailable (no
    credits, network down, bad key). Ranks chunks by keyword overlap so answers
    stay grounded instead of the whole chat failing.
    """
    terms = [t.lower() for t in re.findall(r"[A-Za-z]{3,}", query)][:6]
    if not terms:
        return []

    scored = []
    for doc in keyword_search_documents(terms, limit=60):
        lowered = doc.page_content.lower()
        hits = sum(1 for term in terms if term in lowered)
        # A single incidental word is not a match; require a third of the
        # terms (or the only term, for a one-word query).
        if hits < min(2, len(terms)):
            continue
        metadata = dict(doc.metadata or {})
        metadata["similarity"] = None
        metadata["keyword_hits"] = hits
        scored.append(Document(id=doc.id, page_content=doc.page_content, metadata=metadata))

    scored.sort(key=lambda d: d.metadata["keyword_hits"], reverse=True)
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


class SimilarityThresholdCompressor(BaseDocumentCompressor):
    """Drops candidates below the cosine similarity cut-off."""

    min_similarity: float = MIN_SIMILARITY

    def compress_documents(
        self, documents, query, callbacks=None
    ) -> list[Document]:
        kept = []
        for doc in documents:
            similarity = doc.metadata.get("similarity")
            if similarity is None or similarity >= self.min_similarity:
                kept.append(doc)
        return kept


class RerankCompressor(BaseDocumentCompressor):
    """Blends vector similarity with a lexical/cross-encoder score."""

    def compress_documents(
        self, documents, query, callbacks=None
    ) -> list[Document]:
        documents = list(documents)
        if not documents:
            return documents

        texts = [doc.page_content for doc in documents]
        lexical = _cross_encoder_scores(query, texts)
        if lexical is not None:
            for doc, score in zip(documents, lexical):
                similarity = doc.metadata.get("similarity") or 0.0
                doc.metadata["score"] = round(0.7 * score + 0.3 * similarity, 4)
            return documents

        bm25 = _bm25_scores(query, texts)
        for doc, score in zip(documents, bm25):
            similarity = doc.metadata.get("similarity")
            if similarity is None:  # keyword fallback has no vector score
                doc.metadata["score"] = round(score, 4)
            else:
                doc.metadata["score"] = round(0.65 * similarity + 0.35 * score, 4)
        return documents


# ── Diversity ─────────────────────────────────────────────
class MmrCompressor(BaseDocumentCompressor):
    """
    Maximal Marginal Relevance: repeatedly take the candidate with the best
    relevance-vs-similarity-to-already-picked trade-off. Candidates without
    vectors (keyword fallback) are ranked on relevance alone.
    """

    k: int = TOP_K
    lam: float = MMR_LAMBDA

    def compress_documents(
        self, documents, query, callbacks=None
    ) -> list[Document]:
        pool = sorted(
            documents,
            key=lambda doc: doc.metadata.get("score") or 0.0,
            reverse=True,
        )
        if not pool:
            return []

        # Stored vectors give the redundancy term its cosine similarity. The
        # embeddings provider is not called again here.
        semantic_ids = [
            str(doc.id) for doc in pool
            if doc.id is not None and doc.metadata.get("similarity") is not None
        ]
        try:
            stored = embeddings_for_ids(semantic_ids)
        except Exception as exc:
            logger.warning("MMR embeddings unavailable (%s) — relevance only", exc)
            stored = {}

        for doc in pool:
            if doc.metadata.get("similarity") is None:
                doc.metadata["_embedding"] = []
            else:
                doc.metadata["_embedding"] = stored.get(str(doc.id), [])

        selected: list[Document] = []
        while pool and len(selected) < self.k:
            picked = [
                doc.metadata["_embedding"] for doc in selected
                if doc.metadata.get("_embedding")
            ]
            best_index, best_value = 0, -math.inf
            for index, candidate in enumerate(pool):
                relevance = candidate.metadata.get("score") or 0.0
                redundancy = 0.0
                vector = candidate.metadata.get("_embedding")
                if vector and picked:
                    redundancy = max(_cosine(vector, chosen) for chosen in picked)
                value = self.lam * relevance - (1 - self.lam) * redundancy
                if value > best_value:
                    best_index, best_value = index, value
            selected.append(pool.pop(best_index))

        for doc in selected:
            doc.metadata.pop("_embedding", None)
        return selected


# ── Retriever ─────────────────────────────────────────────
class GuideRetriever(BaseRetriever):
    """
    LangChain retriever for Guide: PGVector candidate fetch with keyword
    fallback, then threshold -> rerank -> MMR compressors in one `invoke()`.
    """

    k: int = TOP_K
    pool: int = CANDIDATE_POOL
    min_similarity: float = MIN_SIMILARITY

    _degraded: bool = PrivateAttr(default=False)
    _reason: str | None = PrivateAttr(default=None)

    def _get_relevant_documents(self, query: str, *, run_manager=None) -> list[Document]:
        self._degraded = False
        self._reason = None

        try:
            candidates = _semantic_documents(query, self.pool)
        except Exception as exc:
            logger.warning(
                "Semantic retrieval unavailable (%s) — using keyword fallback", exc
            )
            self._degraded = True
            candidates = _keyword_documents(query, self.pool)
            if not candidates:
                self._reason = (
                    f"embeddings unavailable and no keyword match: {exc}"
                )
                return []
            self._reason = "embeddings unavailable; keyword retrieval used"
            relevant = candidates
        else:
            stale = {
                doc.metadata.get("embedding_model")
                for doc in candidates
                if doc.metadata.get("embedding_model")
                and doc.metadata.get("embedding_model") != active_model()
            }
            relevant = SimilarityThresholdCompressor(
                min_similarity=self.min_similarity
            ).compress_documents(candidates, query)
            if not relevant:
                best = max(
                    (doc.metadata.get("similarity") or 0.0 for doc in candidates),
                    default=0.0,
                )
                self._reason = (
                    f"no chunk above similarity {self.min_similarity:.2f} "
                    f"(best {best:.2f})"
                )
                return []
            if stale:
                self._reason = (
                    "stored chunks were embedded with "
                    f"{', '.join(sorted(stale))} but the active model is "
                    f"{active_model()} — re-ingest PDFs (data/seed/ingest_pdfs.py)"
                )
                logger.warning("Embedding model mismatch: %s", self._reason)

        reranked = RerankCompressor().compress_documents(relevant, query)
        return MmrCompressor(k=self.k).compress_documents(reranked, query)


# ── Public API ────────────────────────────────────────────
def _doc_to_chunk(doc: Document) -> dict:
    metadata = doc.metadata or {}
    return {
        "id": doc.id if doc.id is not None else metadata.get("id"),
        "source": metadata.get("source"),
        "page": metadata.get("page"),
        "section": metadata.get("section"),
        "similarity": metadata.get("similarity"),
        "score": metadata.get("score"),
        "content": doc.page_content,
    }


def retrieve(query: str, k: int = TOP_K, pool: int = CANDIDATE_POOL,
             min_similarity: float = MIN_SIMILARITY) -> dict:
    """
    Returns {"chunks", "context", "sources", "degraded", "reason"}.
    `chunks` is empty when nothing is relevant enough — that is a real answer
    ("I don't have this in my knowledge base"), not an error.
    """
    retriever = GuideRetriever(k=k, pool=pool, min_similarity=min_similarity)
    documents = retriever.invoke(query)
    chunks = [_doc_to_chunk(doc) for doc in documents]

    return {
        "chunks": chunks,
        "context": format_context(chunks),
        "sources": [_source(index, chunk) for index, chunk in enumerate(chunks, start=1)],
        "degraded": retriever._degraded,
        "reason": retriever._reason,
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
