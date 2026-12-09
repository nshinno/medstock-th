"""Centralized configuration for repository paths, supplier registries, and local LLM parameters."""
import os
import re
from pathlib import Path

# Resolve repository root dynamically so modules remain portable across working directories.
ROOT = Path(__file__).resolve().parents[2]
AUTH_DIR = ROOT / ".auth"             # Serialized Playwright storage states (gitignored).
RECORDINGS_DIR = ROOT / "recordings"  # Raw Playwright codegen transcripts (gitignored).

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
