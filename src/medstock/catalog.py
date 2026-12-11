"""Lightweight, zero-dependency medicine autocomplete and typo suggestion index.

Loads product names from a local Excel stock sheet (``StockBal_MinMax.xlsx`` in the
repository root or ``data/`` directory) using Python's standard library. Fails open
to an empty catalog when no local spreadsheet is present.
"""
import difflib
import re
import zipfile
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

from medstock.config import ROOT

NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
CELL_COL_RE = re.compile(r"^([A-Z]+)")


def _find_stock_sheet() -> Path | None:
    """Locate the local stock spreadsheet in repository root or data/."""
    for candidate in (ROOT / "StockBal_MinMax.xlsx", ROOT / "data" / "StockBal_MinMax.xlsx"):
        if candidate.exists():
            return candidate
    for folder in (ROOT, ROOT / "data"):
        if folder.exists():
            matches = sorted(folder.glob("StockBal*.xlsx"))
            if matches:
                return matches[0]
    return None


def _cell_text(cell: ET.Element, shared: list[str]) -> str:
    ctype = cell.attrib.get("t")
    if ctype == "inlineStr":
        return "".join(t.text or "" for t in cell.findall(".//s:t", NS)).strip()
    val = cell.find("s:v", NS)
    if val is None or val.text is None:
        return ""
    if ctype == "s":
        idx = int(val.text)
        return shared[idx].strip() if 0 <= idx < len(shared) else ""
    return val.text.strip()


@lru_cache(maxsize=1)
def load_catalog() -> list[str]:
    """Parse unique product names from the 'สินค้า' column of the local stock sheet."""
    path = _find_stock_sheet()
    if path is None:
        return []
    try:
        with zipfile.ZipFile(path) as zf:
            shared: list[str] = []
            if "xl/sharedStrings.xml" in zf.namelist():
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                shared = [
                    "".join(t.text or "" for t in si.findall(".//s:t", NS))
                    for si in ss_root.findall("s:si", NS)
                ]
            sheet_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    except Exception:
        return []

    target_col: str | None = None
    items: list[str] = []
    seen: set[str] = set()

    for row in sheet_root.findall(".//s:sheetData/s:row", NS):
        cells: dict[str, str] = {}
        for cell in row.findall("s:c", NS):
            m = CELL_COL_RE.match(cell.attrib.get("r", ""))
            if not m:
                continue
            text = _cell_text(cell, shared)
            if text:
                cells[m.group(1)] = text
        if not cells:
            continue
        if target_col is None:
            for col, val in cells.items():
                if val in ("สินค้า", "ชื่อสินค้า", "Medicine", "Product"):
                    target_col = col
                    break
            continue
        name = cells.get(target_col, "").strip()
        if name and name not in seen:
            seen.add(name)
            items.append(name)
    return items


def suggest(query: str, limit: int = 8) -> list[str]:
    """Return prefix, substring, and fuzzy typo-corrected matches from the local catalog."""
    q = query.strip().lower()
    if not q:
        return []
    catalog = load_catalog()
    if not catalog:
        return []

    results: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        if item not in seen and len(results) < limit:
            seen.add(item)
            results.append(item)

    # 1. Prefix matches
    for item in catalog:
        if item.lower().startswith(q):
            _add(item)

    # 2. Substring matches
    if len(results) < limit:
        for item in catalog:
            if q in item.lower():
                _add(item)

    # 3. Fuzzy autocorrect against full names and leading tokens (for typos like 'amlopin')
    if len(results) < limit and len(q) >= 2:
        scored: list[tuple[float, str]] = []
        for item in catalog:
            if item in seen:
                continue
            low = item.lower()
            first_tok = low.split()[0] if low.split() else low
            ratio = max(
                difflib.SequenceMatcher(None, q, first_tok).ratio(),
                difflib.SequenceMatcher(None, q, low[: len(q) + 4]).ratio(),
            )
            if ratio >= 0.58:
                scored.append((ratio, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        for _, item in scored:
            _add(item)

    return results
