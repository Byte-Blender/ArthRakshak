# backend/agents/llm_client.py
"""
LLM access through LangChain chat models.

Gemini (langchain-google-genai) is the default provider; the fallback is an
OpenAI-compatible endpoint — `ChatGroq` when API_LLM_BASE_URL points at Groq,
otherwise `ChatOpenAI` for any compatible base URL (OpenAI, Azure, another
gateway). The order and env vars are unchanged from before.

Chains get a runnable from `get_chat_model(max_tokens=..., temperature=...)`
and pipe a prompt into it, e.g. `prompt | get_chat_model() | StrOutputParser()`.
Non-streaming calls use LangChain's `.with_fallbacks([...])`; streaming keeps
an explicit "no provider switch after the first token" guard because splicing
two models' output into one answer is worse than an error.
"""

import logging
import os
from collections.abc import Iterator
from typing import Any

from dotenv import load_dotenv
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import Runnable

load_dotenv(os.path.join(os.path.dirname(__file__), "../.env"))

logger = logging.getLogger(__name__)

GEMINI_DEFAULT_MODEL = "gemini-2.5-flash"
REQUEST_TIMEOUT = 60
HEALTH_PROMPT = "Reply with the single word: ok"

# Which provider actually produced the last answer, for /health/deps.
_active_provider: str | None = None


def active_llm_provider() -> str | None:
    return _active_provider


class _ProviderTracker(BaseCallbackHandler):
    """Records which chat model started answering (the last one to start wins,
    which is the fallback when the primary failed)."""

    def on_chat_model_start(
        self, serialized, messages, *, run_id=None, tags=None, metadata=None, **kwargs
    ):
        global _active_provider
        label = (metadata or {}).get("provider_label")
        if label:
            _active_provider = label


_tracker = _ProviderTracker()


# ── Provider configuration ────────────────────────────────
def _provider_specs() -> list[dict]:
    """Configured providers in priority order: Gemini first, fallback second."""
    specs: list[dict] = []

    if os.getenv("GEMINI_API_KEY"):
        model = (os.getenv("GEMINI_MODEL") or GEMINI_DEFAULT_MODEL).strip()
        specs.append({
            "kind": "gemini",
            "label": f"gemini:{model}",
            "model": model,
            "api_key": os.getenv("GEMINI_API_KEY"),
        })

    base_url = os.getenv("API_LLM_BASE_URL")
    api_key = os.getenv("API_LLM_KEY")
    model_name = os.getenv("API_LLM_MODEL_NAME")
    if base_url and api_key and model_name:
        kind = "groq" if "groq.com" in base_url.lower() else "openai"
        specs.append({
            "kind": kind,
            "label": model_name,
            "model": model_name,
            "base_url": base_url,
            "api_key": api_key,
        })

    return specs


def configured_providers() -> list[str]:
    """Provider labels in priority order, without a network call."""
    labels = []
    if os.getenv("GEMINI_API_KEY"):
        labels.append(f"gemini:{os.getenv('GEMINI_MODEL', GEMINI_DEFAULT_MODEL)}")
    if os.getenv("API_LLM_BASE_URL") and os.getenv("API_LLM_KEY"):
        labels.append(f"fallback:{os.getenv('API_LLM_MODEL_NAME')}")
    return labels


def _build_model(spec: dict, max_tokens: int, temperature: float):
    """Instantiate one LangChain chat model for a provider spec."""
    kind = spec["kind"]

    if kind == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=spec["model"],
            google_api_key=spec["api_key"],
            temperature=temperature,
            max_output_tokens=max_tokens,
            timeout=REQUEST_TIMEOUT,
            max_retries=1,
        )

    if kind == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(
            model=spec["model"],
            api_key=spec["api_key"],
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=REQUEST_TIMEOUT,
            max_retries=1,
        )

    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=spec["model"],
        base_url=spec["base_url"],
        api_key=spec["api_key"],
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=REQUEST_TIMEOUT,
        max_retries=1,
    )


def _tagged_model(spec: dict, max_tokens: int, temperature: float):
    model = _build_model(spec, max_tokens, temperature)
    return model.with_config(
        metadata={"provider_label": spec["label"]},
        callbacks=[_tracker],
    )


# ── Model resolution ──────────────────────────────────────
def get_chat_model(max_tokens: int = 800, temperature: float = 0.3) -> Runnable:
    """
    Returns a LangChain runnable: a single chat model, or the primary wrapped
    with `.with_fallbacks([fallback])`. Accepts a string or chat messages and
    yields an AIMessage.
    """
    specs = _provider_specs()
    if not specs:
        raise ValueError(
            "No LLM provider configured. Set GEMINI_API_KEY, or "
            "API_LLM_BASE_URL / API_LLM_KEY / API_LLM_MODEL_NAME."
        )

    models = [_tagged_model(spec, max_tokens, temperature) for spec in specs]
    if len(models) == 1:
        return models[0]
    return models[0].with_fallbacks(models[1:])


# ── Text helpers ──────────────────────────────────────────
def message_text(message: Any) -> str:
    """Plain text from an AIMessage / string, including Gemini content blocks."""
    if isinstance(message, str):
        return message
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return str(content or "")


# ── Streaming with the no-splice guard ────────────────────
def stream_text(messages: Any, max_tokens: int = 800, temperature: float = 0.3) -> Iterator[str]:
    """
    Streams plain-text deltas from the first provider that produces output.
    A failure after tokens have been emitted raises instead of switching
    providers mid-answer.
    """
    global _active_provider

    failures: list[str] = []
    specs = _provider_specs()
    if not specs:
        raise ValueError(
            "No LLM provider configured. Set GEMINI_API_KEY, or "
            "API_LLM_BASE_URL / API_LLM_KEY / API_LLM_MODEL_NAME."
        )

    for spec in specs:
        emitted = False
        try:
            model = _tagged_model(spec, max_tokens, temperature)
            for chunk in model.stream(messages):
                text = message_text(chunk)
                if not text:
                    continue
                emitted = True
                _active_provider = spec["label"]
                yield text
        except Exception as exc:
            logger.warning("LLM stream %s failed: %s", spec["label"], exc)
            if emitted:
                raise RuntimeError(
                    f"{spec['label']} failed mid-stream after partial output: "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
            failures.append(f"{spec['label']}: {type(exc).__name__}: {exc}")
            continue

        if emitted:
            return
        failures.append(f"{spec['label']}: empty stream")

    raise RuntimeError("All LLM providers failed -> " + " | ".join(failures))


def generate_text(prompt: Any, max_tokens: int = 400, temperature: float = 0.3) -> str:
    """Single-shot text generation through the LangChain fallback chain."""
    chain = get_chat_model(max_tokens=max_tokens, temperature=temperature) | StrOutputParser()
    return chain.invoke(prompt).strip()


class LlmFacade:
    """Compatibility facade for callers that just want text in / text out."""

    def generate(self, prompt: str, max_tokens: int = 400, temperature: float = 0.3) -> str:
        return generate_text(prompt, max_tokens=max_tokens, temperature=temperature)

    def generate_stream(self, prompt: str, max_tokens: int = 400, temperature: float = 0.3):
        yield from stream_text(prompt, max_tokens=max_tokens, temperature=temperature)


_facade = LlmFacade()


def get_llm_client() -> LlmFacade:
    return _facade
