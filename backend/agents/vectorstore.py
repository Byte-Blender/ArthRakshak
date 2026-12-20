# backend/agents/vectorstore.py
"""
LangChain PostgreSQL vector store (`langchain-postgres` PGVector).

PGVector owns the chunk tables:
  langchain_pg_collection  one row per logical collection
  langchain_pg_embedding   one row per chunk: embedding Vector(384), document
                           text, and JSONB metadata {source, page, section,
                           chunk_index, embedding_model}

Tables, the pgvector extension and the collection are created on first use,
so a fresh database needs no manual migration. The old `financial_docs`
table is no longer read or written and is kept untouched as a rollback
safety net.
"""

import logging
import os

from langchain_core.documents import Document
from langchain_postgres import PGVector
from langchain_postgres.vectorstores import DistanceStrategy
from sqlalchemy import func, or_

from agents.embeddings import get_embeddings
from db.database import engine

logger = logging.getLogger(__name__)

COLLECTION_NAME = os.getenv("PGVECTOR_COLLECTION", "financial_docs")
EMBEDDING_LENGTH = int(os.getenv("EMBEDDING_DIM", "384"))

_store: PGVector | None = None


def get_vectorstore() -> PGVector:
    """Process-wide PGVector store over the same engine the app already uses."""
    global _store
    if _store is None:
        _store = PGVector(
            embeddings=get_embeddings(),
            collection_name=COLLECTION_NAME,
            connection=engine,
            embedding_length=EMBEDDING_LENGTH,
            distance_strategy=DistanceStrategy.COSINE,
            use_jsonb=True,
        )
    return _store


def reset_vectorstore() -> None:
    """Drop the cached store (after replacing the engine/config in tests)."""
    global _store
    _store = None


# ── Store helpers used by ingestion, retrieval and diagnostics ───
def count_chunks() -> int:
    store = get_vectorstore()
    with store.session_maker() as session:
        collection = store.get_collection(session)
        if not collection:
            return 0
        return int(
            session.query(func.count(store.EmbeddingStore.id))
            .filter(store.EmbeddingStore.collection_id == collection.uuid)
            .scalar()
            or 0
        )


def delete_source(source: str) -> int:
    """Delete every stored chunk whose metadata `source` matches `source`."""
    store = get_vectorstore()
    with store.session_maker() as session:
        collection = store.get_collection(session)
        if not collection:
            return 0
        rows = (
            session.query(store.EmbeddingStore.id)
            .filter(
                store.EmbeddingStore.collection_id == collection.uuid,
                store.EmbeddingStore.cmetadata["source"].astext == source,
            )
            .all()
        )
        ids = [str(row[0]) for row in rows]

    if ids:
        store.delete(ids=ids, collection_only=True)
    return len(ids)


def add_documents(documents: list[Document]) -> list[str]:
    """Embed and store LangChain Documents through PGVector."""
    if not documents:
        return []
    return get_vectorstore().add_documents(documents)


def _as_list(vector) -> list:
    if vector is None:
        return []
    if hasattr(vector, "tolist"):
        return vector.tolist()
    return list(vector)


def embeddings_for_ids(ids: list[str]) -> dict[str, list[float]]:
    """Stored vectors for candidate ids, used by the MMR compressor."""
    if not ids:
        return {}
    store = get_vectorstore()
    with store.session_maker() as session:
        rows = (
            session.query(store.EmbeddingStore.id, store.EmbeddingStore.embedding)
            .filter(store.EmbeddingStore.id.in_(ids))
            .all()
        )
    return {str(row_id): _as_list(vector) for row_id, vector in rows}


def keyword_search_documents(terms: list[str], limit: int = 60) -> list[Document]:
    """
    Degraded keyword candidate fetch over the PGVector embedding table, used
    when the embedding provider is unavailable. Returns LangChain Documents
    with the same metadata shape as vector search.
    """
    if not terms:
        return []
    store = get_vectorstore()
    with store.session_maker() as session:
        collection = store.get_collection(session)
        if not collection:
            return []
        table = store.EmbeddingStore
        rows = (
            session.query(table)
            .filter(
                table.collection_id == collection.uuid,
                or_(*[table.document.ilike(f"%{term}%") for term in terms]),
            )
            .limit(limit)
            .all()
        )
        return [
            Document(
                id=str(row.id),
                page_content=row.document,
                metadata=dict(row.cmetadata or {}),
            )
            for row in rows
        ]
