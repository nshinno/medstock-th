"""Heuristic extraction of structured comparison fields from raw supplier card text."""
import re

# Bilingual regular expressions targeting Thai Baht (฿ / บาท) prices and delivery estimates.
PRICE_RE = re.compile(r"(฿\s?[\d,]+(?:\.\d+)?[^\n]*|[\d,]+(?:\.\d+)?\s?บาท[^\n]*)")
ETA_RE = re.compile(r"(?:delivery|ส่ง)[^\n:]*:?\s*([^\n]+)", re.I)


def parse_listing(raw: str) -> dict:
    """Parse unstructured DOM card text into normalized display fields.

    Note: Serves as a lightweight Milestone 1 heuristic prior to Stage 2
    Thai Medical Terminology (TMT) entity normalization.
    """
    low = raw.lower()
    stock = "Unknown"
    if "out of stock" in low or "หมด" in raw:
        stock = "Out of stock"
    elif "low stock" in low:
        stock = "Low stock"
    elif "in stock" in low or "มีสินค้า" in raw:
        stock = "In stock"
    price, eta = PRICE_RE.search(raw), ETA_RE.search(raw)
    return {
        "raw_item": raw.strip().split("\n")[0],
        "stock": stock,
        "price": price.group(1).strip() if price else "-",
        "eta": eta.group(1).strip() if eta else "-",
    }
