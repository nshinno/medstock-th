"""FastAPI application serving the local MedStock comparator and Ollama Q&A interface.

Start locally via: ``fastapi dev src/medstock/web/app.py``.
"""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

# Ensure the package source directory is importable when launched directly via FastAPI CLI.
SRC_DIR = str(Path(__file__).resolve().parents[2])
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from medstock import catalog, collector, llm
from medstock.config import OLLAMA_MODEL, OLLAMA_URL, ROOT, SUPPLIERS, login_file
from medstock.parsing import parse_listing
from medstock.search_utils import classify_match, dedup_key
from medstock.suppliers import ADAPTERS
from medstock.web.i18n import STOCK_KEYS, TRANSLATIONS, get_t, localize_unit

WEB_DIR = Path(__file__).parent
app = FastAPI(title="MedStock")
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))

# Ephemeral in-memory snapshot; session history is persisted to data/history.json (gitignored).
HISTORY_FILE = ROOT / "data" / "history.json"
SNAPSHOT: dict = {
    "query": None,
    "rows": [],
    "groups": [],
    "warnings": [],
    "traces": [],
    "duration_ms": 0,
    "timestamp": None,
}


def _localize_groups(groups: list[dict], lang: str, t: dict[str, str]) -> list[dict]:
    """Attach language-specific unit and stock labels to a copy of grouped rows."""
    localized = []
    for g in groups:
        localized.append({
            "medicine": g["medicine"],
            "rows": [
                {
                    **r,
                    "unit_display": localize_unit(r.get("unit", "-"), lang),
                    "stock_label": t[STOCK_KEYS.get(r.get("stock", "Unknown"), "stock_unknown")],
                }
                for r in g.get("rows", [])
            ],
        })
    return localized


def _load_history() -> list[dict]:
    try:
        return json.loads(HISTORY_FILE.read_text(encoding="utf-8")) if HISTORY_FILE.exists() else []
    except Exception:
        return []


def _save_history() -> None:
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(HISTORY, ensure_ascii=False, indent=2), encoding="utf-8")


HISTORY: list[dict] = _load_history()

AUTH_EXPIRED_MESSAGE = (
    "Your login has expired. Run scripts/login_setup.py and sign in again."
)


def _nice(sid: str) -> str:
    """Convert a snake_case supplier identifier into a title-cased display label."""
    return sid.replace("_", " ").title()


def _supplier_statuses() -> list[dict]:
    """Report authentication readiness for each supplier defined in configuration."""
    return [{"name": name, "logged_in": login_file(name).exists()} for name in SUPPLIERS]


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
            msg = AUTH_EXPIRED_MESSAGE if r.status == collector.AUTH_EXPIRED else r.message
            warnings.append({"supplier": f"{label} ({medicine_name})", "status": r.status, "message": msg})
            traces.append({
                "tool": "collector.search", "target": target, "status": r.status,
                "summary": r.status.lower().replace("_", " "), "raw": msg,
            })
    return rows, warnings, traces


async def _model_state() -> tuple[list[str], str]:
    """Retrieve available Ollama models and resolve the active default selection."""
    models = await llm.list_models()
    default = OLLAMA_MODEL if OLLAMA_MODEL in models else (models[0] if models else OLLAMA_MODEL)
    return models, default


@app.get("/lang/{lang}")
def set_language(lang: str):
    """Persist the user's preferred UI language ('en' or 'th') in a cookie and reload."""
    chosen = lang if lang in TRANSLATIONS else "en"
    res = RedirectResponse("/", status_code=303)
    res.set_cookie("lang", chosen, max_age=60 * 60 * 24 * 365, samesite="lax")
    return res


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Render the primary 3-pane workspace shell, preserving any active search table."""
    lang, t = get_t(request)
    models, default_model = await _model_state()
    groups = _localize_groups(SNAPSHOT["groups"], lang, t) if SNAPSHOT["groups"] else []
    return templates.TemplateResponse(request, "index.html", {
        "lang": lang,
        "t": t,
        "suppliers": _supplier_statuses(),
        "history": HISTORY,
        "snapshot": SNAPSHOT,
        "groups": groups,
        "warnings": SNAPSHOT["warnings"],
        "traces": SNAPSHOT["traces"],
        "duration_ms": SNAPSHOT["duration_ms"],
        "timestamp": SNAPSHOT["timestamp"],
        "blocked_words": collector.BLOCKED_WORDS,
        "adapter_count": len(ADAPTERS),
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
):
    """Execute read-only supplier queries for one or more medicines and return HTMX fragments."""
    names = [name.strip() for name in medicine_name if name.strip()]
    t0 = time.perf_counter()
    rows, warnings, traces, groups = [], [], [], []
    for name in names:
        r_rows, r_warn, r_traces = await _collect(name, extended_search=extended_search)
        rows.extend(r_rows)
        warnings.extend(r_warn)
        traces.extend(r_traces)
        groups.append({"medicine": name, "rows": r_rows})

    duration_ms = int((time.perf_counter() - t0) * 1000)
    ts = datetime.now().strftime("%H:%M:%S")
    label = ", ".join(names)

    SNAPSHOT.update(
        query=label, rows=rows, groups=groups, warnings=warnings,
        traces=traces, duration_ms=duration_ms, timestamp=ts,
    )
    HISTORY.insert(0, {
        "query": label,
        "count": len(rows),
        "timestamp": ts,
        "duration_ms": duration_ms,
        "groups": groups,
        "warnings": warnings,
        "traces": traces,
    })
    del HISTORY[12:]
    _save_history()

    lang, t = get_t(request)
    return templates.TemplateResponse(request, "partials/results.html", {
        "lang": lang,
        "t": t,
        "groups": _localize_groups(groups, lang, t),
        "rows": rows,
        "warnings": warnings,
        "traces": traces,
        "duration_ms": duration_ms,
        "timestamp": ts,
        "history": HISTORY,
        "snapshot": SNAPSHOT,
    })


@app.get("/api/history/{index}", response_class=HTMLResponse)
def load_history_item(request: Request, index: int):
    """Restore a saved session history entry directly into the comparison table."""
    lang, t = get_t(request)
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
        return templates.TemplateResponse(request, "partials/results.html", {
            "lang": lang,
            "t": t,
            "groups": _localize_groups(groups, lang, t),
            "rows": rows,
            "warnings": SNAPSHOT["warnings"],
            "traces": SNAPSHOT["traces"],
            "duration_ms": SNAPSHOT["duration_ms"],
            "timestamp": SNAPSHOT["timestamp"],
            "history": HISTORY,
            "snapshot": SNAPSHOT,
        })
    return HTMLResponse("")


@app.get("/api/suggest")
def suggest_medicines(q: str = ""):
    """Return fast autocomplete and typo-corrected medicine suggestions from the local catalog."""
    return {"suggestions": catalog.suggest(q)}


@app.post("/api/session/new", response_class=HTMLResponse)
def new_session(request: Request):
    """Reset the active search snapshot for a fresh session while keeping saved history."""
    _, t = get_t(request)
    SNAPSHOT.update(
        query=None, rows=[], groups=[], warnings=[], traces=[],
        duration_ms=0, timestamp=None,
    )
    return templates.TemplateResponse(request, "partials/empty_results.html", {"t": t})


@app.delete("/api/history", response_class=HTMLResponse)
def clear_history(request: Request):
    """Clear all entries from session history."""
    _, t = get_t(request)
    HISTORY.clear()
    _save_history()
    return templates.TemplateResponse(request, "partials/history.html", {"history": HISTORY, "t": t})


@app.delete("/api/history/{index}", response_class=HTMLResponse)
def delete_history_item(request: Request, index: int):
    """Remove a single session history entry by zero-based index."""
    _, t = get_t(request)
    if 0 <= index < len(HISTORY):
        HISTORY.pop(index)
        _save_history()
    return templates.TemplateResponse(request, "partials/history.html", {"history": HISTORY, "t": t})


@app.get("/api/models", response_class=HTMLResponse)
async def refresh_models(request: Request):
    """Re-query Ollama for installed models and return an updated selector fragment."""
    models, default_model = await _model_state()
    return templates.TemplateResponse(request, "partials/model_select.html", {
        "ollama_models": models,
        "default_model": default_model,
    })


@app.post("/api/chat", response_class=HTMLResponse)
async def chat(request: Request, message: str = Form(...), model: str = Form("")):
    """Forward a user prompt grounded in the active snapshot to the selected Ollama model."""
    t0 = time.perf_counter()
    answer, model_used, ok = await llm.ask(message.strip(), SNAPSHOT, model)
    duration_ms = max(1, int((time.perf_counter() - t0) * 1000))
    return templates.TemplateResponse(request, "partials/chat.html", {
        "question": message.strip(),
        "answer": answer,
        "model_used": model_used,
        "llm_ok": ok,
        "snapshot_query": SNAPSHOT["query"],
        "snapshot_count": len(SNAPSHOT["rows"]),
        "duration_ms": duration_ms,
        "timestamp": datetime.now().strftime("%H:%M:%S"),
    })
