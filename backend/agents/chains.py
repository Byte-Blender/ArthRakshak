# backend/agents/chains.py
"""
LCEL chains: prompt template -> chat model (with Gemini-first fallback) ->
string parser. Agents call these instead of assembling prompts and calling an
LLM client by hand.
"""

from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import Runnable

from agents.guardrails import guardrail_runnable
from agents.llm_client import get_chat_model
from agents.prompts import audit_prompt, fintwin_prompt, guide_prompt


def guide_answer_chain(max_tokens: int = 800, temperature: float = 0.3) -> Runnable:
    """Guide's full answer chain, guardrail included."""
    return (
        guide_prompt
        | get_chat_model(max_tokens=max_tokens, temperature=temperature)
        | StrOutputParser()
        | guardrail_runnable
    )


def audit_summary_chain(max_tokens: int = 180, temperature: float = 0.4) -> Runnable:
    """Audit's two-sentence verdict from deterministic numbers."""
    return (
        audit_prompt
        | get_chat_model(max_tokens=max_tokens, temperature=temperature)
        | StrOutputParser()
    )


def fintwin_reply_chain(max_tokens: int = 350, temperature: float = 0.4) -> Runnable:
    """FinTwin's conversational wrapper around deterministic plan facts."""
    return (
        fintwin_prompt
        | get_chat_model(max_tokens=max_tokens, temperature=temperature)
        | StrOutputParser()
    )
