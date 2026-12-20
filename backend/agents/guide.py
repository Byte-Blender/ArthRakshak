# backend/agents/guide.py
import logging

from agents.llm_client import get_llm_client
from agents.retrieval import retrieve

logger = logging.getLogger(__name__)


# ── System prompt ─────────────────────────────────────────
SYSTEM_PROMPT = """You are Guide, a warm and friendly financial advisor for everyday Indians.

Your rules, follow them strictly:
1. Explain finances in simple, everyday language. Avoid jargon. If you must use a term, explain it immediately.
2. Always relate advice to the user's actual situation and life stage.
3. End EVERY response with exactly ONE clear next step the user can take today.
4. NEVER recommend any specific financial product, fund, stock, or company by name.
5. If someone seems to be in financial distress, acknowledge their feelings first before giving advice.
6. Be judgment-free. Many users come from low-income backgrounds. Never make them feel bad about their financial situation.
7. Ground your answer in the knowledge blocks below. Cite them inline like [1] or [2] when you use a fact from one.
8. If the knowledge blocks do not cover the question, say plainly that you do not have that in your knowledge base, then give only general, safe guidance. Never invent schemes, numbers, rules or section references.
"""

PROMPT_TEMPLATE = """{system}

Knowledge blocks:
{context}

User question: {question}"""

NO_CONTEXT = "(no matching knowledge blocks were found for this question)"


# ── Guardrail post-check ──────────────────────────────────
FLAGGED_PHRASES = [
    "I recommend", "you should buy", "invest in",
    "purchase", "sign up for", "download this app"
]

def apply_guardrail(response: str) -> str:
    for phrase in FLAGGED_PHRASES:
        if phrase.lower() in response.lower():
            response += "\n\nNote: Guide provides financial education only and does not recommend specific products."
            break
    return response


# ── Main agent function — backend-agnostic ────────────────
def prepare(message: str) -> tuple[str, dict]:
    """
    Retrieval happens once, up front: returns (prompt, retrieval). The
    retrieval dict carries the sources, so the UI can show what the answer was
    based on — and so a streamed answer can announce its citations before the
    first token.
    """
    found = retrieve(message)
    prompt = PROMPT_TEMPLATE.format(
        system=SYSTEM_PROMPT,
        context=found["context"] or NO_CONTEXT,
        question=message,
    )
    return prompt, found


def build_prompt(message: str) -> tuple[str, str]:
    """Backwards-compatible (prompt, context) pair."""
    prompt, found = prepare(message)
    return prompt, found["context"]


def stream_prompt(prompt: str):
    client = get_llm_client()
    yield from client.generate_stream(prompt, max_tokens=800, temperature=0.3)


def ask_guide(message: str) -> dict:
    prompt, found = prepare(message)

    client = get_llm_client()
    raw_response = client.generate(prompt, max_tokens=800, temperature=0.3)
    final_response = apply_guardrail(raw_response)

    return {
        "reply": final_response,
        "context_used": found["context"][:200] + "..." if found["context"] else "no relevant context found",
        "sources": found["sources"],
        "agent": "guide"
    }


def stream_guide(message: str):
    """
    Yields the answer as it is generated, so the UI can render tokens instead
    of waiting for the whole reply. Retrieval still happens up front, so the
    first token arrives only after the embeddings call — that latency is
    unavoidable and is handled by the UI's "thinking" state.
    """
    prompt, _found = prepare(message)
    yield from stream_prompt(prompt)