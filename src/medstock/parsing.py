"""Heuristic extraction of structured comparison fields from raw supplier card text."""
from datetime import date
import re

# Bilingual regular expressions for Thai pharmacy B2B catalog metadata.
PRICE_RE = re.compile(r"(฿[ \t\u00a0]?[\d,]+(?:\.\d+)?|[\d,]+(?:\.\d+)?[ \t\u00a0]?(?:฿|บาท))")
UNIT_RE = re.compile(r"(?:฿[ \t\u00a0]?[\d,]+(?:\.\d+)?|[\d,]+(?:\.\d+)?[ \t\u00a0]?(?:฿|บาท))\s*/\s*([^\n(]+)")
CODE_RE = re.compile(r"(?:รหัสสินค้า|รหัส|SKU|Code)\s*:?\s*([A-Za-z0-9/_-]+)", re.I)
SP_CODE_LINE_RE = re.compile(r"^[A-Za-z0-9]+[-/][A-Za-z0-9]+$")
GENERIC_RE = re.compile(r"ชื่อตัวยา\s*:?\s*([^\n]+)")
EXPIRY_RE = re.compile(
    r"(?:หมดอายุ|EXP\.?|วันหมดอายุ)\s*:?\s*([0-9]{1,2}[/-][0-9]{1,2}[/-][0-9]{2,4})"
    r"|\b([0-3]?\d/[01]?\d/20\d{2})\b",
    re.I,
)
LOT_RE = re.compile(r"Lot\s*No\.?\s*:?\s*([A-Za-z0-9_-]+)", re.I)
PROMO_RE = re.compile(r"((?:โปร(?:โมชั[น่])?|แถม|ส่วนลด|Promo)[^\n)]*)", re.I)
ETA_RE = re.compile(r"(?:delivery|จัดส่ง|ส่ง)\s*:?\s*([^\n]+)", re.I)
IMG_LINE_RE = re.compile(r"^IMG:\s*(https?://\S+)\s*$", re.M)
URL_LINE_RE = re.compile(r"^URL:\s*(https?://\S+)\s*$", re.M)
TIERS_LINE_RE = re.compile(r"^ราคาต่อหน่วย:\s*(.+)$", re.M)
TIER_ENTRY_RE = re.compile(
    r"฿([\d,]+(?:\.\d+)?)\s*/\s*([^|(\n]+?)(?:\s*\(x(\d+)\))?(?:\s*\(>=(\d+)\))?$"
)

# Ordered dosage-form heuristics; checked before generic fallbacks to avoid false positives.
DOSAGE_FORM_PATTERNS: tuple[tuple[str, re.Pattern], ...] = (
    ("Patch", re.compile(r"\b(?:clip\s*cap|patch|plaster|bandage|gauze|syringe)\b|หมวกคลุมผม|แผ่นแปะ|พลาสเตอร์|ผ้าก๊อซ|ผ้าพัน", re.I)),
    # Solution placed before Syrup/Powder so liquid sachets (e.g. NIZORAL SHAMPOO 50x6ml (ซอง)) classify as Solution.
    (
        "Solution",
        re.compile(
            r"\b(?:oral\s*sol(?:ution)?|solution|soln?|shampoo|selsun|selenium\s*sulfide|alcohol|saline|cleanser|wash|"
            r"mouthwash|gargle|antiseptic|povidone|chlorhexidine|liquid)\b|"
            r"แอลกอฮอล์|แชมพู|น้ำยา|น้ำเกลือ|ล้างจมูก|บ้วนปาก|สบู่เหลว|โซลูชัน",
            re.I,
        ),
    ),
    ("Syrup", re.compile(r"\b(?:syrup|susp(?:ension)?|elixir)\b|น้ำเชื่อม|ยาน้ำเชื่อม|ยาน้ำแขวนตะกอน|ยาน้ำ", re.I)),
    ("Spray", re.compile(r"\b(?:spray|inhaler|nasal)\b|สเปรย์|พ่น|ยาดม", re.I)),
    ("Drops", re.compile(r"\b(?:drops?|eye\s*drop|ear\s*drop)\b|ยาหยอด|หยอดตา", re.I)),
    ("Cream", re.compile(r"\b(?:cream|ointment|oint|gel|balm|lotion)\b|ครีม|ขี้ผึ้ง|เจล|ยาหม่อง", re.I)),
    ("Tablet", re.compile(r"\b(?:tablets?|tabs?|caplets?|\d+\s*x\s*\d+'?s|(?:10|20|30|50|100|500|1000)'?s)\b|ยาเม็ด|เม็ด", re.I)),
    ("Capsule", re.compile(r"\b(?:capsules?|caps)\b|แคปซูล", re.I)),
    ("Powder", re.compile(r"\b(?:powder|sachet|granule)\b|ยาผง|ยาชง|ซอง", re.I)),
    ("Injection", re.compile(r"\b(?:inj(?:ection)?|ampoule|vial)\b|ยาฉีด", re.I)),
)


def parse_price_tiers(raw_text: str) -> list[dict]:
    """Extract multi-unit / dynamic pricing tiers from a listing's raw text."""
    m = TIERS_LINE_RE.search(raw_text or "")
    if not m:
        return []
    tiers: list[dict] = []
    for part in m.group(1).split("|"):
        seg = part.strip()
        em = TIER_ENTRY_RE.match(seg)
        if not em:
            continue
        price_num = float(em.group(1).replace(",", ""))
        unit = em.group(2).strip()
        volume = int(em.group(3)) if em.group(3) else 1
        min_qty = int(em.group(4)) if em.group(4) else 1
        tiers.append({
            "unit": unit,
            "price_num": price_num,
            "price": f"{price_num:,.2f} ฿",
            "volume": volume,
            "min_qty": min_qty,
        })
    return tiers


def extract_dosage_form(text: str) -> str:
    """Classify a listing into a clean pharmacy dosage form / product type."""
    for label, pattern in DOSAGE_FORM_PATTERNS:
        if pattern.search(text):
            return label
    return "Other"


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


def classify_expiry(expiry_key: str) -> str:
    """Classify an ISO expiry date into 'expired', 'critical' (< 6m), 'warn' (< 1y), or 'ok'."""
    if not expiry_key or expiry_key.startswith("9999"):
        return "ok"
    try:
        exp = date.fromisoformat(expiry_key)
    except ValueError:
        return "ok"
    days = (exp - date.today()).days
    if days < 0:
        return "expired"
    if days <= 180:
        return "critical"
    if days <= 365:
        return "warn"
    return "ok"


def parse_listing(raw: str) -> dict:
    """Parse unstructured per-card DOM text into normalized pharmacy comparison fields.

    Missing attributes default to ``"-"`` so cross-supplier tables remain aligned.
    """
    img_match = IMG_LINE_RE.search(raw)
    image_url = img_match.group(1).strip() if img_match else ""
    url_match = URL_LINE_RE.search(raw)
    product_url = url_match.group(1).strip() if url_match else ""
    clean_raw = URL_LINE_RE.sub("", IMG_LINE_RE.sub("", raw)).strip()

    lines = [ln.strip() for ln in clean_raw.splitlines() if ln.strip()]
    first_line = lines[0] if lines else "-"
    low = clean_raw.lower()

    stock = "Unknown"
    if "out of stock" in low or "สินค้าหมด" in clean_raw:
        stock = "Out of stock"
    elif "low stock" in low or "ใกล้หมด" in clean_raw:
        stock = "Low stock"
    elif "in stock" in low or "มีสินค้า" in clean_raw or "฿" in clean_raw:
        stock = "In stock"

    code = _match_first(CODE_RE, clean_raw)
    if code == "-":
        for ln in lines[1:4]:
            if SP_CODE_LINE_RE.match(ln):
                code = ln
                break

    raw_price = _match_first(PRICE_RE, clean_raw).replace("\u00a0", " ")
    price_num = _parse_price_num(raw_price)
    price = f"{price_num:,.2f} ฿" if price_num is not None else "-"
    unit = _match_first(UNIT_RE, clean_raw)
    # Normalize compact units like "Bottle100s" -> "Bottle 100s"
    unit = re.sub(r"([A-Za-z])(\d)", r"\1 \2", unit) if unit != "-" else "-"
    expiry = _match_first(EXPIRY_RE, clean_raw)
    lot = _match_first(LOT_RE, clean_raw)
    generic = _match_first(GENERIC_RE, clean_raw)
    dosage_form = extract_dosage_form(f"{first_line} {unit}")
    promo = _match_first(PROMO_RE, clean_raw)
    eta = _match_first(ETA_RE, clean_raw)

    return {
        "raw_item": first_line,
        "raw_text": clean_raw,
        "image_url": image_url,
        "product_url": product_url,
        "code": code,
        "generic": generic,
        "dosage_form": dosage_form,
        "stock": stock,
        "price": price,
        "price_num": price_num,
        "price_tiers": parse_price_tiers(clean_raw),
        "unit": unit,
        "expiry": expiry,
        "expiry_key": _parse_expiry_key(expiry),
        "lot": lot,
        "promo": promo,
        "eta": eta,
    }
