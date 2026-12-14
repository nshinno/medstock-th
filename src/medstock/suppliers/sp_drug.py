"""Read-only search adapter for SP Drug."""
import re

from playwright.async_api import Page

from medstock.suppliers._base import _clean_item_text, extract_card_image

START_URL = "https://spdrug.com/product/list"
SEARCH_INPUT = "#filter_product_search"
ROW_SELECTOR = "table tbody tr"
NAME_RE = re.compile(r"ชื่อ:\s*([^\n]+)")


def _format_row(cells: list[str]) -> str:
    """Normalize SP Drug catalog table cells into a clean multi-line card with title and ฿ price."""
    # Real catalog rows have 8 columns; skip hidden detail-modal tables (2-column label/value rows).
    if len(cells) < 6:
        return ""
    joined = _clean_item_text("\n".join(c for c in cells if c.strip()))
    if not joined or "ไม่พบข้อมูล" in joined or "No data" in joined:
        return ""

    # Extract product name from "ชื่อ: ..." so parsing.py places it on line 1 (raw_item).
    m = NAME_RE.search(joined)
    title = m.group(1).strip() if m else joined.splitlines()[0]

    # SP Drug table columns: [0]=img, [1]=code/name, [2]=stock, [3]=expiry, [4]=price/promo, [5]=unit
    price_line = ""
    if len(cells) >= 6:
        price_raw = cells[4].strip()
        unit = cells[5].strip()
        if price_raw and re.match(r"[\d,]+(?:\.\d+)?", price_raw):
            first_price = price_raw.splitlines()[0].strip()
            promo = " ".join(ln.strip() for ln in price_raw.splitlines()[1:] if ln.strip())
            price_line = f"฿{first_price}" + (f" / {unit}" if unit else "") + (f" ({promo})" if promo else "")

    lines = [title]
    if price_line:
        lines.append(price_line)
    for ln in joined.splitlines():
        if ln != title and ln not in lines:
            lines.append(ln)
    return "\n".join(lines)


async def search(page: Page, medicine_name: str) -> list[str]:
    """Query SP Drug catalog table and return clean per-row ``inner_text()`` strings."""
    box = page.locator(SEARCH_INPUT)
    await box.wait_for(state="visible", timeout=10_000)
    await box.click()
    await box.fill(medicine_name)

    # Trigger SP Drug's AJAX table reload via the recorded #searchProductForm button.
    search_btn = page.locator("#searchProductForm").get_by_role("button").first
    try:
        async with page.expect_response(
            lambda r: "/api/product/list" in r.url and r.status == 200,
            timeout=6_000,
        ):
            if await search_btn.count() > 0 and await search_btn.is_visible():
                await search_btn.click()
            else:
                await box.press("Enter")
    except Exception:
        await page.wait_for_timeout(1500)
    await page.wait_for_timeout(500)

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
        formatted = _format_row(cells)
        if formatted:
            img_url = await extract_card_image(row, page.url)
            if img_url:
                formatted = f"{formatted}\nIMG: {img_url}"
            items.append(formatted)
    return items
