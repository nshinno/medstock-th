"""Shared per-row / per-card read-only extraction utilities for supplier adapters."""
import re
from urllib.parse import urljoin

from playwright.async_api import Locator, Page

# Common search input selectors across Thai pharmacy B2B portals.
SEARCH_INPUTS = (
    "input[type='search']",
    "input[placeholder*='ค้นหา']",
    "input[placeholder*='Search' i]",
    "input[name*='search' i]",
    "input[name*='keyword' i]",
    "input[name='q']",
)

# Candidate containers enclosing search results (excluding page chrome such as header/nav/footer).
RESULTS_CONTAINERS = (
    "[class*='search-result']",
    "[class*='product-list']",
    "[class*='catalog']",
    "main",
    "[role='main']",
    "#content",
)

# Individual item locators evaluated strictly inside a results container.
ITEM_SELECTORS = (
    "table tbody tr",
    ".products .product",
    ".product-card",
    ".product-item",
    "[class*='product-card']",
    "[class*='product-item']",
    "[class*='item-card']",
    "article",
    ".card",
)

# Action-button labels stripped from per-card text so only item metadata remains.
NOISE_LINE_RE = re.compile(
    r"^(?:เพิ่มลงตะกร้า|หยิบใส่ตะกร้า|ใส่ตะกร้า|สั่งซื้อ|ซื้อเลย|add to cart|buy now|order|[\+\-]\s*)$",
    re.I,
)

# Empty-result banner text that must never be mistaken for a product listing.
EMPTY_RESULT_RE = re.compile(
    r"(?:ไม่พบผลลัพธ์|ไม่พบสินค้า|ไม่พบข้อมูล|no\s+results|no\s+products\s+(?:were\s+)?found)",
    re.I,
)


async def extract_card_image(item: Locator, base_url: str) -> str:
    """Return the first real product image URL inside a card/row, resolved against ``base_url``."""
    img = item.locator("img").first
    if await img.count() == 0:
        return ""
    for attr in ("data-src", "data-lazy-src", "src"):
        val = (await img.get_attribute(attr) or "").strip()
        if val and not val.startswith("data:"):
            return urljoin(base_url, val)
    return ""


def _clean_item_text(raw: str) -> str:
    """Normalize a single card/row inner_text() by removing blank and cart-action lines."""
    lines = [
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not NOISE_LINE_RE.match(line.strip())
    ]
    return "\n".join(lines)


async def extract_items(
    page: Page,
    item_selector: str | None = None,
    container_selector: str | None = None,
    limit: int = 20,
) -> list[str]:
    """Extract clean per-row / per-card ``inner_text()`` strings inside the results container.

    Explicitly avoids whole-page ``body`` scraping so headers, loyalty banners,
    sidebar filters, and cart controls are excluded.
    """
    scope: Page | Locator = page
    containers = (container_selector,) if container_selector else RESULTS_CONTAINERS
    for c_sel in containers:
        loc = page.locator(c_sel).first
        if await loc.count() > 0:
            scope = loc
            break

    selectors = (item_selector,) if item_selector else ITEM_SELECTORS
    for sel in selectors:
        # Exclude elements nested inside header/nav/footer/aside chrome.
        items = scope.locator(sel).filter(has_not=page.locator("header, nav, footer"))
        count = await items.count()
        if count == 0:
            continue
        results: list[str] = []
        for i in range(min(count, limit)):
            item = items.nth(i)
            text = _clean_item_text(await item.inner_text())
            if not text or EMPTY_RESULT_RE.search(text):
                continue
            # Promote card heading (e.g. WooCommerce product title) to line 1 over category labels.
            title_loc = item.locator(".woocommerce-loop-product__title, h2, h3").first
            if await title_loc.count() > 0:
                title = (await title_loc.inner_text()).strip()
                if title and not text.startswith(title):
                    lines = [ln for ln in text.splitlines() if ln != title]
                    text = "\n".join([title, *lines])
            img_url = await extract_card_image(item, page.url)
            if img_url:
                text = f"{text}\nIMG: {img_url}"
            results.append(text)
        if results:
            return results
    return []


async def generic_search(
    page: Page,
    medicine_name: str,
    item_selector: str | None = None,
    container_selector: str | None = None,
    limit: int = 20,
) -> list[str]:
    """Submit ``medicine_name`` in a visible search input and return per-card ``inner_text()``."""
    await page.wait_for_load_state("domcontentloaded")
    await page.wait_for_timeout(1200)

    for sel in SEARCH_INPUTS:
        box = page.locator(sel).first
        if await box.count() > 0 and await box.is_visible():
            await box.fill(medicine_name)
            await box.press("Enter")
            await page.wait_for_load_state("domcontentloaded")
            await page.wait_for_timeout(1500)
            break

    return await extract_items(
        page,
        item_selector=item_selector,
        container_selector=container_selector,
        limit=limit,
    )
