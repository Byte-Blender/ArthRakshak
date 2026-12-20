# backend/agents/embeddings.py

import logging
import os
import requests
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "../.env"))

logger = logging.getLogger(__name__)

# The pgvector column is Vector(384) and every stored chunk was produced at that
# width, so a provider returning a different size is rejected rather than
# silently mixing incompatible spaces (which makes retrieval return garbage
# instead of failing).
EXPECTED_DIM = int(os.getenv("EMBEDDING_DIM", "384"))

# ── Primary: any OpenAI-compatible /v1/embeddings endpoint ──
# Covers Cloudflare Workers AI, Google Gemini, Jina, OpenAI and friends by
# changing three environment variables, no code change:
#   EMBEDDING_BASE_URL=https://api.cloudflare.com/client/v4/accounts/<id>/ai/v1
#   EMBEDDING_API_KEY=<token>
#   EMBEDDING_MODEL=@cf/baai/bge-small-en-v1.5
# HuggingFace's router serves the same model under different *tasks* depending
# on the provider, and its free Inference Providers credits run out. It stays
# here as a fallback for anyone still holding credits.
#
# HF_EMBEDDING_MODEL switches the HuggingFace model without a code change.
# `bge-small-en-v1.5` is also 384-dim (so the pgvector column and
# EXPECTED_DIM stay as they are) and scores better than MiniLM on retrieval
# benchmarks, but a switch means the stored vectors are no longer comparable:
# clear `financial_docs` and re-run data/seed/ingest_pdfs.py.
DEFAULT_HF_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
HF_MODEL = os.getenv("HF_EMBEDDING_MODEL", DEFAULT_HF_MODEL).strip()

PROVIDERS = [
    ("hf-inference", HF_MODEL, "feature-extraction"),
    ("deepinfra", HF_MODEL.lower(), "feature-extraction"),
]

# bge/e5 models are trained with an instruction prefix on the query side. It
# must be used at query time only, never when embedding stored chunks.
_BGE_QUERY_PREFIX = (
    "Represent this sentence for searching relevant passages: "
)
# Remember which provider worked so a dead one is not retried on every call.
_preferred_provider = None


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



def active_provider() -> str | None:
    """Which provider last produced a vector, for /health/deps."""
    return _preferred_provider


def openai_compatible_configured() -> bool:
    return bool(os.getenv("EMBEDDING_BASE_URL") and os.getenv("EMBEDDING_MODEL"))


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


def _check_dim(vector: list, provider: str, failures: list):
    if len(vector) != EXPECTED_DIM:
        failures.append(
            f"{provider}: returned {len(vector)} dims, expected {EXPECTED_DIM}. "
            "Changing model width needs the pgvector column altered and the "
            "chunks re-ingested."
        )
        return None
    return vector


def _embed_openai_compatible(text: str, failures: list):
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

        body = response.json()
        vector = body["data"][0]["embedding"]
        return _check_dim(vector, provider, failures)

    except Exception as exc:
        failures.append(f"{provider}: {type(exc).__name__}: {exc}")
        return None


def _embed_huggingface(text: str, failures: list):
    api_key = os.getenv("HF_API_KEY")
    if not api_key:
        return None

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {"inputs": text, "normalize": True}

    providers = PROVIDERS
    if _preferred_provider:
        providers = sorted(
            PROVIDERS,
            key=lambda p: 0 if _preferred_provider.endswith(p[0]) else 1,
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
            checked = _check_dim(vector, provider, failures)
            if checked:
                return checked

        except requests.RequestException as exc:
            failures.append(f"{provider}: {type(exc).__name__}: {exc}")

    return None


def embed_text(text: str, kind: str = "passage") -> list:
    """
    kind="passage" for chunks that are stored, kind="query" for a search
    string. They differ only when the model wants a query instruction prefix.
    """
    global _preferred_provider

    if kind == "query":
        prefix = query_prefix()
        if prefix and not text.startswith(prefix):
            text = prefix + text

    failures = []

    vector = _embed_openai_compatible(text, failures)
    if vector:
        _preferred_provider = f"openai-compatible:{os.getenv('EMBEDDING_MODEL')}"
        return vector

    vector = _embed_huggingface(text, failures)
    if vector:
        return vector

    if not failures:
        raise ValueError(
            "No embedding provider configured. Set EMBEDDING_BASE_URL / "
            "EMBEDDING_API_KEY / EMBEDDING_MODEL, or HF_API_KEY."
        )

    raise RuntimeError("All embedding providers failed -> " + " | ".join(failures))
