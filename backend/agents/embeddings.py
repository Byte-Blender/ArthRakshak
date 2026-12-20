# backend/agents/embeddings.py
"""
LangChain `Embeddings` implementation backed by free HTTP embedding providers.

`BackendEmbeddings` implements embed_documents / embed_query so it can be
handed straight to LangChain's PGVector store (`agents/vectorstore.py`):

  - primary: any OpenAI-compatible /v1/embeddings endpoint
    (EMBEDDING_BASE_URL / EMBEDDING_API_KEY / EMBEDDING_MODEL), e.g.
    Cloudflare Workers AI's `@cf/baai/bge-small-en-v1.5`
  - fallback: HuggingFace Inference Providers router (HF_API_KEY) with
    HF_EMBEDDING_MODEL (default all-MiniLM-L6-v2; BAAI/bge-small-en-v1.5 is
    also 384-dim and scores better on retrieval — switching needs re-ingest)

The pgvector column is 384-dim, so every vector is checked against
EXPECTED_DIM rather than silently mixing spaces.
"""

import logging
import os

import requests
from dotenv import load_dotenv
from langchain_core.embeddings import Embeddings

load_dotenv(os.path.join(os.path.dirname(__file__), "../.env"))

logger = logging.getLogger(__name__)

# The stored chunks were produced at this width, so a provider returning a
# different size is rejected instead of breaking retrieval silently.
EXPECTED_DIM = int(os.getenv("EMBEDDING_DIM", "384"))

DEFAULT_HF_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
HF_MODEL = os.getenv("HF_EMBEDDING_MODEL", DEFAULT_HF_MODEL).strip()

PROVIDERS = [
    ("hf-inference", HF_MODEL, "feature-extraction"),
    ("deepinfra", HF_MODEL.lower(), "feature-extraction"),
]

# bge models are trained with an instruction prefix on the query side only,
# never on stored chunks.
_BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def openai_compatible_configured() -> bool:
    return bool(os.getenv("EMBEDDING_BASE_URL") and os.getenv("EMBEDDING_MODEL"))


def active_model() -> str:
    """Name of the model whose vectors retrieval must be compared against."""
    if openai_compatible_configured():
        return os.getenv("EMBEDDING_MODEL", "").strip() or "unknown"
    return HF_MODEL


def query_prefix() -> str:
    """Prefix applied to queries only. Override with EMBEDDING_QUERY_PREFIX."""
    override = os.getenv("EMBEDDING_QUERY_PREFIX")
    if override is not None:
        return override
    return _BGE_QUERY_PREFIX if "bge" in active_model().lower() else ""


def _router_url(provider: str, model: str, task: str) -> str:
    return f"https://router.huggingface.co/{provider}/models/{model}/pipeline/{task}"


def _coerce_vector(payload) -> list:
    """The API may return a flat vector or [vector] for a single input."""
    vector = payload
    if isinstance(vector, list) and vector and isinstance(vector[0], list):
        vector = vector[0]
    if not isinstance(vector, list):
        raise ValueError(f"Unexpected embedding payload type: {type(vector).__name__}")
    return vector


class BackendEmbeddings(Embeddings):
    """LangChain Embeddings over the configured HTTP providers."""

    def __init__(self):
        self._preferred_provider: str | None = None

    # ── provider bookkeeping ──────────────────────────────
    def active_provider(self) -> str | None:
        return self._preferred_provider

    def _check_dim(self, vector: list, provider: str, failures: list):
        if len(vector) != EXPECTED_DIM:
            failures.append(
                f"{provider}: returned {len(vector)} dims, expected {EXPECTED_DIM}. "
                "Changing model width needs the pgvector column altered and the "
                "chunks re-ingested."
            )
            return None
        return [float(value) for value in vector]

    def _embed_openai_compatible(self, text: str, failures: list):
        base_url = os.getenv("EMBEDDING_BASE_URL")
        api_key = os.getenv("EMBEDDING_API_KEY")
        model = os.getenv("EMBEDDING_MODEL")

        if not (base_url and model):
            return None

        provider = f"openai-compatible:{model}"
        try:
            response = requests.post(
                f"{base_url.rstrip('/')}/embeddings",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={"model": model, "input": text},
                timeout=30,
            )

            if response.status_code != 200:
                failures.append(
                    f"{provider}: HTTP {response.status_code} {response.text[:180].strip()}"
                )
                return None

            vector = response.json()["data"][0]["embedding"]
            checked = self._check_dim(vector, provider, failures)
            if checked is not None:
                self._preferred_provider = provider
            return checked

        except Exception as exc:
            failures.append(f"{provider}: {type(exc).__name__}: {exc}")
            return None

    def _embed_huggingface(self, text: str, failures: list):
        api_key = os.getenv("HF_API_KEY")
        if not api_key:
            return None

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {"inputs": text, "normalize": True}

        providers = PROVIDERS
        if self._preferred_provider:
            providers = sorted(
                PROVIDERS,
                key=lambda p: 0 if self._preferred_provider.endswith(p[0]) else 1,
            )

        for provider, model, task in providers:
            try:
                response = requests.post(
                    _router_url(provider, model, task),
                    headers=headers,
                    json=payload,
                    timeout=30,
                )

                if response.status_code != 200:
                    failures.append(
                        f"{provider}: HTTP {response.status_code} "
                        f"{response.text[:180].strip()}"
                    )
                    continue

                vector = _coerce_vector(response.json())
                checked = self._check_dim(vector, provider, failures)
                if checked is not None:
                    self._preferred_provider = provider
                    return checked

            except requests.RequestException as exc:
                failures.append(f"{provider}: {type(exc).__name__}: {exc}")

        return None

    def _embed_one(self, text: str) -> list[float]:
        failures: list[str] = []

        vector = self._embed_openai_compatible(text, failures)
        if vector is not None:
            return vector

        vector = self._embed_huggingface(text, failures)
        if vector is not None:
            return vector

        if not failures:
            raise ValueError(
                "No embedding provider configured. Set EMBEDDING_BASE_URL / "
                "EMBEDDING_API_KEY / EMBEDDING_MODEL, or HF_API_KEY."
            )

        raise RuntimeError("All embedding providers failed -> " + " | ".join(failures))

    # ── LangChain Embeddings interface ────────────────────
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        prefix = query_prefix()
        if prefix and not text.startswith(prefix):
            text = prefix + text
        return self._embed_one(text)


_instance: BackendEmbeddings | None = None


def get_embeddings() -> BackendEmbeddings:
    global _instance
    if _instance is None:
        _instance = BackendEmbeddings()
    return _instance


def active_provider() -> str | None:
    """Which provider last produced a vector, for /health/deps."""
    return get_embeddings().active_provider()


def embed_text(text: str, kind: str = "passage") -> list:
    """
    Thin imperative wrapper kept for callers that just need a vector.
    kind="query" applies the model's query prefix; "passage" does not.
    """
    embeddings = get_embeddings()
    return embeddings.embed_query(text) if kind == "query" else embeddings.embed_documents([text])[0]
