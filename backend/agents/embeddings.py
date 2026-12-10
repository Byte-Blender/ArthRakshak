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
PROVIDERS = [
    ("hf-inference", "sentence-transformers/all-MiniLM-L6-v2", "feature-extraction"),
    ("deepinfra", "sentence-transformers/all-minilm-l6-v2", "feature-extraction"),
]

# Remember which provider worked so a dead one is not retried on every call.
_preferred_provider = None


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


def embed_text(text: str) -> list:
    global _preferred_provider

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
