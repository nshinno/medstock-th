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


# Generic logo/placeholder/icon image URLs filtered out so the UI renders its clean "No image" slot.
PLACEHOLDER_IMG_RE = re.compile(
    r"(?:logo|/icons?/|placeholder|no[-_]?img|no[-_]?image|default[-_]?product|checkmark|spinner|loading|\.svg(?:\?|$))",
    re.I,
)

# Non-product link paths rejected when extracting a card's direct product URL.
NON_PRODUCT_HREF_RE = re.compile(
    r"(?:add[-_]?to[-_]?cart|/cart|/checkout|/order|/buy|/login|/signin|/wishlist|javascript:|mailto:|tel:)",
    re.I,
)


def _pick_href_candidate(raw_href: str, base_url: str) -> str:
    """Resolve a product href candidate, rejecting anchors, JS links, and cart/auth paths."""
    val = (raw_href or "").strip()
    if not val or val.startswith("#") or NON_PRODUCT_HREF_RE.search(val):
        return ""
    resolved = urljoin(base_url, val)
    if not resolved.startswith(("http://", "https://")) or NON_PRODUCT_HREF_RE.search(resolved):
        return ""
    return resolved


async def extract_card_url(item: Locator, base_url: str) -> str:
    """Return the primary product detail URL inside a card/row, or '' if none exists."""
    try:
        links = item.locator("a[href]")
        count = min(await links.count(), 6)
        for idx in range(count):
            href = await links.nth(idx).get_attribute("href") or ""
            resolved = _pick_href_candidate(href, base_url)
            if resolved:
                return resolved
    except Exception:
        return ""
    return ""


def _pick_src_candidate(raw_val: str, base_url: str) -> str:
    """Resolve a single src/srcset attribute candidate, rejecting data URIs and placeholders."""
    val = (raw_val or "").strip()
    if not val or val.startswith("data:"):
        return ""
    # Handle srcset values like "https://.../a.webp 500w, https://.../b.webp 300w".
    if "," in val or " " in val:
        first_token = val.split(",")[0].strip().split()[0].strip()
        val = first_token
    if not val or val.startswith("data:"):
        return ""
    resolved = urljoin(base_url, val)
    if not resolved.startswith(("http://", "https://")) or PLACEHOLDER_IMG_RE.search(resolved):
        return ""
    return resolved


async def extract_card_image(item: Locator, base_url: str) -> str:
    """Return the first real product image URL inside a card/row, or '' if missing/placeholder."""
    try:
        imgs = item.locator("img")
        count = min(await imgs.count(), 6)
        for idx in range(count):
            img = imgs.nth(idx)
            for attr in ("data-src", "data-lazy-src", "data-original", "data-srcset", "srcset", "src"):
                resolved = _pick_src_candidate(await img.get_attribute(attr) or "", base_url)
                if resolved:
                    return resolved
            try:
                cur_src = await img.evaluate("el => el.currentSrc || ''")
                resolved = _pick_src_candidate(cur_src, base_url)
                if resolved:
                    return resolved
            except Exception:
                pass
    except Exception:
        return ""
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
            card_url = await extract_card_url(item, page.url)
            if card_url:
                text = f"{text}\nURL: {card_url}"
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
