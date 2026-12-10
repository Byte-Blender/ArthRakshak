# backend/agents/llm_client.py

import json
import os
import requests
from abc import ABC, abstractmethod
from dotenv import load_dotenv

env_path = os.path.join(os.path.dirname(__file__), "../.env")
load_dotenv(dotenv_path=env_path)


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
    Works with Groq, OpenAI, Azure OpenAI, and other compatible providers.
    """

    def __init__(
        self,
        base_url: str = None,
        api_key: str = None,
        model_name: str = None
    ):
        self.base_url = base_url or os.getenv("API_LLM_BASE_URL")
        self.api_key = api_key or os.getenv("API_LLM_KEY")
        self.model_name = model_name or os.getenv("API_LLM_MODEL_NAME")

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
            f"{self.base_url}/chat/completions",
            json=self._payload(prompt, max_tokens, temperature),
            headers=headers,
            timeout=60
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
            f"{self.base_url}/chat/completions",
            json=self._payload(prompt, max_tokens, temperature, stream=True),
            headers=headers,
            timeout=60,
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


# Cached API client instance
_client_instance = None


def get_llm_client() -> LLMClient:
    global _client_instance

    if _client_instance is None:
        _client_instance = APILlmClient()

    return _client_instance