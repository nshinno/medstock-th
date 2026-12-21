"""Read-only search adapter for Forte 2022 Korat."""
import json
import re
from urllib.parse import quote_plus, urljoin

from playwright.async_api import Page

from medstock.suppliers._base import (
    PLACEHOLDER_IMG_RE,
    _clean_item_text,
    _pick_href_candidate,
    extract_card_image,
    extract_card_url,
)

START_URL = "https://www.forte2022korat.com/product"
SEARCH_URL = "https://www.forte2022korat.com/product?search={query}"
CARD_SELECTOR = "a[href*='/product/']"


def _format_api_expiry(raw_exp: str) -> str:
    """Convert Forte API ISO timestamp ('2029-09-04 00:00:00') to '04/09/2029'."""
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(raw_exp or "").strip())
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else ""


def _format_api_product(prod: dict, base_url: str, dom_href_map: dict[str, str] | None = None) -> str:
    """Format one product object from Forte's read-only list API including multi-unit price tiers."""
    name = str(prod.get("name") or "").strip()
    if not name:
        return ""
    lines = [name]
    code = str(prod.get("code") or "").strip()
    if code:
        lines.append(f"รหัสสินค้า {code}")
    generic = str(prod.get("genericName") or "").strip()
    if generic:
        lines.append(f"ชื่อตัวยา: {generic}")
    category = str(prod.get("category") or "").strip()
    if category:
        lines.append(category)
    exp = _format_api_expiry(prod.get("expDate") or "")
    if exp:
        lines.append(f"หมดอายุ {exp}")

    stock_val = prod.get("stock")
    if isinstance(stock_val, (int, float)) and stock_val <= 0:
        lines.append("สินค้าหมด")

    # Build primary price line + structured multi-unit / volume pricing tiers.
    raw_prices = prod.get("prices") if isinstance(prod.get("prices"), list) else []
    tier_parts: list[str] = []
    primary_price_line = ""
    for p in raw_prices:
        if not isinstance(p, dict):
            continue
        p_val = p.get("price")
        unit = str(p.get("unit") or "").strip()
        if not isinstance(p_val, (int, float)) or p_val <= 0:
            continue
        vol = int(p.get("volume") or 1)
        start_qty = int(p.get("startQty") or p.get("minQty") or 1)
        if not primary_price_line:
            primary_price_line = f"฿{p_val:,.2f}" + (f" / {unit}" if unit else "")
        if unit:
            seg = f"฿{p_val:,.2f} / {unit}"
            if vol > 1:
                seg += f" (x{vol})"
            if start_qty > 1:
                seg += f" (>={start_qty})"
            tier_parts.append(seg)

    if not primary_price_line and isinstance(prod.get("price"), (int, float)) and prod["price"] > 0:
        primary_price_line = f"฿{prod['price']:,.2f}"
    if primary_price_line:
        lines.append(primary_price_line)
    if len(tier_parts) > 1:
        lines.append("ราคาต่อหน่วย: " + " | ".join(tier_parts))

    promos = prod.get("promotions") if isinstance(prod.get("promotions"), list) else []
    promo_texts = [
        str(pr.get("name") or pr.get("title") or pr.get("description") or "").strip()
        for pr in promos if isinstance(pr, dict)
    ]
    promo_texts = [t for t in promo_texts if t]
    if promo_texts:
        lines.append("โปรโมชั่น: " + "; ".join(promo_texts[:2]))

    img_raw = str(prod.get("image") or "").strip()
    if img_raw:
        img_url = urljoin(base_url, img_raw)
        if img_url.startswith(("http://", "https://")) and not PLACEHOLDER_IMG_RE.search(img_url):
            lines.append(f"IMG: {img_url}")

    # Prefer verified DOM product link when rendered; fall back to Forte search URL for this item.
    product_url = ""
    if dom_href_map:
        product_url = dom_href_map.get(name.lower(), "") or (dom_href_map.get(code.lower(), "") if code else "")
    if not product_url:
        product_url = SEARCH_URL.format(query=quote_plus(name))
    lines.append(f"URL: {product_url}")
    return "\n".join(lines)


async def search(page: Page, medicine_name: str) -> list[str]:
    """Query Forte 2022 Korat catalog, capturing multi-unit dynamic prices from its list API."""
    api_products: list[dict] = []

    async def _capture_api(resp) -> None:
        url = resp.url.lower()
        if "/product" not in url or resp.status != 200:
            return
        if "json" not in (resp.headers.get("content-type") or "").lower():
            return
        try:
            payload = json.loads(await resp.text())
        except Exception:
            return
        data = payload.get("data") if isinstance(payload, dict) else None
        rows = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else None)
        if isinstance(rows, list) and rows and isinstance(rows[0], dict) and "name" in rows[0]:
            # Prefer the largest product list response (catalog grid uses limit=50 vs quick-preview limit=5).
            if len(rows) >= len(api_products):
                api_products[:] = rows

    page.on("response", _capture_api)
    try:
        url = SEARCH_URL.format(query=quote_plus(medicine_name))
        await page.goto(url, wait_until="domcontentloaded")
        try:
            await page.locator(CARD_SELECTOR).first.wait_for(state="visible", timeout=8_000)
        except Exception:
            pass
        await page.wait_for_timeout(600)
    finally:
        page.remove_listener("response", _capture_api)

    if api_products:
        dom_href_map: dict[str, str] = {}
        try:
            raw_links = await page.eval_on_selector_all(
                CARD_SELECTOR,
                "els => els.slice(0, 60).map(a => ({ href: a.href || '', text: (a.innerText || '').trim() }))",
            )
            for item in raw_links or []:
                href = _pick_href_candidate(item.get("href", ""), page.url)
                if not href:
                    continue
                first_line = (item.get("text") or "").splitlines()[0].strip().lower() if item.get("text") else ""
                if first_line and first_line not in dom_href_map:
                    dom_href_map[first_line] = href
        except Exception:
            pass
        formatted = [
            card for card in (_format_api_product(prod, page.url, dom_href_map) for prod in api_products[:25]) if card
        ]
        if formatted:
            return formatted

    # Fallback: climb from each non-empty product link to its enclosing DOM card container.
    links = page.locator(CARD_SELECTOR)
    count = await links.count()
    items: list[str] = []
    seen: set[str] = set()
    for i in range(count):
        if len(items) >= 20:
            break
        link = links.nth(i)
        if not (await link.inner_text()).strip():
            continue
        card = link.locator("xpath=..")
        card_text = _clean_item_text(await card.inner_text())
        if card_text and card_text not in seen:
            seen.add(card_text)
            img_url = await extract_card_image(card, page.url) or await extract_card_image(
                card.locator("xpath=.."), page.url
            )
            if img_url:
                card_text = f"{card_text}\nIMG: {img_url}"
            href = _pick_href_candidate(await link.get_attribute("href") or "", page.url) or await extract_card_url(
                card, page.url
            )
            if href:
                card_text = f"{card_text}\nURL: {href}"
            items.append(card_text)
    return items
