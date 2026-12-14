"""Lightweight, zero-dependency medicine autocomplete and typo suggestion index.

Loads product names from a local Excel stock sheet (``StockBal_MinMax.xlsx`` in the
repository root or ``data/`` directory) using Python's standard library. Fails open
to an empty catalog when no local spreadsheet is present.
"""
import difflib
import re
import sqlite3
import zipfile
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

from medstock.config import CACHE_DIR, CATALOG_DIR, DATA_DIR, ROOT

TMT_INDEX_DB = CACHE_DIR / "tmt_index.db"
_TMT_CONN: sqlite3.Connection | None = None

NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
CELL_COL_RE = re.compile(r"^([A-Z]+)")


def _find_stock_sheet() -> Path | None:
    """Locate the local stock spreadsheet in data/catalog/, data/, or repository root."""
    search_dirs = (CATALOG_DIR, DATA_DIR, ROOT)
    for folder in search_dirs:
        candidate = folder / "StockBal_MinMax.xlsx"
        if candidate.exists():
            return candidate
    for folder in search_dirs:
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


def parse_stock_sheet_bytes(raw_bytes: bytes) -> list[dict]:
    """Parse full stock rows (sku, name, location, qty, unit, stock_min, stock_max) from an .xlsx file."""
    import io

    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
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

    col_map: dict[str, str] = {}
    items: list[dict] = []
    seen: set[str] = set()

    def _to_int(val: str) -> int:
        try:
            return int(float(val.replace(",", "").strip()))
        except Exception:
            return 0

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
        if "name" not in col_map:
            for col, val in cells.items():
                v = val.strip()
                if v in ("สินค้า", "ชื่อสินค้า", "Medicine", "Product"):
                    col_map["name"] = col
                elif v in ("รหัส", "SKU", "Code"):
                    col_map["sku"] = col
                elif v in ("สถานที่เก็บ", "Location", "Shelf"):
                    col_map["location"] = col
                elif v in ("จำนวน", "Qty", "Balance", "Stock"):
                    col_map["qty"] = col
                elif v in ("หน่วย", "Unit"):
                    col_map["unit"] = col
                elif v.lower() in ("stock min", "min"):
                    col_map["min"] = col
                elif v.lower() in ("stock max", "max"):
                    col_map["max"] = col
            continue

        name = cells.get(col_map.get("name", ""), "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        items.append({
            "sku": cells.get(col_map.get("sku", ""), "").strip(),
            "name": name,
            "location": cells.get(col_map.get("location", ""), "").strip(),
            "qty": _to_int(cells.get(col_map.get("qty", ""), "0")),
            "unit": cells.get(col_map.get("unit", ""), "").strip() or "-",
            "stock_min": _to_int(cells.get(col_map.get("min", ""), "0")),
            "stock_max": _to_int(cells.get(col_map.get("max", ""), "0")),
        })
    return items


def load_stock_records() -> list[dict]:
    """Load full structured stock records from the local StockBal_MinMax.xlsx file."""
    path = _find_stock_sheet()
    if path is None:
        return []
    return parse_stock_sheet_bytes(path.read_bytes())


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


def _tmt_conn() -> sqlite3.Connection | None:
    """Open a persistent read-only SQLite connection to the TMT/TTMT index when available."""
    global _TMT_CONN
    if not TMT_INDEX_DB.exists():
        return None
    if _TMT_CONN is None:
        _TMT_CONN = sqlite3.connect(f"file:{TMT_INDEX_DB}?mode=ro", uri=True, check_same_thread=False)
        _TMT_CONN.row_factory = sqlite3.Row
    return _TMT_CONN


def _word_start_match(q: str, text: str) -> bool:
    """Return True if ``q`` starts any word in ``text`` (avoids matching 'am' inside 'CREAM')."""
    return bool(re.search(rf"(?:^|[\s\-/(]){re.escape(q)}", text))


def _query_tmt(q: str, limit: int, exclude_lower: set[str], mode: str = "all") -> list[dict[str, str]]:
    """Fast lookup against SQLite TMT/TTMT index (name & generic only — never manufacturer noise)."""
    conn = _tmt_conn()
    if conn is None or len(q) < 2:
        return []

    out: list[dict[str, str]] = []
    seen = set(exclude_lower)

    def _push(row) -> None:
        name = row["name"]
        key = name.lower()
        if key in seen or len(out) >= limit:
            return
        seen.add(key)
        parts = [p for p in (row["generic"], row["manufacturer"]) if p and p != "Generic (VTM)"]
        subtitle = " · ".join(parts[:2]) if parts else (row["generic"] or "")
        out.append({"name": name, "subtitle": subtitle, "source": row["source"]})

    # 1. Exact prefix match on name_lower (uses B-tree index, < 1 ms)
    if mode in ("prefix", "all"):
        cur = conn.execute(
            """
            SELECT name, generic, manufacturer, source FROM terms
            WHERE name_lower >= ? AND name_lower < ?
            ORDER BY CASE source WHEN 'tmt' THEN 0 WHEN 'vtm' THEN 1 ELSE 2 END, LENGTH(name) ASC
            LIMIT ?
            """,
            (q, q + "\uffff", limit * 2),
        )
        for r in cur.fetchall():
            _push(r)
        if mode == "prefix":
            return out

    # 2. FTS5 word-start match across name & generic ONLY (never manufacturer)
    if len(out) < limit:
        tokens = [t for t in re.findall(r"[a-z0-9\u0e00-\u0e7f]+", q) if len(t) >= 2]
        if tokens:
            fts_q = " ".join(f'{{name generic}} : "{t}"*' for t in tokens[:4])
            try:
                cur = conn.execute(
                    """
                    SELECT t.name, t.generic, t.manufacturer, t.source
                    FROM terms_fts f JOIN terms t ON t.id = f.rowid
                    WHERE terms_fts MATCH ?
                    ORDER BY CASE t.source WHEN 'tmt' THEN 0 WHEN 'vtm' THEN 1 ELSE 2 END, LENGTH(t.name) ASC
                    LIMIT ?
                    """,
                    (fts_q, limit * 2),
                )
                for r in cur.fetchall():
                    _push(r)
            except sqlite3.OperationalError:
                pass

    # 3. Bucketed fuzzy typo correction (same 2-char prefix or same first char + similar length)
    if len(out) < limit and len(q) >= 3:
        first_tok = q.split()[0]
        prefix2 = first_tok[:2]
        prefix1 = first_tok[:1]
        cur = conn.execute(
            """
            SELECT name, first_token, generic, manufacturer, source FROM terms
            WHERE (first_token >= ? AND first_token < ?)
               OR (first_token >= ? AND first_token < ? AND ABS(LENGTH(first_token) - ?) <= 2)
            LIMIT 1200
            """,
            (prefix2, prefix2 + "\uffff", prefix1, prefix1 + "\uffff", len(first_tok)),
        )
        scored: list[tuple[float, sqlite3.Row]] = []
        for r in cur.fetchall():
            if r["name"].lower() in seen:
                continue
            ft = r["first_token"]
            ratio = max(
                difflib.SequenceMatcher(None, first_tok, ft).ratio(),
                difflib.SequenceMatcher(None, q, r["name"].lower()[: len(q) + 4]).ratio(),
            )
            if ratio >= 0.72:
                scored.append((ratio, r))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        for _, r in scored:
            _push(r)

    return out


def suggest_rich(query: str, limit: int = 8) -> list[dict[str, str]]:
    """Return accurately ranked suggestions blending personal catalog and official THIS (TMT/TTMT)."""
    q = query.strip().lower()
    if not q:
        return []

    results: list[dict[str, str]] = []
    seen_lower: set[str] = set()

    def _add_catalog(item: str) -> None:
        key = item.lower()
        if key not in seen_lower and len(results) < limit:
            seen_lower.add(key)
            results.append({"name": item, "subtitle": "", "source": "catalog"})

    def _add_tmt(items: list[dict[str, str]]) -> None:
        for it in items:
            key = it["name"].lower()
            if key not in seen_lower and len(results) < limit:
                seen_lower.add(key)
                results.append(it)

    catalog = load_catalog()

    # Stage 1: Exact prefix matches — My List first, then official TMT/TTMT
    for item in catalog:
        if item.lower().startswith(q):
            _add_catalog(item)
    if len(results) < limit:
        _add_tmt(_query_tmt(q, limit - len(results), seen_lower, mode="prefix"))

    # Stage 2: Word-start matches (e.g. "para" inside "RAMOL PARACETAMOL", never "am" inside "CREAM")
    if len(results) < limit:
        for item in catalog:
            if _word_start_match(q, item.lower()):
                _add_catalog(item)

    # Stage 3: Fuzzy typo matches on My List (e.g. "ame" / "ameltz" -> "AMMELTZ", "oxynos" -> "OXYNOSE")
    if len(results) < limit and len(q) >= 3:
        scored: list[tuple[float, str]] = []
        for item in catalog:
            if item.lower() in seen_lower:
                continue
            low = item.lower()
            first_tok = low.split()[0] if low.split() else low
            ratio = max(
                difflib.SequenceMatcher(None, q, first_tok).ratio(),
                difflib.SequenceMatcher(None, q, first_tok[: len(q) + 2]).ratio(),
            )
            if ratio >= 0.68:
                scored.append((ratio, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        for _, item in scored[:2]:
            _add_catalog(item)

    # Stage 4: Remaining slots from official THIS (TMT/TTMT) FTS5 + fuzzy (local SQLite or Supabase)
    if len(results) < limit:
        remaining = limit - len(results)
        tmt_hits = _query_tmt(q, remaining, seen_lower, mode="all")
        if not tmt_hits and _tmt_conn() is None:
            try:
                from medstock import db
                tmt_hits = db.search_this_terminology(q, limit=remaining, exclude_lower=seen_lower)
            except Exception:
                tmt_hits = []
        _add_tmt(tmt_hits)

    return results


def suggest(query: str, limit: int = 8) -> list[str]:
    """Return plain suggestion strings (backward-compatible wrapper around suggest_rich)."""
    return [r["name"] for r in suggest_rich(query, limit=limit)]


def did_you_mean(query: str, limit: int = 4) -> list[str]:
    """Return high-confidence alternative medicine names when a search returns 0 results."""
    q_low = query.strip().lower()
    if len(q_low) < 3:
        return []
    return [
        item["name"]
        for item in suggest_rich(query, limit=limit + 2)
        if item["name"].lower() != q_low
    ][:limit]
