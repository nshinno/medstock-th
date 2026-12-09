"""Asynchronous client for local Ollama inference, grounded in live supplier snapshots."""
import json

import httpx

from medstock.config import OLLAMA_MODEL, OLLAMA_URL

# System prompt enforcing strict factual grounding against the active comparison snapshot.
SYSTEM_PROMPT = (
    "You are a concise, practical assistant for a Thai pharmacy owner using MedStock. "
    "Answer in the same language the user writes in (Thai or English). "
    "Base stock, price, promo, and delivery comparisons strictly on the provided live supplier snapshot. "
    "Never invent prices or availability. If no snapshot is loaded, still help with general pharmacy business "
    "questions and remind them they can run a search in the Search & Compare tab for live quotes."
)


def _format_snapshot(snapshot: dict) -> str:
    """Serialize the active search snapshot into a compact JSON context block."""
    if not snapshot.get("query"):
        return "Live supplier snapshot: none yet."
    payload = {
        "query": snapshot["query"],
        "timestamp": snapshot["timestamp"],
        "rows": snapshot["rows"],
        "warnings": snapshot["warnings"],
    }
    return "Live supplier snapshot (JSON):\n" + json.dumps(payload, ensure_ascii=False, indent=2)


async def list_models() -> list[str]:
    """Query the local Ollama daemon for installed model identifiers; return [] if offline."""
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            res = await client.get(f"{OLLAMA_URL}/api/tags")
            res.raise_for_status()
            return [m["name"] for m in res.json().get("models", []) if m.get("name")]
    except Exception:
        return []


async def ask(message: str, snapshot: dict, model: str | None = None) -> tuple[str, str, bool]:
    """Submit a grounded chat completion request to Ollama.

    Returns a tuple of (response_text, resolved_model_name, success_flag).
    """
    chosen = (model or "").strip() or OLLAMA_MODEL
    body = {
        "model": chosen,
        "stream": False,
        "messages": [
            {"role": "system", "content": f"{SYSTEM_PROMPT}\n\n{_format_snapshot(snapshot)}"},
            {"role": "user", "content": message},
        ],
    }
    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            res = await client.post(f"{OLLAMA_URL}/api/chat", json=body)
            if res.status_code == 404:
                return (
                    f"Model '{chosen}' is not installed in Ollama yet.\n"
                    f"Run: ollama pull {chosen}",
                    chosen,
                    False,
                )
            res.raise_for_status()
            text = res.json().get("message", {}).get("content", "").strip()
            return (text or "(Empty response from Ollama.)", chosen, True)
    except httpx.ConnectError:
        return (
            f"Could not connect to Ollama at {OLLAMA_URL}.\n"
            "Start Ollama first (run `ollama serve` or open the Ollama app), then try again.",
            chosen,
            False,
        )
    except Exception as e:
        return (f"Ollama request failed ({type(e).__name__}).", chosen, False)
