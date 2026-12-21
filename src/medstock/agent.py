"""Deterministic, read-only grounding & fact-builder for the MedStock Pharmacy Agent.

Computes exact inventory counts, lowest in-stock prices, short-expiry flags, and official
THIS (TMT/TTMT) generic lookups in pure Python BEFORE invoking local Ollama — preventing
arithmetic and clinical hallucination on 1.5B–4B local models.
"""
from __future__ import annotations

import json
import re
from typing import Any

from medstock import catalog, db
from medstock.parsing import classify_expiry

# Keywords that trigger attaching specific live DB context blocks.
STOCK_INTENT_RE = re.compile(
    r"stock|reorder|low|out|flag|inventory|buy|order|business|improve|health|today|"
    r"สต็อก|คลัง|สั่งซื้อ|ใกล้หมด|หมด|ติดธง|วันนี้|ร้าน|วิเคราะห์|ปรับปรุง|ธุรกิจ",
    re.I,
)
TMT_INTENT_RE = re.compile(
    r"generic|ingredient|active|alternative|equivalent|tmt|herbal|what is|substitute|"
    r"ตัวยา|ชื่อสามัญ|ทดแทน|เทียบเท่า|สมุนไพร|คือยาอะไร|กลุ่มยา",
    re.I,
)


def _summarize_snapshot(snapshot: dict[str, Any], can_see_price: bool) -> tuple[dict[str, Any] | None, str | None]:
    """Build a compact, pre-calculated summary of the active comparison table."""
    if not snapshot.get("query"):
        return None, None

    rows = snapshot.get("rows") or []
    groups_summary = []
    short_expiry_alerts = []

    for g in snapshot.get("groups") or []:
        g_rows = g.get("rows") or []
        in_stock = [r for r in g_rows if r.get("stock") == "In stock"]
        priced = [r for r in in_stock if isinstance(r.get("price_num"), (int, float))]
        priced.sort(key=lambda r: r["price_num"])

        top_options = []
        for r in (priced[:6] if priced else g_rows[:6]):
            exp_state = classify_expiry(r.get("expiry_key", ""))
            if exp_state in ("expired", "critical", "warn"):
                short_expiry_alerts.append({
                    "medicine": g["medicine"],
                    "supplier": r.get("supplier"),
                    "product": r.get("raw_item"),
                    "expiry": r.get("expiry"),
                    "risk": exp_state,
                })
            entry = {
                "supplier": r.get("supplier"),
                "product": r.get("raw_item"),
                "stock": r.get("stock"),
                "unit": r.get("unit", "-"),
                "expiry": r.get("expiry", "-"),
                "expiry_risk": exp_state,
                "promo": r.get("promo", "-"),
                "match_type": r.get("match_type", "exact_match"),
            }
            if can_see_price:
                entry["price"] = r.get("price", "-")
                entry["price_num"] = r.get("price_num")
            top_options.append(entry)

        best_price = priced[0]["price"] if (can_see_price and priced) else None
        best_suppliers = (
            list(dict.fromkeys(r["supplier"] for r in priced if r["price_num"] == priced[0]["price_num"] and r.get("supplier")))
            if (can_see_price and priced)
            else []
        )
        groups_summary.append({
            "medicine": g["medicine"],
            "total_listings": len(g_rows),
            "in_stock_count": len(in_stock),
            "lowest_in_stock_price": best_price,
            "lowest_in_stock_suppliers": best_suppliers,
            "lowest_in_stock_supplier": " · ".join(best_suppliers) if best_suppliers else None,
            "top_options": top_options,
        })

    summary = {
        "query": snapshot.get("query"),
        "timestamp": snapshot.get("timestamp"),
        "total_rows": len(rows),
        "warnings": snapshot.get("warnings") or [],
        "short_expiry_alerts": short_expiry_alerts[:10],
        "medicines": groups_summary,
    }
    badge = f"Table: {len(rows)} rows"
    return summary, badge


def _summarize_pharmacy_stock(can_see_price: bool) -> tuple[dict[str, Any] | None, str | None]:
    """Read live Supabase pharmacy_stock and compute exact Out / Low / Flagged metrics."""
    items: list[dict[str, Any]] = []
    if db.is_configured():
        try:
            items = db.list_stock()
        except Exception:
            items = []
    if not items:
        items = catalog.load_stock_records()
    if not items:
        return None, None

    out_items, low_items, flagged_items = [], [], []
    for r in items:
        qty = int(r.get("qty", 0) or 0)
        s_min = int(r.get("stock_min", 0) or 0)
        s_max = int(r.get("stock_max", 0) or 0)
        need = max(0, s_max - qty) if s_max > 0 else 0
        rec = {
            "sku": r.get("sku", ""),
            "name": r.get("name", ""),
            "qty": qty,
            "unit": r.get("unit", "-"),
            "min": s_min,
            "max": s_max,
            "need": need,
        }
        if r.get("flagged"):
            flagged_items.append(rec)
        if qty <= 0:
            out_items.append(rec)
        elif s_min > 0 and qty <= s_min:
            low_items.append(rec)

    out_items.sort(key=lambda x: x["need"], reverse=True)
    low_items.sort(key=lambda x: x["need"], reverse=True)

    # Cross-check cached Supabase prices for top 5 urgent reorders (Owner only).
    urgent_quotes: dict[str, list[dict[str, Any]]] = {}
    if can_see_price and db.is_configured():
        for rec in (flagged_items + out_items)[:5]:
            try:
                c_rows, _, _ = db.search_cached(rec["name"], extended_search=False)
                in_stock = [x for x in c_rows if x.get("stock") == "In stock" and x.get("price_num") is not None]
                in_stock.sort(key=lambda x: x["price_num"])
                if in_stock:
                    urgent_quotes[rec["name"]] = [
                        {"supplier": x["supplier"], "price": x["price"], "unit": x["unit"], "expiry": x["expiry"]}
                        for x in in_stock[:3]
                    ]
            except Exception:
                pass

    summary = {
        "total_skus": len(items),
        "out_of_stock_count": len(out_items),
        "low_stock_count": len(low_items),
        "flagged_count": len(flagged_items),
        "top_flagged": flagged_items[:10],
        "top_out_of_stock": out_items[:10],
        "top_low_stock": low_items[:8],
    }
    if urgent_quotes:
        summary["cached_supplier_quotes_for_urgent"] = urgent_quotes

    badge = f"Stock: {len(out_items)} out · {len(low_items)} low"
    return summary, badge


def _lookup_tmt_mentions(message: str, snapshot: dict[str, Any]) -> tuple[list[dict[str, str]], str | None]:
    """Resolve official THIS (TMT/TTMT) generic ingredients for drugs mentioned in message/snapshot."""
    candidates: list[str] = []
    if snapshot.get("query"):
        candidates.extend(p.strip() for p in str(snapshot["query"]).split(",") if p.strip())
    # Extract capitalized or >=4-char English/Thai tokens from user message.
    for tok in re.findall(r"[A-Za-z][A-Za-z0-9\-]{3,}|[\u0e00-\u0e7f]{4,}", message):
        if tok.lower() not in {"what", "which", "should", "order", "today", "price", "stock", "compare", "check", "draft", "line", "from", "with", "about", "best", "cheap"}:
            candidates.append(tok)

    seen_names: set[str] = set()
    matches: list[dict[str, str]] = []
    for term in candidates[:6]:
        for hit in catalog.suggest_rich(term, limit=2):
            if hit["source"] in ("tmt", "vtm", "herbal") and hit["name"].lower() not in seen_names:
                seen_names.add(hit["name"].lower())
                matches.append({
                    "name": hit["name"],
                    "active_ingredient_and_mfr": hit["subtitle"],
                    "source": hit["source"].upper(),
                })
                if len(matches) >= 6:
                    break
        if len(matches) >= 6:
            break

    badge = f"THIS TMT: {len(matches)} ref" if matches else None
    return matches, badge


def build_grounded_context(
    message: str,
    snapshot: dict[str, Any],
    suppliers: list[dict[str, Any]],
    can_see_price: bool = True,
) -> tuple[str, list[str]]:
    """Assemble deterministic, verified JSON fact blocks + transparent source badges."""
    blocks: list[str] = []
    badges: list[str] = []

    # 1. Active comparison table (always included when present)
    snap_data, snap_badge = _summarize_snapshot(snapshot, can_see_price=can_see_price)
    if snap_data:
        blocks.append("[DATA:ACTIVE_COMPARISON_TABLE]\n" + json.dumps(snap_data, ensure_ascii=False))
        if snap_badge:
            badges.append(snap_badge)

    # 2. Pharmacy stock health (included on stock/reorder/business questions OR when no search table is open)
    if STOCK_INTENT_RE.search(message) or not snap_data:
        stock_data, stock_badge = _summarize_pharmacy_stock(can_see_price=can_see_price)
        if stock_data:
            blocks.append("[DATA:PHARMACY_STOCK]\n" + json.dumps(stock_data, ensure_ascii=False))
            if stock_badge:
                badges.append(stock_badge)

    # 3. Official THIS (TMT/TTMT) terminology lookup (on generic/drug questions or active table)
    if TMT_INTENT_RE.search(message) or snap_data:
        try:
            tmt_data, tmt_badge = _lookup_tmt_mentions(message, snapshot)
        except Exception:
            tmt_data, tmt_badge = [], None
        if tmt_data:
            blocks.append("[DATA:OFFICIAL_THIS_TMT]\n" + json.dumps(tmt_data, ensure_ascii=False))
            if tmt_badge:
                badges.append(tmt_badge)

    # 4. Supplier connection health & delivery timetable
    if suppliers:
        sup_summary = [
            {
                "supplier": s["name"],
                "status": s["state"],
                "order_before": s.get("order_before", ""),
                "arrived": s.get("arrived", ""),
                "today_cutoff": s.get("cutoff_label", ""),
            }
            for s in suppliers
        ]
        blocks.append("[DATA:SUPPLIER_STATUS]\n" + json.dumps(sup_summary, ensure_ascii=False))

    if not can_see_price:
        blocks.append("[ROLE_POLICY]\nCurrent user role is STAFF. Wholesale prices are restricted and intentionally omitted. Never guess prices.")
        badges.append("Role: Staff (prices hidden)")

    context_text = "\n\n".join(blocks) if blocks else "[DATA:NONE]\nNo search table or stock data loaded yet."
    return context_text, badges
