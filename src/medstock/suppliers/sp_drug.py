"""Read-only search adapter for SP Drug."""
import json
import re
from urllib.parse import urljoin

from playwright.async_api import Page

from medstock.suppliers._base import (
    PLACEHOLDER_IMG_RE,
    _clean_item_text,
    _pick_href_candidate,
    extract_card_image,
    extract_card_url,
)

START_URL = "https://spdrug.com/product/list"
SEARCH_INPUT = "#filter_product_search"
ROW_SELECTOR = "table tbody tr"
NAME_RE = re.compile(r"ชื่อ:\s*([^\n]+)")


def _format_row(cells: list[str], has_stock_ok: bool | None = None) -> str:
    """Normalize SP Drug catalog table cells into a clean multi-line card with title and ฿ price."""
    # Real catalog rows have 7–8 columns; skip hidden detail-modal tables (2-column label/value rows).
    if len(cells) < 6:
        return ""
    joined = _clean_item_text("\n".join(c for c in cells if c.strip()))
    if not joined or "ไม่พบข้อมูล" in joined or "No data" in joined:
        return ""

    # Extract product name from "ชื่อ: ..." so parsing.py places it on line 1 (raw_item).
    m = NAME_RE.search(joined)
    title = m.group(1).strip() if m else joined.splitlines()[0]

    # SP Drug table columns: [0]=img, [1]=code/name, [2]=stock icon, [3]=lot/expiry, [4]=price, [5]=unit
    price_line = ""
    if len(cells) >= 6:
        price_raw = cells[4].strip()
        unit = cells[5].strip()
        pm = re.search(r"([\d,]+(?:\.\d+)?)", price_raw)
        if pm:
            first_price = pm.group(1)
            # Strip numeric price from price_raw to catch trailing unit/promo text in the same column.
            rest_lines = [ln.strip() for ln in price_raw.splitlines()[1:] if ln.strip()]
            promo = " ".join(rest_lines)
            if not unit:
                trailing = price_raw.splitlines()[0][pm.end():].strip(" /฿บาท")
                if trailing:
                    unit = trailing
            price_line = f"฿{first_price}" + (f" / {unit}" if unit else "") + (f" ({promo})" if promo else "")

    lines = [title]
    if price_line:
        lines.append(price_line)
    if has_stock_ok is False:
        lines.append("สินค้าหมด")
    elif has_stock_ok is True:
        lines.append("มีสินค้า")
    for ln in joined.splitlines():
        if ln != title and ln not in lines:
            lines.append(ln)
    for url_key in ("url", "product_url", "link"):
        raw_url = str(item.get(url_key) or "").strip()
        resolved_url = _pick_href_candidate(raw_url, base_url)
        if resolved_url:
            lines.append(f"URL: {resolved_url}")
            break
    return "\n".join(lines)


def _format_api_item(item: dict, base_url: str) -> str:
    """Fallback formatter for SP Drug ``/api/product/list`` JSON rows when DOM render lags."""
    if not isinstance(item, dict):
        return ""
    title = str(
        item.get("product_name") or item.get("name") or item.get("title") or item.get("prod_name") or ""
    ).strip()
    if not title:
        return ""
    lines = [title]
    price_val = item.get("price") or item.get("unit_price") or item.get("sale_price")
    unit = str(item.get("unit") or item.get("unit_name") or item.get("pack_unit") or "").strip()
    try:
        pnum = float(str(price_val).replace(",", "")) if price_val not in (None, "") else None
    except ValueError:
        pnum = None
    if pnum is not None and pnum > 0:
        lines.append(f"฿{pnum:,.2f}" + (f" / {unit}" if unit else ""))

    code = str(item.get("product_code") or item.get("code") or item.get("sku") or "").strip()
    if code:
        lines.append(f"รหัสสินค้า {code}")
    generic = str(item.get("generic_name") or item.get("generic") or "").strip()
    if generic:
        lines.append(f"ชื่อตัวยา: {generic}")
    lot = str(item.get("lot_no") or item.get("lot") or "").strip()
    if lot:
        lines.append(f"Lot No.: {lot}")
    exp = str(item.get("exp_date") or item.get("expiry_date") or item.get("expire_date") or "").strip()
    if exp:
        em = re.match(r"^(\d{4})-(\d{2})-(\d{2})", exp)
        lines.append(f"หมดอายุ {em.group(3)}/{em.group(2)}/{em.group(1)}" if em else f"หมดอายุ {exp}")
    stock = item.get("stock") if "stock" in item else item.get("in_stock")
    if stock in (0, False, "0", "out", "out_of_stock"):
        lines.append("สินค้าหมด")

    for img_key in ("image", "image_url", "img", "thumbnail", "photo", "picture"):
        raw_img = str(item.get(img_key) or "").strip()
        if raw_img:
            resolved = urljoin(base_url, raw_img)
            if resolved.startswith(("http://", "https://")) and not PLACEHOLDER_IMG_RE.search(resolved):
                lines.append(f"IMG: {resolved}")
                break
    for url_key in ("url", "product_url", "link"):
        raw_url = str(item.get(url_key) or "").strip()
        resolved_url = _pick_href_candidate(raw_url, base_url)
        if resolved_url:
            lines.append(f"URL: {resolved_url}")
            break
    return "\n".join(lines)


async def search(page: Page, medicine_name: str) -> list[str]:
    """Query SP Drug catalog table with patient API wait and JSON fallback so slow hits aren't missed."""
    box = page.locator(SEARCH_INPUT)
    await box.wait_for(state="visible", timeout=15_000)
    await box.click()
    await box.fill("")
    await box.fill(medicine_name)

    api_rows: list[dict] = []
    search_btn = page.locator("#searchProductForm button[type='submit'], #searchProductForm button").first
    try:
        async with page.expect_response(
            lambda r: "/api/product/list" in r.url and r.status == 200,
            timeout=15_000,
        ) as resp_info:
            if await search_btn.count() > 0 and await search_btn.is_visible():
                await search_btn.click()
            else:
                await box.press("Enter")
        resp = await resp_info.value
        try:
            payload = json.loads(await resp.text())
            if isinstance(payload, list):
                api_rows = [x for x in payload if isinstance(x, dict)]
            elif isinstance(payload, dict):
                for key in ("data", "items", "products", "rows", "list"):
                    val = payload.get(key)
                    if isinstance(val, list):
                        api_rows = [x for x in val if isinstance(x, dict)]
                        break
                    if isinstance(val, dict) and isinstance(val.get("data"), list):
                        api_rows = [x for x in val["data"] if isinstance(x, dict)]
                        break
        except Exception:
            pass
    except Exception:
        await page.wait_for_timeout(2500)

    # Give DataTables/Vue a moment to paint newly fetched rows cleanly.
    await page.wait_for_timeout(800)

    rows = page.locator(ROW_SELECTOR)
    count = await rows.count()
    items: list[str] = []
    for i in range(count):
        if len(items) >= 20:
            break
        row = rows.nth(i)
        if not await row.is_visible():
            continue
        cells = await row.locator("td").all_inner_texts()
        # Detect SP Drug's icon-only stock column (green check vs red X).
        has_stock_ok: bool | None = None
        if len(cells) >= 3 and not cells[2].strip():
            try:
                stock_html = (await row.locator("td").nth(2).inner_html()).lower()
                if any(tok in stock_html for tok in ("times", "danger", "red", "cross", "close", "out")):
                    has_stock_ok = False
                elif any(tok in stock_html for tok in ("check", "success", "green", "text-emerald")):
                    has_stock_ok = True
            except Exception:
                pass
        formatted = _format_row(cells, has_stock_ok=has_stock_ok)
        if formatted:
            img_url = await extract_card_image(row, page.url)
            if img_url:
                formatted = f"{formatted}\nIMG: {img_url}"
            row_url = await extract_card_url(row, page.url)
            if row_url:
                formatted = f"{formatted}\nURL: {row_url}"
            items.append(formatted)

    # Fallback to captured JSON rows if SP Drug returned items before the DOM finished updating.
    if not items and api_rows:
        for obj in api_rows[:20]:
            formatted = _format_api_item(obj, page.url)
            if formatted:
                items.append(formatted)
    return items
