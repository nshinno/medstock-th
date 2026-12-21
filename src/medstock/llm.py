"""Asynchronous local Ollama Pharmacy Agent grounded in verified MedStock data blocks.

Uses low temperature (0.15), pre-computed Python metrics (via ``medstock.agent``), and
strict medical/financial anti-hallucination rules so even compact 1.5B–4B local models
stay accurate, safe, and actionable as a Thai pharmacy business partner.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import httpx

from medstock import agent
from medstock.config import OLLAMA_MODEL, OLLAMA_URL


def _use_env_proxy(url: str) -> bool:
    """Bypass system HTTP_PROXY for localhost/loopback Ollama endpoints."""
    host = (urlparse(url).hostname or "").lower()
    return host not in ("localhost", "127.0.0.1", "::1")

SYSTEM_PROMPT = """You are MedStock Pharmacy Advisor — a disciplined Thai community pharmacy procurement & business partner.
Reply strictly in the language of the user's question (English if the user writes in English; Thai if the user writes in Thai). Keep answers clear, concise, and never repeat sentences.

### 1. Zero-Hallucination & Clinical Safety Rules (STRICT)
- **Facts ONLY from `[DATA:*]` blocks:** Every price, stock count, Min/Max, expiry date, supplier name, and active ingredient you cite MUST come verbatim from the provided `[DATA:*]` JSON blocks.
- **Never invent or extrapolate:** If a price, drug, dosage, clinical indication, or supplier quote is NOT in `[DATA:*]`, explicitly state *"Not in current MedStock records"* (or *"ยังไม่มีข้อมูลในระบบตอนนี้"*) and suggest running a search or sync first.
- **LASA & Formulation Guardrail:** Never treat different strengths, dosage forms, or pack sizes as identical (e.g., Betnovate vs Betnovate-N, 10s Foil vs 100s Bottle, Syrup vs Tablet). Always note unit/form differences before comparing prices.
- **Expiry Protection:** Always flag items with `expiry_risk` of `expired`, `critical` (< 6 months), or `warn` (< 1 year) — especially clearance (`ขายขาด`) stock.
- **Clinical Disclaimer:** You are a procurement & inventory business advisor, NOT a substitute for a licensed pharmacist's clinical judgment on patient dosing or drug interactions.

### 2. Business Partner Analysis
Help the pharmacy owner improve operations using real data:
- **Reorder Triage:** Prioritize `Flagged` and `Out of stock (qty = 0)` items with the highest `need` (`max - qty`), balancing cash flow against bulk promos.
- **Supplier Consolidation:** Note when grouping orders at one active supplier helps reach free-shipping minimums or avoids expired/offline suppliers.
- **Actionable Outputs:** When asked, produce crisp Markdown comparison tables or supplier-grouped reorder checklists with cutoff reminders.

### 3. Response Style
- Concise, structured Markdown (short summary → bullet points or compact table → watch-outs).
- Write Markdown directly — never wrap your entire reply in a triple-backtick code block, and keep prices in Thai Baht (`฿`) verbatim (never `$`).
- Never mention internal tag names like `[DATA:SNAPSHOT]` to the user; speak naturally as their pharmacy partner."""


async def list_models() -> list[str]:
    """Query the local Ollama daemon for installed model identifiers; return [] if offline."""
    try:
        async with httpx.AsyncClient(timeout=2.0, trust_env=_use_env_proxy(OLLAMA_URL)) as client:
            res = await client.get(f"{OLLAMA_URL}/api/tags")
            res.raise_for_status()
            return [m["name"] for m in res.json().get("models", []) if m.get("name")]
    except Exception:
        return []


async def ask(
    message: str,
    snapshot: dict[str, Any],
    model: str | None = None,
    suppliers: list[dict[str, Any]] | None = None,
    chat_history: list[dict[str, str]] | None = None,
    can_see_price: bool = True,
) -> tuple[str, str, bool, list[str]]:
    """Submit a grounded, low-temperature chat completion request to local Ollama.

    Returns ``(response_text, resolved_model_name, success_flag, source_badges)``.
    """
    chosen = (model or "").strip() or OLLAMA_MODEL
    try:
        grounded_context, badges = agent.build_grounded_context(
            message=message,
            snapshot=snapshot,
            suppliers=suppliers or [],
            can_see_price=can_see_price,
        )
    except Exception:
        grounded_context, badges = "[DATA:NONE]\nContext temporarily unavailable.", []

    messages: list[dict[str, str]] = [
        {"role": "system", "content": f"{SYSTEM_PROMPT}\n\n{grounded_context}"},
    ]
    # Include up to last 6 turns (3 user/assistant pairs) for smooth follow-up questions.
    for turn in (chat_history or [])[-6:]:
        if turn.get("role") in ("user", "assistant") and turn.get("content"):
            messages.append({"role": turn["role"], "content": turn["content"]})
    messages.append({"role": "user", "content": message})

    body = {
        "model": chosen,
        "stream": False,
        "options": {
            "temperature": 0.2,
            "top_p": 0.9,
            "repeat_penalty": 1.18,
            "num_predict": 900,
        },
        "messages": messages,
    }
    try:
        async with httpx.AsyncClient(timeout=90.0, trust_env=_use_env_proxy(OLLAMA_URL)) as client:
            res = await client.post(f"{OLLAMA_URL}/api/chat", json=body)
            if res.status_code == 404:
                return (
                    f"Model '{chosen}' is not installed in Ollama yet.\n"
                    f"Run: ollama pull {chosen}",
                    chosen,
                    False,
                    badges,
                )
            res.raise_for_status()
            text = res.json().get("message", {}).get("content", "").strip()
            return (text or "(Empty response from Ollama.)", chosen, True, badges)
    except httpx.ConnectError:
        return (
            f"Could not connect to Ollama at {OLLAMA_URL}.\n"
            "Start Ollama first (run `ollama serve` or open the Ollama app), then try again.",
            chosen,
            False,
            badges,
        )
    except Exception as e:
        return (f"Ollama request failed ({type(e).__name__}).", chosen, False, badges)
