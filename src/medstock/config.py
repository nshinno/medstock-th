"""Centralized configuration for repository paths, supplier registries, and local LLM parameters."""
from datetime import datetime
import os
import re
from pathlib import Path
from urllib.parse import quote_plus

# Resolve repository root dynamically so modules remain portable across working directories.
ROOT = Path(__file__).resolve().parents[2]
AUTH_DIR = ROOT / ".auth"             # Serialized Playwright storage states (gitignored).
RECORDINGS_DIR = ROOT / "recordings"  # Raw Playwright codegen transcripts (gitignored).
DATA_DIR = ROOT / "data"              # Local datasets & runtime cache (gitignored).
RAW_DATA_DIR = DATA_DIR / "raw"       # Original downloaded archives (.zip).
REFERENCE_DIR = DATA_DIR / "reference"  # Extracted official datasets (TMT / TTMT).
CATALOG_DIR = DATA_DIR / "catalog"    # Local pharmacy stock sheets (StockBal*.xlsx).
CACHE_DIR = DATA_DIR / "cache"        # Local fallback state (history.json).

# Load optional local .env file without requiring third-party dependencies.
_ENV_FILE = ROOT / ".env"
if _ENV_FILE.exists():
    for _line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

# Optional PostgreSQL connection string (e.g. Supabase Session Pooler) for cached daily sync.
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

# Local inference endpoint and default model identifier; overridable via environment variables.
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")

# Mapping of human-readable supplier display names to their respective authentication entry URLs.
SUPPLIERS: dict[str, str] = {
    "Forte 2022 Korat": "https://www.forte2022korat.com/login",
    "VM Drug": "https://www.vmdrug.co.th/?redirect=https%3A%2F%2Fwww.vmdrug.co.th%2Fportal",
    "SP Drug": "https://spdrug.com/",
    "Jaidee Pharma": "https://jaideepharma.com/",
    "PKS Online": "https://pksonline.ddns.net/pages/home/home.aspx",
    "Sangthong": "http://www.sangthongsaraburi.com/pages/login.php",
}

# Order cutoff & expected delivery timetable per supplier (keyed by snake_case supplier_id).
SUPPLIER_SCHEDULES: dict[str, dict[str, dict[str, str]]] = {
    "sangthong": {
        "en": {"order_before": "Mon & Thu 16:00", "arrived": "Tue morning"},
        "th": {"order_before": "จันทร์ & พฤหัสฯ 16:00", "arrived": "เช้าวันอังคาร"},
    },
    "forte_2022_korat": {
        "en": {"order_before": "Mon, Wed & Fri 14:00", "arrived": "Tue, Thu & Sat morning"},
        "th": {"order_before": "จันทร์, พุธ & ศุกร์ 14:00", "arrived": "เช้าวันอังคาร, พฤหัสฯ, เสาร์"},
    },
    "pks_online": {
        "en": {"order_before": "Wed 16:00", "arrived": "Thu morning"},
        "th": {"order_before": "พุธ 16:00", "arrived": "เช้าวันพฤหัสฯ"},
    },
    "sp_drug": {
        "en": {"order_before": "Sat 12:00", "arrived": "Mon afternoon"},
        "th": {"order_before": "เสาร์ 12:00", "arrived": "บ่ายวันจันทร์"},
    },
    "jaidee_pharma": {
        "en": {"order_before": "Tue & Fri 17:00", "arrived": "Wed & Sat afternoon"},
        "th": {"order_before": "อังคาร & ศุกร์ 17:00", "arrived": "บ่ายวันพุธ & เสาร์"},
    },
    "vm_drug": {
        "en": {"order_before": "Everyday 12:00", "arrived": "1–2 days"},
        "th": {"order_before": "ทุกวัน 12:00", "arrived": "1–2 วัน"},
    },
}


# Cutoff schedule rules: weekday integers (Mon=0 .. Sun=6) and (hour, minute) local cutoff time.
_CUTOFF_RULES: dict[str, tuple[tuple[int, ...], int, int]] = {
    "sangthong": ((0, 3), 16, 0),            # Mon & Thu 16:00
    "forte_2022_korat": ((0, 2, 4), 14, 0),  # Mon, Wed, Fri 14:00
    "pks_online": ((2,), 16, 0),             # Wed 16:00
    "sp_drug": ((5,), 12, 0),                # Sat 12:00
    "jaidee_pharma": ((1, 4), 17, 0),        # Tue & Fri 17:00
    "vm_drug": ((0, 1, 2, 3, 4, 5, 6), 12, 0),  # Everyday 12:00
}
_WEEKDAY_SHORT = {
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "th": ("จ.", "อ.", "พ.", "พฤ.", "ศ.", "ส.", "อา."),
}


def supplier_schedule(sid: str, lang: str = "en", now: datetime | None = None) -> dict[str, str]:
    """Return localized delivery timetable plus live cutoff status for a supplier_id."""
    entry = SUPPLIER_SCHEDULES.get(sid)
    if not entry:
        return {"order_before": "", "arrived": "", "cutoff_state": "", "cutoff_label": ""}
    base = dict(entry.get(lang, entry["en"]))
    rule = _CUTOFF_RULES.get(sid)
    if not rule:
        base.update({"cutoff_state": "", "cutoff_label": ""})
        return base

    days, hour, minute = rule
    cur = now or datetime.now()
    today = cur.weekday()
    hhmm = f"{hour:02d}:{minute:02d}"
    cur_mins = cur.hour * 60 + cur.minute
    cut_mins = hour * 60 + minute

    if today in days and cur_mins < cut_mins:
        rem = cut_mins - cur_mins
        if rem < 60:
            lbl = f"สั่งได้อีก {rem} นาที ({hhmm})" if lang == "th" else f"{rem}m left today ({hhmm})"
        else:
            lbl = f"เปิดรอบวันนี้ถึง {hhmm}" if lang == "th" else f"Open today until {hhmm}"
        base.update({"cutoff_state": "open_today", "cutoff_label": lbl})
    elif today in days:
        lbl = f"ปิดรอบวันนี้แล้ว ({hhmm})" if lang == "th" else f"Today's {hhmm} cutoff passed"
        base.update({"cutoff_state": "passed_today", "cutoff_label": lbl})
    else:
        next_day = next(((today + d) % 7 for d in range(1, 8) if (today + d) % 7 in days), days[0])
        day_name = _WEEKDAY_SHORT.get(lang, _WEEKDAY_SHORT["en"])[next_day]
        lbl = f"รอบถัดไป {day_name} {hhmm}" if lang == "th" else f"Next: {day_name} {hhmm}"
        base.update({"cutoff_state": "upcoming", "cutoff_label": lbl})
    return base


def supplier_id(name: str) -> str:
    """Normalize a display name into a deterministic snake_case filesystem identifier."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


_CANONICAL_SUPPLIER_NAMES: dict[str, str] = {supplier_id(name): name for name in SUPPLIERS}


def supplier_name(sid: str) -> str:
    """Resolve a snake_case supplier_id back to its canonical SUPPLIERS display name."""
    key = supplier_id(sid)
    return _CANONICAL_SUPPLIER_NAMES.get(key, sid.replace("_", " ").title())


def supplier_product_fallback_url(sid: str, query_text: str = "") -> str:
    """Return a clean supplier search/catalog URL when a direct product permalink wasn't captured."""
    key = supplier_id(sid)
    q = (query_text or "").strip()
    if key == "forte_2022_korat":
        return f"https://www.forte2022korat.com/product?search={quote_plus(q)}" if q else "https://www.forte2022korat.com/product"
    if key == "jaidee_pharma":
        return f"https://jaideepharma.com/?s={quote_plus(q)}&post_type=product" if q else "https://jaideepharma.com/shop/"
    if key == "sp_drug":
        return "https://spdrug.com/product/list"
    for name, url in SUPPLIERS.items():
        if supplier_id(name) == key:
            return url
    return ""


def login_file(name: str) -> Path:
    """Return the expected storage-state JSON path for the specified supplier."""
    return AUTH_DIR / f"{supplier_id(name)}.json"
