"""Auto-discovered registry of deterministic, read-only supplier search adapters.

Adapter contract:
  Any non-private module ``src/medstock/suppliers/<supplier_id>.py`` defining:
    - ``START_URL: str`` — authenticated search entry URL.
    - ``async def search(page: Page, medicine_name: str) -> list[str]`` — executes
      a read-only query and returns raw ``inner_text()`` strings for matched cards.
"""
import importlib
from pathlib import Path

ADAPTERS: dict = {}

for _file in sorted(Path(__file__).parent.glob("*.py")):
    if _file.stem.startswith("_"):
        continue
    _mod = importlib.import_module(f"{__name__}.{_file.stem}")
    if hasattr(_mod, "START_URL") and hasattr(_mod, "search"):
        ADAPTERS[_file.stem] = _mod
