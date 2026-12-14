"""Centralized configuration for repository paths, supplier registries, and local LLM parameters."""
import os
import re
from pathlib import Path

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
}


def supplier_id(name: str) -> str:
    """Normalize a display name into a deterministic snake_case filesystem identifier."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def login_file(name: str) -> Path:
    """Return the expected storage-state JSON path for the specified supplier."""
    return AUTH_DIR / f"{supplier_id(name)}.json"
