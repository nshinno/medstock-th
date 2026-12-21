"""FastAPI application serving the local MedStock comparator and Ollama Q&A interface.

Start locally via: ``fastapi dev src/medstock/web/app.py``.
"""
import asyncio
import hashlib
import hmac
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

# Ensure the package source directory is importable when launched directly via FastAPI CLI.
SRC_DIR = str(Path(__file__).resolve().parents[2])
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from playwright.async_api import async_playwright

from medstock import catalog, collector, db, llm, voice
from medstock.config import (
    AUTH_DIR,
    CACHE_DIR,
    DATABASE_URL,
    OLLAMA_MODEL,
    OLLAMA_URL,
    SUPPLIERS,
    login_file,
    supplier_id,
    supplier_name,
    supplier_product_fallback_url,
    supplier_schedule,
)
from medstock.parsing import (
    classify_expiry,
    extract_dosage_form,
    parse_listing,
    parse_price_tiers,
)
from medstock.search_utils import classify_match, dedup_key
from medstock.suppliers import ADAPTERS
from medstock.web.i18n import STOCK_KEYS, TRANSLATIONS, get_t, localize_form, localize_unit

WEB_DIR = Path(__file__).parent
app = FastAPI(title="MedStock")
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))

# Ephemeral in-memory snapshot; local fallback history lives in data/cache/history.json (gitignored).
HISTORY_FILE = CACHE_DIR / "history.json"
SNAPSHOT: dict = {
    "query": None,
    "rows": [],
    "groups": [],
    "warnings": [],
    "traces": [],
    "duration_ms": 0,
    "timestamp": None,
}


APP_SECRET = os.getenv("APP_SECRET") or hashlib.sha256((DATABASE_URL or "medstock-local").encode()).hexdigest()
SESSION_COOKIE = "medstock_session"


def _sign_session(user: dict) -> str:
    payload = f"{user['username']}|{user['role']}|{user['display_name']}"
    sig = hmac.new(APP_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()[:24]
    return f"{payload}|{sig}"


def _get_current_user(request: Request) -> dict:
    """Resolve authenticated user from signed cookie; defaults to Owner in local desktop mode."""
    raw = request.cookies.get(SESSION_COOKIE, "")
    if raw and raw.count("|") == 3:
        username, role, display_name, sig = raw.split("|", 3)
        payload = f"{username}|{role}|{display_name}"
        expected = hmac.new(APP_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()[:24]
        if hmac.compare_digest(sig, expected) and role in ("owner", "staff"):
            return {"username": username, "role": role, "display_name": display_name}
    return {"username": "owner", "role": "owner", "display_name": "Owner / Pharmacist"}


def _is_owner(request: Request) -> bool:
    return _get_current_user(request)["role"] == "owner"


def _load_stock_view(lang: str) -> list[dict]:
    """Return pharmacy stock items from Supabase (seeding from Excel if empty) or local Excel."""
    items: list[dict] = []
    if db.is_configured():
        try:
            db.init_schema()
            db.ensure_default_users()
            items = db.list_stock()
            if not items:
                excel_rows = catalog.load_stock_records()
                if excel_rows:
                    db.import_stock_items(excel_rows)
                    items = db.list_stock()
        except Exception as e:
            print(f"[db] stock load failed: {e}")
    if not items:
        items = [
            {"id": idx + 1, "flagged": False, **r}
            for idx, r in enumerate(catalog.load_stock_records())
        ]
    out = []
    for r in items:
        qty = int(r.get("qty", 0) or 0)
        s_min = int(r.get("stock_min", 0) or 0)
        s_max = int(r.get("stock_max", 0) or 0)
        need = max(0, s_max - qty) if s_max > 0 else 0
        status = "out" if qty <= 0 else ("low" if s_min > 0 and qty <= s_min else "ok")
        out.append({
            "id": r.get("id"),
            "sku": r.get("sku", ""),
            "name": r.get("name", ""),
            "location": r.get("location", ""),
            "qty": qty,
            "unit": localize_unit(r.get("unit", "-"), lang),
            "stock_min": s_min,
            "stock_max": s_max,
            "need": need,
            "flagged": bool(r.get("flagged", False)),
            "status": status,
        })
    return out


def _localize_groups(groups: list[dict], lang: str, t: dict[str, str], can_see_price: bool = True) -> list[dict]:
    """Attach language-specific unit, dosage form, expiry cue, and role-gated price labels."""
    localized = []
    for g in groups:
        loc_rows = []
        for r in g.get("rows", []):
            raw_item = r.get("raw_item", "")
            raw_text = r.get("raw_text") or raw_item
            unit_raw = r.get("unit", "-")
            # Re-evaluate dosage form from live heuristics so newly added categories (e.g. Solution) apply to cached rows too.
            form_key = extract_dosage_form(f"{raw_item} {unit_raw}")
            exp_state = classify_expiry(r.get("expiry_key", ""))
            exp_badge = {
                "expired": t["exp_expired"],
                "critical": t["exp_6m"],
                "warn": t["exp_1y"],
            }.get(exp_state, "")
            raw_tiers = r.get("price_tiers") or parse_price_tiers(raw_text)
            loc_tiers = []
            if can_see_price and raw_tiers:
                base_unit_label = localize_unit(raw_tiers[0]["unit"], lang)
                for tier in raw_tiers:
                    u_lbl = localize_unit(tier["unit"], lang)
                    vol = int(tier.get("volume") or 1)
                    min_qty = int(tier.get("min_qty") or 1)
                    label = u_lbl
                    if vol > 1:
                        label = f"{u_lbl} (x{vol})"
                    if min_qty > 1:
                        label = f"{label} · ≥{min_qty}"
                    per_base = f"{tier['price_num'] / vol:,.2f} ฿/{base_unit_label}" if vol > 1 else ""
                    loc_tiers.append({
                        "unit": tier["unit"],
                        "unit_display": u_lbl,
                        "label": label,
                        "price": tier["price"],
                        "price_num": tier["price_num"],
                        "volume": vol,
                        "min_qty": min_qty,
                        "per_base": per_base,
                    })
            sup_clean = _nice(supplier_id(r.get("supplier", ""))) if r.get("supplier") else ""
            sup_sid = supplier_id(sup_clean)
            sched = supplier_schedule(sup_sid, lang)
            raw_url = str(r.get("product_url") or "").strip()
            safe_url = raw_url if raw_url.startswith(("http://", "https://")) else supplier_product_fallback_url(
                sup_sid, raw_item or g["medicine"]
            )
            loc_rows.append({
                **r,
                "supplier": sup_clean or r.get("supplier", ""),
                "product_url": safe_url,
                "price": r.get("price", "-") if can_see_price else t["price_restricted"],
                "price_num": r.get("price_num") if can_see_price else None,
                "price_tiers": loc_tiers,
                "raw_text": raw_text if can_see_price else raw_item,
                "dosage_form": form_key,
                "form_display": localize_form(form_key, lang),
                "unit_display": localize_unit(unit_raw, lang),
                "stock_label": t[STOCK_KEYS.get(r.get("stock", "Unknown"), "stock_unknown")],
                "expiry_state": exp_state,
                "expiry_badge": exp_badge,
                "supplier_order_before": sched["order_before"],
                "supplier_arrived": sched["arrived"],
            })
        localized.append({
            "medicine": g["medicine"],
            "did_you_mean": [] if loc_rows else catalog.did_you_mean(g["medicine"]),
            "rows": loc_rows,
        })
    return localized


def _load_history() -> list[dict]:
    if db.is_configured():
        try:
            db.init_schema()
            return db.load_history(limit=12)
        except Exception:
            pass
    try:
        return json.loads(HISTORY_FILE.read_text(encoding="utf-8")) if HISTORY_FILE.exists() else []
    except Exception:
        return []


def _save_history() -> None:
    if db.is_configured():
        return
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(HISTORY, ensure_ascii=False, indent=2), encoding="utf-8")


HISTORY: list[dict] = _load_history()
CHAT_HISTORY: list[dict[str, str]] = []
# Tracks live runtime health per supplier_id ('ok' | 'expired' | 'error') from recent searches.
SUPPLIER_STATE: dict[str, str] = {}
# Holds active manual Playwright login windows opened from the UI keyed by supplier_id.
LOGIN_SESSIONS: dict[str, dict] = {}

AUTH_EXPIRED_MESSAGE = (
    "Your login session has expired. Click Sign in again to reconnect."
)


def _find_supplier(sid: str) -> tuple[str, str] | None:
    """Resolve a snake_case supplier_id back to its (display_name, login_url) tuple."""
    for name, url in SUPPLIERS.items():
        if supplier_id(name) == sid:
            return name, url
    return None


async def _close_login_session(sid: str) -> None:
    """Safely close and clean up an active manual login browser session."""
    sess = LOGIN_SESSIONS.pop(sid, None)
    if not sess:
        return

    async def _shutdown() -> None:
        try:
            await sess["browser"].close()
        except Exception:
            pass
        try:
            await sess["pw"].stop()
        except Exception:
            pass

    await collector.run_on_playwright_loop(_shutdown())


def _nice(sid: str) -> str:
    """Resolve a snake_case supplier identifier to its canonical SUPPLIERS display label."""
    return supplier_name(sid)


def _supplier_statuses(lang: str = "en") -> list[dict]:
    """Report authentication, live runtime health, and delivery timetable for each supplier."""
    statuses = []
    for name in SUPPLIERS:
        sid = supplier_id(name)
        has_auth = login_file(name).exists()
        if sid in LOGIN_SESSIONS:
            state = "signing_in"
        elif not has_auth:
            state = "no_auth"
        else:
            state = SUPPLIER_STATE.get(sid, "ok")
        sched = supplier_schedule(sid, lang)
        statuses.append({
            "id": sid,
            "name": name,
            "url": supplier_product_fallback_url(sid),
            "logged_in": has_auth and state == "ok",
            "state": state,
            "order_before": sched["order_before"],
            "arrived": sched["arrived"],
            "cutoff_state": sched["cutoff_state"],
            "cutoff_label": sched["cutoff_label"],
        })
    return statuses


async def _collect(
    medicine_name: str,
    extended_search: bool = False,
) -> tuple[list[dict], list[dict], list[dict]]:
    """Invoke the Playwright collector with tiered fallback, dedup, and match classification."""
    rows, warnings, traces = [], [], []
    ids = collector.configured_suppliers()
    if not ids:
        msg = "No supplier logins saved yet. Run scripts/login_setup.py first."
        warnings.append({"supplier": "All suppliers", "status": collector.NOT_SET_UP, "message": msg})
        traces.append({
            "tool": "collector.search", "target": f"{medicine_name} · all", "status": collector.NOT_SET_UP,
            "summary": "0 logins configured", "raw": "No .auth/*.json session files found.",
        })
        return rows, warnings, traces

    seen_keys: set[tuple[str, str, str, str, str]] = set()
    for r in await collector.search_all(medicine_name, ids, extended_search=extended_search):
        label = _nice(r.supplier)
        target = f"{medicine_name} · {label}"
        if r.status == collector.OK:
            SUPPLIER_STATE[r.supplier] = "ok"
            pairs = r.matched_items or [(raw, medicine_name) for raw in r.items]
            added = 0
            for raw, matched_q in pairs:
                parsed = parse_listing(raw)
                key = dedup_key(r.supplier, parsed)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                rows.append({
                    "medicine": medicine_name,
                    "supplier": label,
                    "matched_query": matched_q,
                    "match_type": classify_match(medicine_name, parsed["raw_item"], raw),
                    **parsed,
                })
                added += 1
            if added == 0:
                warnings.append({
                    "supplier": f"{label} ({medicine_name})", "status": "NO_RESULTS",
                    "message": "No listings matched this medicine name.",
                })
            tiers_note = " -> ".join(r.tried_queries) if r.tried_queries else medicine_name
            traces.append({
                "tool": "collector.search", "target": target, "status": r.status,
                "summary": f"{added} listing(s) · {tiers_note}",
                "raw": "\n---\n".join(r.items) if r.items else "(empty result set)",
            })
        else:
            SUPPLIER_STATE[r.supplier] = "expired" if r.status == collector.AUTH_EXPIRED else "error"
            msg = AUTH_EXPIRED_MESSAGE if r.status == collector.AUTH_EXPIRED else r.message
            warnings.append({"sid": r.supplier, "supplier": f"{label} ({medicine_name})", "status": r.status, "message": msg})
            traces.append({
                "tool": "collector.search", "target": target, "status": r.status,
                "summary": r.status.lower().replace("_", " "), "raw": msg,
            })

    # When Extended search is OFF, hide variant rows per supplier whenever that supplier has exact matches.
    if not extended_search:
        suppliers_with_exact = {
            row["supplier"] for row in rows if row.get("match_type") == "exact_match"
        }
        rows = [
            row for row in rows
            if row.get("match_type") == "exact_match" or row["supplier"] not in suppliers_with_exact
        ]
    return rows, warnings, traces


async def _model_state() -> tuple[list[str], str]:
    """Retrieve available Ollama models and resolve the active default selection."""
    models = await llm.list_models()
    default = OLLAMA_MODEL if OLLAMA_MODEL in models else (models[0] if models else OLLAMA_MODEL)
    return models, default


@app.get("/lang/{lang}")
def set_language(lang: str, next: str = "/"):
    """Persist the user's preferred UI language ('en' or 'th') in a cookie and reload."""
    chosen = lang if lang in TRANSLATIONS else "en"
    target = next if next.startswith("/") else "/"
    res = RedirectResponse(target, status_code=303)
    res.set_cookie("lang", chosen, max_age=60 * 60 * 24 * 365, samesite="lax")
    return res


def _render_results(request: Request) -> HTMLResponse:
    """Render the active SNAPSHOT into partials/results.html with role-gated prices & OOB updates."""
    lang, t = get_t(request)
    user = _get_current_user(request)
    can_see_price = user["role"] == "owner"
    return templates.TemplateResponse(request, "partials/results.html", {
        "lang": lang,
        "t": t,
        "user": user,
        "can_see_price": can_see_price,
        "suppliers": _supplier_statuses(lang),
        "groups": _localize_groups(SNAPSHOT["groups"], lang, t, can_see_price=can_see_price),
        "rows": SNAPSHOT["rows"],
        "warnings": SNAPSHOT["warnings"],
        "traces": SNAPSHOT["traces"],
        "duration_ms": SNAPSHOT["duration_ms"],
        "timestamp": SNAPSHOT["timestamp"],
        "history": HISTORY,
        "snapshot": SNAPSHOT,
    })


def _render_stock(request: Request) -> HTMLResponse:
    """Render the refreshed Pharmacy Stock table partial for the current user."""
    lang, t = get_t(request)
    user = _get_current_user(request)
    return templates.TemplateResponse(request, "partials/stock.html", {
        "stock_items": _load_stock_view(lang),
        "t": t,
        "user": user,
        "can_see_price": user["role"] == "owner",
    })


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Render the primary 3-pane workspace shell, preserving any active search table."""
    lang, t = get_t(request)
    user = _get_current_user(request)
    can_see_price = user["role"] == "owner"
    models, default_model = await _model_state()
    groups = _localize_groups(SNAPSHOT["groups"], lang, t, can_see_price=can_see_price) if SNAPSHOT["groups"] else []
    stock_items = _load_stock_view(lang)
    return templates.TemplateResponse(request, "index.html", {
        "lang": lang,
        "t": t,
        "user": user,
        "can_see_price": can_see_price,
        "stock_items": stock_items,
        "suppliers": _supplier_statuses(lang),
        "history": HISTORY,
        "snapshot": SNAPSHOT,
        "groups": groups,
        "warnings": SNAPSHOT["warnings"],
        "traces": SNAPSHOT["traces"],
        "duration_ms": SNAPSHOT["duration_ms"],
        "timestamp": SNAPSHOT["timestamp"],
        "blocked_words": collector.BLOCKED_WORDS,
        "adapter_count": len(ADAPTERS),
        "db_enabled": db.is_configured(),
        "ollama_models": models,
        "default_model": default_model,
        "ollama_online": bool(models),
        "ollama_url": OLLAMA_URL,
    })


@app.post("/api/search", response_class=HTMLResponse)
async def search(
    request: Request,
    medicine_name: list[str] = Form(...),
    extended_search: bool = Form(False),
    live: bool = Form(False),
):
    """Execute instant DB-cached search (with cache-on-miss) or on-demand live Playwright check."""
    names = [name.strip() for name in medicine_name if name.strip()]
    t0 = time.perf_counter()
    rows, warnings, traces, groups = [], [], [], []
    use_db = db.is_configured() and not live

    for name in names:
        r_rows, r_warn, r_traces = [], [], []
        if use_db:
            try:
                db_rows, db_warn, synced_ts = db.search_cached(name, extended_search=extended_search)
                if db_rows:
                    r_rows = db_rows
                    r_warn = db_warn
                    by_sup: dict[str, list[dict]] = {}
                    for row in db_rows:
                        by_sup.setdefault(row["supplier"], []).append(row)
                    r_traces = [
                        {
                            "tool": "db.search_cached",
                            "target": f"{name} · {sup_name}",
                            "status": collector.OK,
                            "summary": f"{len(sup_rows)} cached listing(s) · synced {synced_ts or 'today'}",
                            "raw": "\n---\n".join(r.get("raw_text") or r["raw_item"] for r in sup_rows),
                        }
                        for sup_name, sup_rows in sorted(by_sup.items())
                    ]
            except Exception as e:
                print(f"[db] search_cached failed ({type(e).__name__}: {e}); falling back to live search.")
                r_rows = []

        # Live mode or cache-on-miss: run Playwright collector and cache fresh hits in Supabase.
        if not r_rows:
            r_rows, r_warn, r_traces = await _collect(name, extended_search=extended_search)
            if db.is_configured() and r_rows:
                by_supplier: dict[str, list[dict]] = {}
                for row in r_rows:
                    by_supplier.setdefault(row["supplier"], []).append(row)
                for sup_name, sup_rows in by_supplier.items():
                    try:
                        db.upsert_live_results(supplier_id(sup_name), sup_name, name, sup_rows)
                    except Exception:
                        pass

        rows.extend(r_rows)
        warnings.extend(r_warn)
        traces.extend(r_traces)
        groups.append({"medicine": name, "rows": r_rows})

    duration_ms = int((time.perf_counter() - t0) * 1000)
    ts = datetime.now().strftime("%d/%m %H:%M")
    label = ", ".join(names)

    SNAPSHOT.update(
        query=label, rows=rows, groups=groups, warnings=warnings,
        traces=traces, duration_ms=duration_ms, timestamp=ts,
    )
    entry = {
        "query": label,
        "count": len(rows),
        "timestamp": ts,
        "duration_ms": duration_ms,
        "groups": groups,
        "warnings": warnings,
        "traces": traces,
    }
    if db.is_configured():
        try:
            HISTORY[:] = db.add_history_entry(entry, limit=12)
        except Exception:
            HISTORY.insert(0, entry)
            del HISTORY[12:]
    else:
        HISTORY.insert(0, entry)
        del HISTORY[12:]
        _save_history()

    return _render_results(request)


@app.get("/api/history/{index}", response_class=HTMLResponse)
def load_history_item(request: Request, index: int):
    """Restore a saved session history entry directly into the comparison table."""
    if 0 <= index < len(HISTORY):
        entry = HISTORY[index]
        groups = entry.get("groups", [])
        rows = [r for g in groups for r in g.get("rows", [])]
        SNAPSHOT.update(
            query=entry["query"],
            rows=rows,
            groups=groups,
            warnings=entry.get("warnings", []),
            traces=entry.get("traces", []),
            duration_ms=entry.get("duration_ms", 0),
            timestamp=entry.get("timestamp"),
        )
        return _render_results(request)
    return HTMLResponse("")


@app.get("/api/suggest")
def suggest_medicines(q: str = ""):
    """Return fast autocomplete and typo-corrected medicine suggestions from catalog + TMT/TTMT."""
    items = catalog.suggest_rich(q)
    return {"items": items, "suggestions": [i["name"] for i in items]}


@app.post("/api/session/new", response_class=HTMLResponse)
def new_session(request: Request):
    """Reset the active search snapshot for a fresh session while keeping saved history."""
    _, t = get_t(request)
    SNAPSHOT.update(
        query=None, rows=[], groups=[], warnings=[], traces=[],
        duration_ms=0, timestamp=None,
    )
    return templates.TemplateResponse(request, "partials/empty_results.html", {
        "t": t,
        "history": HISTORY,
        "snapshot": SNAPSHOT,
    })


@app.delete("/api/history", response_class=HTMLResponse)
def clear_history(request: Request):
    """Clear all entries from session history."""
    _, t = get_t(request)
    if db.is_configured():
        try:
            db.clear_history_entries()
        except Exception:
            pass
    HISTORY.clear()
    _save_history()
    return templates.TemplateResponse(request, "partials/history.html", {
        "history": HISTORY, "snapshot": SNAPSHOT, "t": t,
    })


@app.delete("/api/history/{index}", response_class=HTMLResponse)
def delete_history_item(request: Request, index: int):
    """Remove a single session history entry by zero-based index."""
    _, t = get_t(request)
    if 0 <= index < len(HISTORY):
        removed = HISTORY.pop(index)
        if db.is_configured() and removed.get("id") is not None:
            try:
                HISTORY[:] = db.delete_history_entry(removed["id"], limit=12)
            except Exception:
                pass
        else:
            _save_history()
    return templates.TemplateResponse(request, "partials/history.html", {
        "history": HISTORY, "snapshot": SNAPSHOT, "t": t,
    })


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    """Render the dedicated Owner / Staff sign-in page."""
    lang, t = get_t(request)
    return templates.TemplateResponse(request, "login.html", {"lang": lang, "t": t})


@app.post("/api/auth/logout")
def auth_logout():
    """Clear the signed session cookie and redirect to the login page."""
    res = RedirectResponse("/login", status_code=303)
    res.delete_cookie(SESSION_COOKIE)
    return res


@app.post("/api/auth/login")
def auth_login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    remember: bool = Form(False),
):
    """Authenticate Owner or Staff against Supabase app_users and set signed HttpOnly cookie."""
    _, t = get_t(request)
    user = None
    if db.is_configured():
        try:
            db.init_schema()
            db.ensure_default_users()
            user = db.authenticate_user(username, password)
        except Exception:
            user = None
    else:
        if username.strip().lower() == "owner" and password == "owner1234":
            user = {"username": "owner", "display_name": "Owner / Pharmacist", "role": "owner"}
        elif username.strip().lower() == "staff" and password == "staff1234":
            user = {"username": "staff", "display_name": "Pharmacy Staff", "role": "staff"}
    if not user:
        return JSONResponse({"ok": False, "error": t["invalid_login"]}, status_code=401)
    res = JSONResponse({"ok": True, "user": user})
    cookie_kwargs = {"httponly": True, "samesite": "lax"}
    if remember:
        cookie_kwargs["max_age"] = 60 * 60 * 24 * 30
    res.set_cookie(SESSION_COOKIE, _sign_session(user), **cookie_kwargs)
    return res


@app.post("/api/stock/add", response_class=HTMLResponse)
def stock_add(
    request: Request,
    name: str = Form(...),
    sku: str = Form(""),
    location: str = Form(""),
    qty: int = Form(0),
    unit: str = Form("-"),
    stock_min: int = Form(0),
    stock_max: int = Form(0),
):
    """Add a new medicine to pharmacy_stock and return the refreshed stock partial."""
    if db.is_configured() and name.strip():
        db.add_stock_item(sku, name, location, qty, unit, stock_min, stock_max)
    return _render_stock(request)


@app.post("/api/stock/{item_id}/qty", response_class=HTMLResponse)
def stock_set_qty(request: Request, item_id: int, qty: int = Form(...)):
    """Update on-hand quantity for a stock item."""
    if db.is_configured():
        db.update_stock_item(item_id, qty=qty)
    return _render_stock(request)


@app.post("/api/stock/{item_id}/flag", response_class=HTMLResponse)
def stock_toggle_flag(request: Request, item_id: int, flagged: bool = Form(...)):
    """Toggle reorder flag on a stock item (available to both Staff and Owner)."""
    if db.is_configured():
        db.update_stock_item(item_id, flagged=flagged)
    return _render_stock(request)


@app.delete("/api/stock/{item_id}", response_class=HTMLResponse)
def stock_delete(request: Request, item_id: int):
    """Delete a stock item (Owner only)."""
    if _is_owner(request) and db.is_configured():
        db.delete_stock_item(item_id)
    return _render_stock(request)


@app.post("/api/stock/import", response_class=HTMLResponse)
async def stock_import_excel(request: Request, file: UploadFile | None = File(None)):
    """Import an uploaded .xlsx stock sheet (or local StockBal_MinMax.xlsx) into Supabase."""
    if db.is_configured():
        rows = catalog.parse_stock_sheet_bytes(await file.read()) if file else catalog.load_stock_records()
        if rows:
            db.import_stock_items(rows)
    return _render_stock(request)


@app.post("/api/suppliers/check", response_class=HTMLResponse)
async def check_all_suppliers(request: Request):
    """Run headless preflight session verification across all suppliers and refresh the sidebar."""
    lang, t = get_t(request)
    results = await collector.preflight_check(sorted(ADAPTERS.keys()))
    for r in results:
        if r.status == collector.OK:
            SUPPLIER_STATE[r.supplier] = "ok"
        elif r.status == collector.AUTH_EXPIRED:
            SUPPLIER_STATE[r.supplier] = "expired"
        elif r.status == collector.ERROR:
            SUPPLIER_STATE[r.supplier] = "error"
    res = templates.TemplateResponse(request, "partials/suppliers_rail.html", {
        "suppliers": _supplier_statuses(lang), "t": t, "oob_count": True,
    })
    res.headers["HX-Trigger"] = json.dumps({"login-toast": t["toast_status_checked"]})
    return res


@app.post("/api/suppliers/{sid}/login", response_class=HTMLResponse)
async def start_supplier_login(request: Request, sid: str):
    """Launch a visible browser window so the Owner can sign in to a supplier manually."""
    lang, t = get_t(request)
    if not _is_owner(request):
        return HTMLResponse("", status_code=403)
    info = _find_supplier(sid)
    if info:
        name, url = info
        await _close_login_session(sid)

        async def _open_session() -> dict | None:
            pw = await async_playwright().start()
            browser = None
            try:
                try:
                    browser = await pw.chromium.launch(channel="chrome", headless=False)
                except Exception:
                    browser = await pw.chromium.launch(headless=False)
                context = await browser.new_context()
                page = await context.new_page()
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                except Exception:
                    pass
                return {"pw": pw, "browser": browser, "context": context, "name": name}
            except Exception:
                if browser is not None:
                    try:
                        await browser.close()
                    except Exception:
                        pass
                try:
                    await pw.stop()
                except Exception:
                    pass
                return None

        sess = await collector.run_on_playwright_loop(_open_session())
        if sess:
            LOGIN_SESSIONS[sid] = sess
    return templates.TemplateResponse(request, "partials/suppliers_rail.html", {
        "suppliers": _supplier_statuses(lang), "t": t, "oob_count": True,
    })


@app.post("/api/suppliers/{sid}/login/save", response_class=HTMLResponse)
async def save_supplier_login(request: Request, sid: str):
    """Persist storage state from the open manual login window and mark the supplier active."""
    lang, t = get_t(request)
    sess = LOGIN_SESSIONS.get(sid)
    saved = False
    if sess:
        try:
            AUTH_DIR.mkdir(exist_ok=True)
            path = str(login_file(sess["name"]))
            await collector.run_on_playwright_loop(sess["context"].storage_state(path=path))
            SUPPLIER_STATE[sid] = "ok"
            for w in SNAPSHOT.get("warnings", []):
                if w.get("sid") == sid:
                    w["resolved"] = True
            saved = True
        except Exception:
            saved = False
        await _close_login_session(sid)
    res = templates.TemplateResponse(request, "partials/suppliers_rail.html", {
        "suppliers": _supplier_statuses(lang), "t": t, "oob_count": True,
    })
    triggers: dict[str, str] = {"login-toast": t["toast_login_saved"] if saved else t["toast_login_failed"]}
    if saved:
        triggers["supplier-saved"] = sid
    res.headers["HX-Trigger"] = json.dumps(triggers)
    return res


@app.post("/api/suppliers/{sid}/login/cancel", response_class=HTMLResponse)
async def cancel_supplier_login(request: Request, sid: str):
    """Close an open manual login browser window without overwriting saved credentials."""
    lang, t = get_t(request)
    await _close_login_session(sid)
    return templates.TemplateResponse(request, "partials/suppliers_rail.html", {
        "suppliers": _supplier_statuses(lang), "t": t, "oob_count": True,
    })


@app.get("/api/models", response_class=HTMLResponse)
async def refresh_models(request: Request):
    """Re-query Ollama for installed models and return an updated selector fragment."""
    models, default_model = await _model_state()
    return templates.TemplateResponse(request, "partials/model_select.html", {
        "ollama_models": models,
        "default_model": default_model,
    })


@app.post("/api/voice/transcribe")
async def voice_transcribe(audio: UploadFile = File(...)):
    """Transcribe a browser-recorded WAV clip using local Paxa PoopeyASR (50M)."""
    raw = await audio.read()
    suffix = Path(audio.filename or "clip.wav").suffix or ".wav"
    res = await asyncio.to_thread(voice.transcribe_wav_bytes, raw, suffix)
    return JSONResponse(res, status_code=200 if res["ok"] else 400)


@app.post("/api/chat/clear", response_class=HTMLResponse)
def clear_chat(request: Request):
    """Clear multi-turn Assistant conversation memory so the empty-chat starter hero returns."""
    CHAT_HISTORY.clear()
    return HTMLResponse("")


@app.post("/api/chat", response_class=HTMLResponse)
async def chat(request: Request, message: str = Form(...), model: str = Form("")):
    """Forward a user prompt grounded in live MedStock DBs + active snapshot to local Ollama."""
    lang, t = get_t(request)
    q = message.strip()
    t0 = time.perf_counter()
    can_see_price = _is_owner(request)
    answer, model_used, ok, sources = await llm.ask(
        q,
        SNAPSHOT,
        model,
        suppliers=_supplier_statuses(lang),
        chat_history=CHAT_HISTORY,
        can_see_price=can_see_price,
    )
    if ok:
        CHAT_HISTORY.append({"role": "user", "content": q})
        CHAT_HISTORY.append({"role": "assistant", "content": answer})
        del CHAT_HISTORY[:-12]
    duration_ms = max(1, int((time.perf_counter() - t0) * 1000))
    return templates.TemplateResponse(request, "partials/chat.html", {
        "t": t,
        "question": q,
        "answer": answer,
        "model_used": model_used,
        "llm_ok": ok,
        "sources": sources,
        "snapshot_query": SNAPSHOT["query"],
        "snapshot_count": len(SNAPSHOT["rows"]),
        "duration_ms": duration_ms,
        "timestamp": datetime.now().strftime("%H:%M:%S"),
    })
