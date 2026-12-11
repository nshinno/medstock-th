"""Read-only search adapter for Forte 2022 Korat."""
from urllib.parse import quote_plus

from playwright.async_api import Page

from medstock.suppliers._base import _clean_item_text

START_URL = "https://www.forte2022korat.com/product"
SEARCH_URL = "https://www.forte2022korat.com/product?search={query}"
CARD_SELECTOR = "a[href*='/product/']"


async def search(page: Page, medicine_name: str) -> list[str]:
    """Query Forte 2022 Korat catalog and return clean per-card ``inner_text()`` strings."""
    url = SEARCH_URL.format(query=quote_plus(medicine_name))
    await page.goto(url, wait_until="domcontentloaded")
    try:
        await page.locator(CARD_SELECTOR).first.wait_for(state="visible", timeout=8_000)
    except Exception:
        return []
    await page.wait_for_timeout(500)

    # Climb from each non-empty product link to its enclosing card container (holds code, expiry, price, stock).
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
        card_text = _clean_item_text(await link.locator("xpath=..").inner_text())
        if card_text and card_text not in seen:
            seen.add(card_text)
            items.append(card_text)
    return items
