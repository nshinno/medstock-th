"""Shared settings: folders and the supplier list."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AUTH_DIR = ROOT / ".auth"             # saved logins (private)
RECORDINGS_DIR = ROOT / "recordings"  # codegen recordings

# ---- EDIT THIS LIST: "Supplier name": "login page address" ----
SUPPLIERS: dict[str, str] = {
    "Forte 2022 Korat": "https://www.forte2022korat.com/login",
    "VM Drug": "https://www.vmdrug.co.th/?redirect=https%3A%2F%2Fwww.vmdrug.co.th%2Fportal",
    "SP Drug": "https://spdrug.com/",
    "Jaidee Pharma": "https://jaideepharma.com/",
    "PKS Online": "https://pksonline.ddns.net/pages/home/home.aspx",
}


def supplier_id(name: str) -> str:
    """'Sauce Demo' -> 'sauce_demo' (used as the login file name)."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def login_file(name: str) -> Path:
    return AUTH_DIR / f"{supplier_id(name)}.json"
