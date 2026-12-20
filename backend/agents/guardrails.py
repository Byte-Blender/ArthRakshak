# backend/agents/guardrails.py
"""
Post-generation guardrail for Guide's answers, as a LangChain Runnable so it
can sit at the end of the LCEL chain.
"""

from langchain_core.runnables import RunnableLambda

FLAGGED_PHRASES = [
    "I recommend", "you should buy", "invest in",
    "purchase", "sign up for", "download this app",
]

DISCLAIMER = (
    "\n\nNote: Guide provides financial education only and does not "
    "recommend specific products."
)


def apply_guardrail(response: str) -> str:
    for phrase in FLAGGED_PHRASES:
        if phrase.lower() in response.lower():
            response += DISCLAIMER
            break
    return response


guardrail_runnable = RunnableLambda(apply_guardrail)
