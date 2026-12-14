"""Build a fast local SQLite FTS5 autocomplete index from official TMT & TTMT datasets.

Reads:
  - ``data/reference/TMTRF*/TMTRF*_BONUS/Concept/TP*.xls``   (Modern brand products)
  - ``data/reference/TMTRF*/TMTRF*_BONUS/Concept/VTM*.xls``  (Modern generic substances)
  - ``data/reference/MasterTTMT*.xls``                       (Thai herbal medicines)

Writes:
  - ``data/cache/tmt_index.db`` (gitignored, ~3-5 MB, < 10 ms queries via SQLite FTS5)

Usage:
  python scripts/build_tmt_index.py
"""
from __future__ import annotations

import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import xlrd  # noqa: E402

from medstock import db  # noqa: E402
from medstock.config import CACHE_DIR, REFERENCE_DIR  # noqa: E402

INDEX_DB = CACHE_DIR / "tmt_index.db"

# Extract clean trade brand name and active ingredient from TMT FSN:
#   "TYLENOL (JANSSEN) (paracetamol 500 mg) tablet (TP)"
TP_FSN_RE = re.compile(r"^(.+?)\s*\(([^()]+)\)\s*\(([^()]+)\)")
VTM_SUFFIX_RE = re.compile(r"\s*\(VTM\)\s*$", re.I)
HOSPITAL_CODE_RE = re.compile(r"^[FM]\s*\d+", re.I)


def _find_first(pattern: str) -> Path | None:
    matches = sorted(REFERENCE_DIR.glob(pattern))
    return matches[-1] if matches else None


def _parse_tmt_tp(path: Path) -> list[tuple[str, str, str, str]]:
    """Return deduplicated (name, generic, manufacturer, source) tuples from TMT TP."""
    wb = xlrd.open_workbook(str(path))
    sh = wb.sheet_by_index(0)
    seen: dict[str, tuple[str, str, str, str]] = {}
    for i in range(1, sh.nrows):
        fsn = str(sh.cell_value(i, 1)).strip()
        mfr = str(sh.cell_value(i, 2)).strip()
        # Skip hospital-compounded formulas (e.g., "F 10666", "M 13756") to keep suggestions clean.
        if HOSPITAL_CODE_RE.match(mfr):
            continue
        m = TP_FSN_RE.match(fsn)
        if not m:
            continue
        brand = m.group(1).strip()
        generic = m.group(3).strip()
        if len(brand) < 2 or brand[0].isdigit():
            continue
        key = brand.lower()
        if key not in seen:
            seen[key] = (brand, generic, mfr, "tmt")
    return list(seen.values())


def _parse_tmt_vtm(path: Path) -> list[tuple[str, str, str, str]]:
    """Return deduplicated generic drug names from TMT VTM."""
    wb = xlrd.open_workbook(str(path))
    sh = wb.sheet_by_index(0)
    seen: dict[str, tuple[str, str, str, str]] = {}
    for i in range(1, sh.nrows):
        fsn = VTM_SUFFIX_RE.sub("", str(sh.cell_value(i, 1)).strip()).strip()
        if len(fsn) < 2:
            continue
        key = fsn.lower()
        if key not in seen:
            seen[key] = (fsn, "Generic (VTM)", "", "vtm")
    return list(seen.values())


def _parse_ttmt(path: Path) -> list[tuple[str, str, str, str]]:
    """Return deduplicated Thai herbal medicine entries from MasterTTMT."""
    wb = xlrd.open_workbook(str(path))
    sh = wb.sheet_by_index(0)
    seen: dict[str, tuple[str, str, str, str]] = {}
    for i in range(1, sh.nrows):
        active = str(sh.cell_value(i, 1)).strip()
        dosage = str(sh.cell_value(i, 3)).strip()
        trade = str(sh.cell_value(i, 7)).strip()
        mfr = str(sh.cell_value(i, 8)).strip()
        name = trade or active
        if len(name) < 2:
            continue
        subtitle = " · ".join(p for p in (active if trade and active != trade else "", dosage) if p)
        key = name.lower()
        if key not in seen:
            seen[key] = (name, subtitle, mfr, "herbal")
    return list(seen.values())


def build() -> None:
    """Parse official THIS (TMT/TTMT) datasets into local SQLite FTS5 and Supabase PostgreSQL."""
    t0 = time.perf_counter()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp_db = INDEX_DB.with_suffix(".tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    rows: list[tuple[str, str, str, str]] = []
    tp_path = _find_first("TMTRF*/TMTRF*_BONUS/Concept/TP*.xls")
    vtm_path = _find_first("TMTRF*/TMTRF*_BONUS/Concept/VTM*.xls")
    ttmt_path = _find_first("MasterTTMT*.xls")

    if tp_path:
        tp_rows = _parse_tmt_tp(tp_path)
        print(f"Loaded {len(tp_rows):,} TMT commercial brands from {tp_path.name}")
        rows.extend(tp_rows)
    if vtm_path:
        vtm_rows = _parse_tmt_vtm(vtm_path)
        print(f"Loaded {len(vtm_rows):,} TMT generic names from {vtm_path.name}")
        rows.extend(vtm_rows)
    if ttmt_path:
        ttmt_rows = _parse_ttmt(ttmt_path)
        print(f"Loaded {len(ttmt_rows):,} TTMT herbal names from {ttmt_path.name}")
        rows.extend(ttmt_rows)

    if not rows:
        print("No TMT or TTMT reference files found under data/reference/.")
        sys.exit(1)

    conn = sqlite3.connect(str(tmp_db))
    try:
        conn.executescript(
            """
            CREATE TABLE terms (
                id           INTEGER PRIMARY KEY,
                name         TEXT NOT NULL,
                name_lower   TEXT NOT NULL,
                first_token  TEXT NOT NULL,
                generic      TEXT NOT NULL DEFAULT '',
                manufacturer TEXT NOT NULL DEFAULT '',
                source       TEXT NOT NULL
            );
            CREATE INDEX idx_terms_name_lower  ON terms (name_lower);
            CREATE INDEX idx_terms_first_token ON terms (first_token);

            CREATE VIRTUAL TABLE terms_fts USING fts5(
                name, generic, manufacturer, content='terms', content_rowid='id'
            );
            """
        )
        prepared = [
            (
                name,
                name.lower(),
                re.split(r"[\s\-/]+", name.lower())[0],
                generic,
                mfr,
                source,
            )
            for name, generic, mfr, source in rows
        ]
        conn.executemany(
            """
            INSERT INTO terms (name, name_lower, first_token, generic, manufacturer, source)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            prepared,
        )
        conn.execute("INSERT INTO terms_fts(terms_fts) VALUES ('rebuild')")
        conn.commit()
    finally:
        conn.close()

    tmp_db.replace(INDEX_DB)
    size_mb = INDEX_DB.stat().st_size / (1024 * 1024)
    print(f"Built local {INDEX_DB} ({len(rows):,} total terms, {size_mb:.2f} MB) in {time.perf_counter() - t0:.2f}s.")

    if db.is_configured():
        t1 = time.perf_counter()
        n = db.replace_this_terminology(prepared)
        print(f"Uploaded {n:,} official THIS terms to Supabase table 'this_medicine_terminology' in {time.perf_counter() - t1:.2f}s.")


if __name__ == "__main__":
    build()
