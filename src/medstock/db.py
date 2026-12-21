"""PostgreSQL (Supabase) cache layer for daily-synced medicine listings and supplier health.

Provides atomic per-supplier replacement on successful sync and strict stale-data
clearing on failure so pharmacists never see outdated prices from a broken supplier.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import hashlib
import hmac
import secrets
import threading
from typing import Any

import psycopg
from psycopg.rows import dict_row

from medstock.config import DATABASE_URL, supplier_name as _supplier_name
from medstock.search_utils import build_search_tiers, classify_match, dedup_key, is_relevant

_SHARED_CONN: psycopg.Connection | None = None
_CONN_LOCK = threading.RLock()
_SCHEMA_INITIALIZED = False
_USERS_INITIALIZED = False

SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS supplier_listings (
    id            BIGSERIAL PRIMARY KEY,
    supplier_id   TEXT NOT NULL,
    supplier_name TEXT NOT NULL,
    query_term    TEXT NOT NULL,
    raw_item      TEXT NOT NULL,
    raw_text      TEXT NOT NULL,
    generic       TEXT NOT NULL DEFAULT '',
    brand         TEXT NOT NULL DEFAULT '',
    stock         TEXT NOT NULL DEFAULT 'Unknown',
    price         TEXT NOT NULL DEFAULT '-',
    price_num     DOUBLE PRECISION,
    unit          TEXT NOT NULL DEFAULT '-',
    expiry        TEXT NOT NULL DEFAULT '-',
    expiry_key    TEXT NOT NULL DEFAULT '9999-99-99',
    lot           TEXT NOT NULL DEFAULT '',
    promo         TEXT NOT NULL DEFAULT '-',
    image_url     TEXT NOT NULL DEFAULT '',
    product_url   TEXT NOT NULL DEFAULT '',
    synced_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE supplier_listings ADD COLUMN IF NOT EXISTS image_url TEXT NOT NULL DEFAULT '';
ALTER TABLE supplier_listings ADD COLUMN IF NOT EXISTS product_url TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_listings_supplier ON supplier_listings (supplier_id);
CREATE INDEX IF NOT EXISTS idx_listings_query    ON supplier_listings (LOWER(query_term));

CREATE TABLE IF NOT EXISTS supplier_sync_status (
    supplier_id   TEXT PRIMARY KEY,
    supplier_name TEXT NOT NULL,
    status        TEXT NOT NULL,
    message       TEXT NOT NULL DEFAULT '',
    item_count    INTEGER NOT NULL DEFAULT 0,
    synced_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS search_history (
    id            BIGSERIAL PRIMARY KEY,
    query         TEXT NOT NULL,
    item_count    INTEGER NOT NULL DEFAULT 0,
    timestamp     TEXT NOT NULL DEFAULT '',
    duration_ms   INTEGER NOT NULL DEFAULT 0,
    groups_json   JSONB NOT NULL DEFAULT '[]'::jsonb,
    warnings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    traces_json   JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS this_medicine_terminology (
    id           BIGSERIAL PRIMARY KEY,
    name         TEXT NOT NULL,
    name_lower   TEXT NOT NULL,
    first_token  TEXT NOT NULL,
    generic      TEXT NOT NULL DEFAULT '',
    manufacturer TEXT NOT NULL DEFAULT '',
    source       TEXT NOT NULL,
    published_by TEXT NOT NULL DEFAULT 'THIS'
);

COMMENT ON TABLE this_medicine_terminology IS
    'Official Thai Medicines Terminology (TMT) and Thai Traditional Medicine Terminology (TTMT) published by THIS (Thai Health Information Standards Development Center).';

CREATE INDEX IF NOT EXISTS idx_this_term_name_prefix ON this_medicine_terminology (name_lower text_pattern_ops);
CREATE INDEX IF NOT EXISTS idx_this_term_name_trgm   ON this_medicine_terminology USING gin (name_lower gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_this_term_tok_trgm    ON this_medicine_terminology USING gin (first_token gin_trgm_ops);

CREATE TABLE IF NOT EXISTS pharmacy_stock (
    id          BIGSERIAL PRIMARY KEY,
    sku         TEXT NOT NULL DEFAULT '',
    name        TEXT NOT NULL UNIQUE,
    location    TEXT NOT NULL DEFAULT '',
    qty         INTEGER NOT NULL DEFAULT 0,
    unit        TEXT NOT NULL DEFAULT '-',
    stock_min   INTEGER NOT NULL DEFAULT 0,
    stock_max   INTEGER NOT NULL DEFAULT 0,
    flagged     BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS app_users (
    id            BIGSERIAL PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE,
    display_name  TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('owner', 'staff')),
    password_hash TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


def is_configured() -> bool:
    """Return True when DATABASE_URL is set."""
    return bool(DATABASE_URL)


def _open_conn() -> psycopg.Connection:
    return psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        connect_timeout=5,
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=3,
        options="-c statement_timeout=15000",
    )


@contextmanager
def _connect():
    """Thread-safely reuse a persistent PostgreSQL connection with keepalive & timeout guards."""
    global _SHARED_CONN
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured.")
    with _CONN_LOCK:
        if _SHARED_CONN is None or _SHARED_CONN.closed or _SHARED_CONN.broken:
            _SHARED_CONN = _open_conn()
        try:
            yield _SHARED_CONN
        except psycopg.OperationalError:
            try:
                _SHARED_CONN.close()
            except Exception:
                pass
            _SHARED_CONN = None
            raise
        except Exception:
            try:
                _SHARED_CONN.rollback()
            except Exception:
                pass
            raise


def init_schema(force: bool = False) -> None:
    """Idempotently create tables and indexes in PostgreSQL (runs once per process unless forced)."""
    global _SCHEMA_INITIALIZED
    if _SCHEMA_INITIALIZED and not force:
        return
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
        conn.commit()
    _SCHEMA_INITIALIZED = True


def replace_supplier_listings(
    supplier_id: str,
    supplier_name: str,
    rows: list[dict[str, Any]],
) -> None:
    """Atomically replace all cached listings for ``supplier_id`` after a successful sync."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM supplier_listings WHERE supplier_id = %s", (supplier_id,))
            if rows:
                cur.executemany(
                    """
                    INSERT INTO supplier_listings (
                        supplier_id, supplier_name, query_term, raw_item, raw_text,
                        generic, stock, price, price_num, unit,
                        expiry, expiry_key, lot, promo, image_url, product_url, synced_at
                    ) VALUES (
                        %(supplier_id)s, %(supplier_name)s, %(query_term)s, %(raw_item)s, %(raw_text)s,
                        %(generic)s, %(stock)s, %(price)s, %(price_num)s, %(unit)s,
                        %(expiry)s, %(expiry_key)s, %(lot)s, %(promo)s, %(image_url)s, %(product_url)s, NOW()
                    )
                    """,
                    [
                        {
                            "supplier_id": supplier_id,
                            "supplier_name": supplier_name,
                            "query_term": r.get("query_term", ""),
                            "raw_item": r.get("raw_item", ""),
                            "raw_text": r.get("raw_text", ""),
                            "generic": r.get("generic", ""),
                            "stock": r.get("stock", "Unknown"),
                            "price": r.get("price", "-"),
                            "price_num": r.get("price_num"),
                            "unit": r.get("unit", "-"),
                            "expiry": r.get("expiry", "-"),
                            "expiry_key": r.get("expiry_key", "9999-99-99"),
                            "lot": r.get("lot", ""),
                            "promo": r.get("promo", "-"),
                            "image_url": r.get("image_url", ""),
                            "product_url": r.get("product_url", ""),
                        }
                        for r in rows
                    ],
                )
            cur.execute(
                """
                INSERT INTO supplier_sync_status (supplier_id, supplier_name, status, message, item_count, synced_at)
                VALUES (%s, %s, 'ok', '', %s, NOW())
                ON CONFLICT (supplier_id) DO UPDATE SET
                    supplier_name = EXCLUDED.supplier_name,
                    status        = EXCLUDED.status,
                    message       = EXCLUDED.message,
                    item_count    = EXCLUDED.item_count,
                    synced_at     = NOW()
                """,
                (supplier_id, supplier_name, len(rows)),
            )
        conn.commit()


def clear_supplier_on_failure(
    supplier_id: str,
    supplier_name: str,
    status: str,
    message: str,
) -> None:
    """Delete stale cached rows for a failed/expired supplier and record its error status."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM supplier_listings WHERE supplier_id = %s", (supplier_id,))
            cur.execute(
                """
                INSERT INTO supplier_sync_status (supplier_id, supplier_name, status, message, item_count, synced_at)
                VALUES (%s, %s, %s, %s, 0, NOW())
                ON CONFLICT (supplier_id) DO UPDATE SET
                    supplier_name = EXCLUDED.supplier_name,
                    status        = EXCLUDED.status,
                    message       = EXCLUDED.message,
                    item_count    = 0,
                    synced_at     = NOW()
                """,
                (supplier_id, supplier_name, status, message),
            )
        conn.commit()


def upsert_live_results(
    supplier_id: str,
    supplier_name: str,
    query_term: str,
    rows: list[dict[str, Any]],
) -> None:
    """Cache ad-hoc live search results for a single query_term without wiping other medicines."""
    if not rows:
        return
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM supplier_listings WHERE supplier_id = %s AND LOWER(query_term) = LOWER(%s)",
                (supplier_id, query_term),
            )
            cur.executemany(
                """
                INSERT INTO supplier_listings (
                    supplier_id, supplier_name, query_term, raw_item, raw_text,
                    generic, stock, price, price_num, unit,
                    expiry, expiry_key, lot, promo, image_url, product_url, synced_at
                ) VALUES (
                    %(supplier_id)s, %(supplier_name)s, %(query_term)s, %(raw_item)s, %(raw_text)s,
                    %(generic)s, %(stock)s, %(price)s, %(price_num)s, %(unit)s,
                    %(expiry)s, %(expiry_key)s, %(lot)s, %(promo)s, %(image_url)s, %(product_url)s, NOW()
                )
                """,
                [
                    {
                        "supplier_id": supplier_id,
                        "supplier_name": supplier_name,
                        "query_term": query_term,
                        "raw_item": r.get("raw_item", ""),
                        "raw_text": r.get("raw_text", ""),
                        "generic": r.get("generic", ""),
                        "stock": r.get("stock", "Unknown"),
                        "price": r.get("price", "-"),
                        "price_num": r.get("price_num"),
                        "unit": r.get("unit", "-"),
                        "expiry": r.get("expiry", "-"),
                        "expiry_key": r.get("expiry_key", "9999-99-99"),
                        "lot": r.get("lot", ""),
                        "promo": r.get("promo", "-"),
                        "image_url": r.get("image_url", ""),
                        "product_url": r.get("product_url", ""),
                    }
                    for r in rows
                ],
            )
        conn.commit()


def get_sync_statuses() -> dict[str, dict[str, Any]]:
    """Return latest per-supplier sync status keyed by ``supplier_id``."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM supplier_sync_status")
            rows = cur.fetchall()
    return {r["supplier_id"]: dict(r) for r in rows}


def _fmt_ts(ts: datetime | None) -> str | None:
    if not ts:
        return None
    local_ts = ts.astimezone()
    return local_ts.strftime("%d/%m %H:%M")


def search_cached(
    medicine_name: str,
    extended_search: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]:
    """Query daily-synced PostgreSQL listings instantly using the same deterministic rules."""
    tiers = build_search_tiers(medicine_name)
    if not tiers:
        return [], [], None

    # Use core stem + first token for broad SQL recall, then filter strictly in Python.
    core = tiers[-1]
    first_tok = tiers[0].split()[0].strip(".,;:")
    like_core = f"%{core}%"
    like_first = f"%{first_tok}%"

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT * FROM supplier_listings
                WHERE raw_item   ILIKE %s
                   OR raw_text   ILIKE %s
                   OR query_term ILIKE %s
                   OR raw_item   ILIKE %s
                ORDER BY price_num ASC NULLS LAST
                LIMIT 300
                """,
                (like_core, like_core, like_core, like_first),
            )
            db_rows = cur.fetchall()
            cur.execute("SELECT * FROM supplier_sync_status")
            statuses = cur.fetchall()

    rows: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str, str, str]] = set()
    latest_ts: datetime | None = None

    for r in db_rows:
        if not is_relevant(medicine_name, r["raw_item"], r["raw_text"]):
            continue
        key = dedup_key(r["supplier_id"], r)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        if r["synced_at"] and (latest_ts is None or r["synced_at"] > latest_ts):
            latest_ts = r["synced_at"]
        rows.append({
            "medicine": medicine_name,
            "supplier": _supplier_name(r["supplier_id"]) if r.get("supplier_id") else r["supplier_name"],
            "matched_query": r["query_term"] or core,
            "match_type": classify_match(medicine_name, r["raw_item"], r["raw_text"]),
            "raw_item": r["raw_item"],
            "generic": r["generic"],
            "stock": r["stock"],
            "price": r["price"],
            "price_num": r["price_num"],
            "unit": r["unit"],
            "expiry": r["expiry"],
            "expiry_key": r["expiry_key"],
            "lot": r["lot"],
            "promo": r["promo"],
            "eta": "-",
            "raw_text": r["raw_text"],
            "image_url": r.get("image_url", ""),
            "product_url": r.get("product_url", ""),
            "synced_at": _fmt_ts(r.get("synced_at")) or "",
            "source": "db",
        })

    if not extended_search:
        suppliers_with_exact = {
            row["supplier"] for row in rows if row.get("match_type") == "exact_match"
        }
        rows = [
            row for row in rows
            if row.get("match_type") == "exact_match" or row["supplier"] not in suppliers_with_exact
        ]

    warnings: list[dict[str, Any]] = []
    for st in statuses:
        if st["status"] != "ok":
            warnings.append({
                "sid": st["supplier_id"],
                "supplier": f"{st['supplier_name']} ({medicine_name})",
                "status": "AUTH_EXPIRED" if st["status"] == "expired" else "ERROR",
                "message": st["message"] or "Unavailable in today's sync.",
            })
        elif st["synced_at"] and (latest_ts is None or st["synced_at"] > latest_ts):
            latest_ts = st["synced_at"]

    return rows, warnings, _fmt_ts(latest_ts)


def _row_to_history(r: dict[str, Any]) -> dict[str, Any]:
    raw_ts = (r.get("timestamp") or "").strip()
    created = r.get("created_at")
    # Upgrade legacy HH:MM:SS timestamps to "dd/mm HH:MM" using created_at when available.
    if created and ("/" not in raw_ts):
        try:
            raw_ts = created.astimezone().strftime("%d/%m %H:%M")
        except Exception:
            pass
    return {
        "id": r["id"],
        "query": r["query"],
        "count": r["item_count"],
        "timestamp": raw_ts,
        "duration_ms": r["duration_ms"],
        "groups": r["groups_json"] or [],
        "warnings": r["warnings_json"] or [],
        "traces": r["traces_json"] or [],
    }


def load_history(limit: int = 12) -> list[dict[str, Any]]:
    """Return the most recent ``limit`` search history entries from PostgreSQL."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM search_history ORDER BY id DESC LIMIT %s",
                (limit,),
            )
            return [_row_to_history(r) for r in cur.fetchall()]


def add_history_entry(entry: dict[str, Any], limit: int = 12) -> list[dict[str, Any]]:
    """Insert a search history entry into PostgreSQL and prune older entries beyond ``limit``."""
    from psycopg.types.json import Jsonb

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO search_history (
                    query, item_count, timestamp, duration_ms,
                    groups_json, warnings_json, traces_json
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    entry["query"],
                    entry.get("count", 0),
                    entry.get("timestamp", ""),
                    entry.get("duration_ms", 0),
                    Jsonb(entry.get("groups", [])),
                    Jsonb(entry.get("warnings", [])),
                    Jsonb(entry.get("traces", [])),
                ),
            )
            cur.execute(
                """
                DELETE FROM search_history
                WHERE id NOT IN (
                    SELECT id FROM search_history ORDER BY id DESC LIMIT %s
                )
                """,
                (limit,),
            )
            cur.execute("SELECT * FROM search_history ORDER BY id DESC LIMIT %s", (limit,))
            rows = [_row_to_history(r) for r in cur.fetchall()]
        conn.commit()
    return rows


def delete_history_entry(entry_id: int, limit: int = 12) -> list[dict[str, Any]]:
    """Delete a single search history entry by primary key and return the updated list."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM search_history WHERE id = %s", (entry_id,))
            cur.execute("SELECT * FROM search_history ORDER BY id DESC LIMIT %s", (limit,))
            rows = [_row_to_history(r) for r in cur.fetchall()]
        conn.commit()
    return rows


def clear_history_entries() -> None:
    """Delete all search history entries from PostgreSQL."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM search_history")
        conn.commit()


def replace_this_terminology(rows: list[tuple[str, str, str, str, str, str]]) -> int:
    """Atomically replace ``this_medicine_terminology`` using fast PostgreSQL COPY."""
    init_schema()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE this_medicine_terminology RESTART IDENTITY")
            with cur.copy(
                "COPY this_medicine_terminology (name, name_lower, first_token, generic, manufacturer, source) FROM STDIN"
            ) as copy:
                for row in rows:
                    copy.write_row(row)
        conn.commit()
    return len(rows)


def search_this_terminology(
    query: str,
    limit: int = 8,
    exclude_lower: set[str] | None = None,
) -> list[dict[str, str]]:
    """Query official THIS (TMT/TTMT) terminology in PostgreSQL with prefix + pg_trgm typo matching."""
    q = query.strip().lower()
    if len(q) < 2 or not is_configured():
        return []
    seen = set(exclude_lower or set())
    out: list[dict[str, str]] = []
    first_tok = q.split()[0]

    def _push(r: dict[str, Any]) -> None:
        key = r["name"].lower()
        if key in seen or len(out) >= limit:
            return
        seen.add(key)
        parts = [p for p in (r["generic"], r["manufacturer"]) if p and p != "Generic (VTM)"]
        subtitle = " · ".join(parts[:2]) if parts else (r["generic"] or "")
        out.append({"name": r["name"], "subtitle": subtitle, "source": r["source"]})

    with _connect() as conn:
        with conn.cursor() as cur:
            # 1. Fast B-tree prefix match
            cur.execute(
                """
                SELECT name, generic, manufacturer, source FROM this_medicine_terminology
                WHERE name_lower LIKE %s
                ORDER BY CASE source WHEN 'tmt' THEN 0 WHEN 'vtm' THEN 1 ELSE 2 END, LENGTH(name) ASC
                LIMIT %s
                """,
                (f"{q}%", limit * 2),
            )
            for r in cur.fetchall():
                _push(r)

            # 2. Substring + pg_trgm fuzzy typo match when prefix didn't fill the dropdown
            if len(out) < limit and len(q) >= 3:
                cur.execute(
                    """
                    SELECT name, generic, manufacturer, source,
                           GREATEST(similarity(first_token, %s), similarity(name_lower, %s)) AS sim
                    FROM this_medicine_terminology
                    WHERE first_token %% %s OR name_lower %% %s OR name_lower ILIKE %s
                    ORDER BY sim DESC, LENGTH(name) ASC
                    LIMIT %s
                    """,
                    (first_tok, q, first_tok, q, f"%{q}%", limit * 2),
                )
                for r in cur.fetchall():
                    _push(r)
    return out


# ── Pharmacy Stock Management (Supabase) ─────────────────────────────────────

def list_stock() -> list[dict[str, Any]]:
    """Return all pharmacy stock items ordered by flagged / out / low status first."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, sku, name, location, qty, unit, stock_min, stock_max, flagged, updated_at
                FROM pharmacy_stock
                ORDER BY flagged DESC, (qty <= 0) DESC, (qty <= stock_min) DESC, name ASC
                """
            )
            return [dict(r) for r in cur.fetchall()]


def import_stock_items(items: list[dict[str, Any]], replace_all: bool = False) -> int:
    """Upsert stock records (e.g. from StockBal_MinMax.xlsx) into Supabase."""
    if not items:
        return 0
    with _connect() as conn:
        with conn.cursor() as cur:
            if replace_all:
                cur.execute("TRUNCATE TABLE pharmacy_stock RESTART IDENTITY")
            cur.executemany(
                """
                INSERT INTO pharmacy_stock (sku, name, location, qty, unit, stock_min, stock_max, updated_at)
                VALUES (%(sku)s, %(name)s, %(location)s, %(qty)s, %(unit)s, %(stock_min)s, %(stock_max)s, NOW())
                ON CONFLICT (name) DO UPDATE SET
                    sku        = EXCLUDED.sku,
                    location   = EXCLUDED.location,
                    qty        = EXCLUDED.qty,
                    unit       = EXCLUDED.unit,
                    stock_min  = EXCLUDED.stock_min,
                    stock_max  = EXCLUDED.stock_max,
                    updated_at = NOW()
                """,
                items,
            )
        conn.commit()
    return len(items)


def add_stock_item(sku: str, name: str, location: str, qty: int, unit: str, stock_min: int, stock_max: int) -> None:
    """Insert or update a single pharmacy stock item."""
    import_stock_items([{
        "sku": sku.strip(),
        "name": name.strip(),
        "location": location.strip(),
        "qty": max(0, qty),
        "unit": unit.strip() or "-",
        "stock_min": max(0, stock_min),
        "stock_max": max(0, stock_max),
    }])


def update_stock_item(
    item_id: int,
    qty: int | None = None,
    stock_min: int | None = None,
    stock_max: int | None = None,
    flagged: bool | None = None,
) -> None:
    """Update quantity, thresholds, or reorder flag on a stock item."""
    sets, params = [], []
    if qty is not None:
        sets.append("qty = %s")
        params.append(max(0, qty))
    if stock_min is not None:
        sets.append("stock_min = %s")
        params.append(max(0, stock_min))
    if stock_max is not None:
        sets.append("stock_max = %s")
        params.append(max(0, stock_max))
    if flagged is not None:
        sets.append("flagged = %s")
        params.append(bool(flagged))
    if not sets:
        return
    sets.append("updated_at = NOW()")
    params.append(item_id)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(f"UPDATE pharmacy_stock SET {', '.join(sets)} WHERE id = %s", params)
        conn.commit()


def delete_stock_item(item_id: int) -> None:
    """Remove a stock item by primary key."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM pharmacy_stock WHERE id = %s", (item_id,))
        conn.commit()


# ── Staff / Owner Role-Based Auth (Supabase Postgres) ────────────────────────

def _hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1)
    return f"{salt}${dk.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    if "$" not in stored:
        return False
    salt, expected = stored.split("$", 1)
    actual = _hash_password(password, salt=salt).split("$", 1)[1]
    return hmac.compare_digest(actual, expected)


def ensure_default_users(owner_pw: str = "owner1234", staff_pw: str = "staff1234") -> None:
    """Seed initial Owner and Staff accounts if ``app_users`` is empty (checked once per process)."""
    global _USERS_INITIALIZED
    if _USERS_INITIALIZED:
        return
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM app_users")
            if cur.fetchone()["n"] > 0:
                _USERS_INITIALIZED = True
                return
            cur.executemany(
                """
                INSERT INTO app_users (username, display_name, role, password_hash)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (username) DO NOTHING
                """,
                [
                    ("owner", "Owner / Pharmacist", "owner", _hash_password(owner_pw)),
                    ("staff", "Pharmacy Staff", "staff", _hash_password(staff_pw)),
                ],
            )
        conn.commit()
    _USERS_INITIALIZED = True


def authenticate_user(username: str, password: str) -> dict[str, Any] | None:
    """Verify credentials against ``app_users`` and return user profile or None."""
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, username, display_name, role, password_hash FROM app_users WHERE LOWER(username) = LOWER(%s)",
                (username.strip(),),
            )
            row = cur.fetchone()
    if not row or not _verify_password(password, row["password_hash"]):
        return None
    return {"id": row["id"], "username": row["username"], "display_name": row["display_name"], "role": row["role"]}

