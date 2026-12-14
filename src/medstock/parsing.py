"""Heuristic extraction of structured comparison fields from raw supplier card text."""
import re

# Bilingual regular expressions for Thai pharmacy B2B catalog metadata.
PRICE_RE = re.compile(r"(฿[ \t\u00a0]?[\d,]+(?:\.\d+)?|[\d,]+(?:\.\d+)?[ \t\u00a0]?(?:฿|บาท))")
UNIT_RE = re.compile(r"(?:฿[ \t\u00a0]?[\d,]+(?:\.\d+)?|[\d,]+(?:\.\d+)?[ \t\u00a0]?(?:฿|บาท))\s*/\s*([^\n(]+)")
CODE_RE = re.compile(r"(?:รหัสสินค้า|รหัส|SKU|Code)\s*:?\s*([A-Za-z0-9/_-]+)", re.I)
SP_CODE_LINE_RE = re.compile(r"^[A-Za-z0-9]+[-/][A-Za-z0-9]+$")
GENERIC_RE = re.compile(r"ชื่อตัวยา\s*:?\s*([^\n]+)")
BRAND_RE = re.compile(r"ยี่ห้อ\s*:?\s*([^\n]+)")
EXPIRY_RE = re.compile(
    r"(?:หมดอายุ|EXP\.?|วันหมดอายุ)\s*:?\s*([0-9]{1,2}[/-][0-9]{1,2}[/-][0-9]{2,4})"
    r"|\b([0-3]?\d/[01]?\d/20\d{2})\b",
    re.I,
)
LOT_RE = re.compile(r"Lot\s*No\.?\s*:?\s*([A-Za-z0-9_-]+)", re.I)
PROMO_RE = re.compile(r"((?:โปร(?:โมชั[น่])?|แถม|ส่วนลด|Promo)[^\n)]*)", re.I)
ETA_RE = re.compile(r"(?:delivery|จัดส่ง|ส่ง)\s*:?\s*([^\n]+)", re.I)


def _match_first(pattern: re.Pattern, text: str) -> str:
    m = pattern.search(text)
    if not m:
        return "-"
    for g in m.groups():
        if g and g.strip() and g.strip() != "-":
            return g.strip()
    return "-"


def _parse_price_num(price: str) -> float | None:
    m = re.search(r"[\d,]+(?:\.\d+)?", price)
    return float(m.group(0).replace(",", "")) if m else None


def _parse_expiry_key(expiry: str) -> str:
    m = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})$", expiry)
    if not m:
        return ""
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 2000
    return f"{y:04d}-{mo:02d}-{d:02d}"


def parse_listing(raw: str) -> dict:
    """Parse unstructured per-card DOM text into normalized pharmacy comparison fields.

    Missing attributes default to ``"-"`` so cross-supplier tables remain aligned.
    """
    lines = [ln.strip() for ln in raw.strip().splitlines() if ln.strip()]
    first_line = lines[0] if lines else "-"
    low = raw.lower()

    stock = "Unknown"
    if "out of stock" in low or "สินค้าหมด" in raw:
        stock = "Out of stock"
    elif "low stock" in low or "ใกล้หมด" in raw:
        stock = "Low stock"
    elif "in stock" in low or "มีสินค้า" in raw or "฿" in raw:
        stock = "In stock"

    code = _match_first(CODE_RE, raw)
    if code == "-":
        for ln in lines[1:4]:
            if SP_CODE_LINE_RE.match(ln):
                code = ln
                break

    raw_price = _match_first(PRICE_RE, raw).replace("\u00a0", " ")
    price_num = _parse_price_num(raw_price)
    price = f"{price_num:,.2f} ฿" if price_num is not None else "-"
    unit = _match_first(UNIT_RE, raw)
    expiry = _match_first(EXPIRY_RE, raw)
    lot = _match_first(LOT_RE, raw)
    generic = _match_first(GENERIC_RE, raw)
    brand = _match_first(BRAND_RE, raw)
    promo = _match_first(PROMO_RE, raw)
    eta = _match_first(ETA_RE, raw)

    return {
        "raw_item": first_line,
        "code": code,
        "generic": generic,
        "brand": brand,
        "stock": stock,
        "price": price,
        "price_num": price_num,
        "unit": unit,
        "expiry": expiry,
        "expiry_key": _parse_expiry_key(expiry),
        "lot": lot,
        "promo": promo,
        "eta": eta,
    }
