# backend/agents/llm_client.py

import json
import logging
import os
import requests
from abc import ABC, abstractmethod
from dotenv import load_dotenv

env_path = os.path.join(os.path.dirname(__file__), "../.env")
load_dotenv(dotenv_path=env_path)

logger = logging.getLogger(__name__)

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


class LLMClient(ABC):
    """Interface for the LLM client."""

    @abstractmethod
    def generate(
        self,
        prompt: str,
        max_tokens: int = 400,
        temperature: float = 0.3
    ) -> str:
        ...

    @abstractmethod
    def generate_stream(
        self,
        prompt: str,
        max_tokens: int = 400,
        temperature: float = 0.3
    ):
        """Yields response text incrementally, as the model produces it."""
        ...


class APILlmClient(LLMClient):
    """
    Calls an OpenAI-compatible chat completions API.
    Works with Groq, OpenAI, Azure OpenAI, Gemini's compatibility layer and
    other providers.
    """

    def __init__(
        self,
        base_url: str = None,
        api_key: str = None,
        model_name: str = None,
        label: str = None,
    ):
        self.base_url = base_url or os.getenv("API_LLM_BASE_URL")
        self.api_key = api_key or os.getenv("API_LLM_KEY")
        self.model_name = model_name or os.getenv("API_LLM_MODEL_NAME")
        self.label = label or self.model_name

        if not self.base_url:
            raise ValueError("API_LLM_BASE_URL must be set")

        if not self.api_key:
            raise ValueError("API_LLM_KEY must be set")

        if not self.model_name:
            raise ValueError("API_LLM_MODEL_NAME must be set")

    def _payload(self, prompt: str, max_tokens: int, temperature: float, stream: bool = False) -> dict:
        return {
            "model": self.model_name,
            "messages": [
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
            **({"stream": True} if stream else {}),
        }

    def generate(
        self,
        prompt: str,
        max_tokens: int = 400,
        temperature: float = 0.3
    ) -> str:

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        response = requests.post(
            f"{self.base_url.rstrip('/')}/chat/completions",
            json=self._payload(prompt, max_tokens, temperature),
            headers=headers,
            # short connect timeout so a dead provider falls through to the
            # next one quickly; long read timeout for slow generations
            timeout=(10, 60)
        )

        response.raise_for_status()

        result = response.json()

        return result["choices"][0]["message"]["content"].strip()

    def generate_stream(
        self,
        prompt: str,
        max_tokens: int = 400,
        temperature: float = 0.3
    ):
        """
        Yields text deltas from a Server-Sent-Events response.

        Only the delta content is surfaced; role-only deltas, keep-alives and
        the terminal [DONE] marker are skipped. A non-200 reply is turned into
        an exception carrying the provider's message, so the caller can show
        something better than a truncated answer.
        """
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }

        with requests.post(
            f"{self.base_url.rstrip('/')}/chat/completions",
            json=self._payload(prompt, max_tokens, temperature, stream=True),
            headers=headers,
            timeout=(10, 60),
            stream=True,
        ) as response:

            if response.status_code != 200:
                raise RuntimeError(
                    f"LLM provider returned HTTP {response.status_code}: "
                    f"{response.text[:300].strip()}"
                )

            for raw_line in response.iter_lines(decode_unicode=True):
                if not raw_line or not raw_line.startswith("data:"):
                    continue

                data = raw_line[len("data:"):].strip()
                if data == "[DONE]":
                    break

                try:
                    parsed = json.loads(data)
                except ValueError:
                    continue

                choices = parsed.get("choices") or []
                if not choices:
                    continue

                delta = choices[0].get("delta") or {}
                piece = delta.get("content")
                if piece:
                    yield piece


class GeminiClient(APILlmClient):
    """Gemini through Google's OpenAI-compatible endpoint."""

    def __init__(self):
        model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        super().__init__(
            base_url=os.getenv("GEMINI_BASE_URL", GEMINI_BASE_URL),
            api_key=os.getenv("GEMINI_API_KEY"),
            model_name=model,
            label=f"gemini:{model}",
        )


# Which provider actually produced the last answer, for /health/deps.
_active_provider = None


def active_llm_provider() -> str | None:
    return _active_provider


class FallbackLlmClient(LLMClient):
    """
    Tries each configured provider in order and only raises once all of them
    have failed, so an outage quietly continues on the next provider.

    Streaming cannot always recover: once text has reached the client a
    provider switch would splice two different answers together, so a failure
    after the first token is raised instead.
    """

    def __init__(self, providers):
        self.providers = providers

    def generate(self, prompt: str, max_tokens: int = 400, temperature: float = 0.3) -> str:
        global _active_provider

        failures = []
        for client in self.providers:
            try:
                answer = client.generate(prompt, max_tokens, temperature)
                if answer and answer.strip():
                    _active_provider = client.label
                    return answer
                failures.append(f"{client.label}: empty response")
            except Exception as exc:
                logger.warning("LLM provider %s failed: %s", client.label, exc)
                failures.append(f"{client.label}: {type(exc).__name__}: {exc}")

        raise RuntimeError("All LLM providers failed -> " + " | ".join(failures))

    def generate_stream(self, prompt: str, max_tokens: int = 400, temperature: float = 0.3):
        global _active_provider

        failures = []
        for client in self.providers:
            emitted = False
            try:
                for piece in client.generate_stream(prompt, max_tokens, temperature):
                    emitted = True
                    _active_provider = client.label
                    yield piece
                if emitted:
                    return
                failures.append(f"{client.label}: empty stream")
            except Exception as exc:
                logger.warning("LLM stream %s failed: %s", client.label, exc)
                if emitted:
                    # Part of an answer is already on screen; switching
                    # providers now would produce two answers stitched together.
                    raise RuntimeError(
                        f"{client.label} failed mid-stream after partial output: "
                        f"{type(exc).__name__}: {exc}"
                    ) from exc
                failures.append(f"{client.label}: {type(exc).__name__}: {exc}")

        raise RuntimeError("All LLM providers failed -> " + " | ".join(failures))


# Cached client instance
_client_instance = None


def _build_providers() -> list:
    # Gemini is the default provider; the OpenAI-compatible endpoint (Groq)
    # is the fallback. If GEMINI_API_KEY is unset, Groq simply becomes the
    # only provider, so nothing breaks on a deployment without Gemini.
    providers = []

    if os.getenv("GEMINI_API_KEY"):
        try:
            providers.append(GeminiClient())
        except ValueError as exc:
            logger.info("Gemini provider not configured: %s", exc)

    try:
        providers.append(APILlmClient())
    except ValueError as exc:
        logger.info("Fallback LLM not configured: %s", exc)

    return providers


def get_llm_client() -> LLMClient:
    global _client_instance

    if _client_instance is None:
        providers = _build_providers()
        if not providers:
            raise ValueError(
                "No LLM provider configured. Set GEMINI_API_KEY, or "
                "API_LLM_BASE_URL / API_LLM_KEY / API_LLM_MODEL_NAME."
            )
        _client_instance = FallbackLlmClient(providers)

    return _client_instance


def configured_providers() -> list:
    """Provider labels in priority order, without a network call."""
    labels = []
    if os.getenv("GEMINI_API_KEY"):
        labels.append(f"gemini:{os.getenv('GEMINI_MODEL', 'gemini-2.5-flash')}")
    if os.getenv("API_LLM_BASE_URL") and os.getenv("API_LLM_KEY"):
        labels.append(f"fallback:{os.getenv('API_LLM_MODEL_NAME')}")
    return labels
