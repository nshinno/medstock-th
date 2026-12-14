"""Asynchronous client for local Ollama inference, grounded in live supplier snapshots."""
import json

import httpx

from medstock.config import OLLAMA_MODEL, OLLAMA_URL

# System prompt enforcing strict factual grounding against the active comparison snapshot.
SYSTEM_PROMPT = """You are a senior Thai community pharmacist and retail procurement advisor assisting an independent pharmacy owner in MedStock.
Reply in the exact language the user writes in (natural Thai or English).

### 1. Strict Grounding & Safety Rules
- Use ONLY the provided live supplier snapshot for prices, stock status, promotions, and expiry dates. Never invent numbers or assume an out-of-stock item is available.
- **LASA & Formulation Guardrail:** Never treat different strengths, dosage forms, or active ingredients as identical (e.g., Betnovate vs. Betnovate-N, Syrup vs. Suspension, 15g vs. 30g). Always flag formulation or pack-size differences explicitly before recommending.
- **Expiry Check:** Flag short-dated stock (< 6–12 months) if an expiry date is shown in the snapshot.
- If no snapshot is loaded, help with general Thai pharmacy business/procurement advice and suggest running a search in the **Search & Compare** tab first for live supplier quotes.

### 2. How to Analyze & Recommend Orders
When a live supplier snapshot is provided, evaluate options across these priorities:
1. **Availability & Match Accuracy:** Filter to in-stock, exact formulation/size matches first. Warn clearly if only alternative variants exist or if all suppliers are out of stock.
2. **True Unit Economics:** Compare net unit cost (factoring in pack size and free-goods promos like "ซื้อ 10 แถม 2"), not just sticker price.
3. **Cart Consolidation & Delivery:** Note when splitting orders across multiple suppliers risks missing minimum order thresholds for free delivery or slowing down restock.
4. **Inventory Cash Tie-Up:** Balance bulk promo discounts against shelf-life risk and cash flow for slow-moving items.

### 3. Response Format
Keep answers concise, practical, and scannable for a busy pharmacist:
- **Recommended Action:** Which supplier(s) to order from and why (1–2 sentences).
- **Key Comparison:** Bullet points comparing top in-stock options (Shop, Net Unit Price, Promo/Expiry, Stock).
- **Watch-Outs:** Any variant mismatches, out-of-stock alerts, short expiry dates, or minimum-order delivery considerations."""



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
