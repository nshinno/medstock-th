"""FastAPI application serving the local MedStock comparator and Ollama Q&A interface.

Start locally via: ``fastapi dev src/medstock/web/app.py``.
"""
import sys
import time
from datetime import datetime
from pathlib import Path

# Ensure the package source directory is importable when launched directly via FastAPI CLI.
SRC_DIR = str(Path(__file__).resolve().parents[2])
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from medstock import collector, llm
from medstock.config import OLLAMA_MODEL, OLLAMA_URL, SUPPLIERS, login_file
from medstock.parsing import parse_listing
from medstock.suppliers import ADAPTERS

WEB_DIR = Path(__file__).parent
app = FastAPI(title="MedStock")
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))

# Ephemeral in-memory state holding the most recent comparison snapshot and session history.
SNAPSHOT: dict = {
    "query": None,
    "rows": [],
    "warnings": [],
    "duration_ms": 0,
    "timestamp": None,
}
HISTORY: list[dict] = []

AUTH_EXPIRED_MESSAGE = (
    "Your login has expired. Run scripts/login_setup.py and sign in again."
)


def _nice(sid: str) -> str:
    """Convert a snake_case supplier identifier into a title-cased display label."""
    return sid.replace("_", " ").title()


def _supplier_statuses() -> list[dict]:
    """Report authentication readiness for each supplier defined in configuration."""
    return [{"name": name, "logged_in": login_file(name).exists()} for name in SUPPLIERS]


async def _collect(medicine_name: str) -> tuple[list[dict], list[dict], list[dict]]:
    """Invoke the Playwright collector for one medicine and normalize rows, warnings, and traces."""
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

    for r in await collector.search_all(medicine_name, ids):
        label = _nice(r.supplier)
        target = f"{medicine_name} · {label}"
        if r.status == collector.OK:
            if not r.items:
                warnings.append({
                    "supplier": f"{label} ({medicine_name})", "status": "NO_RESULTS",
                    "message": "No listings matched this medicine name.",
                })
            rows.extend({
                "medicine": medicine_name, "supplier": label, **parse_listing(raw),
            } for raw in r.items)
            traces.append({
                "tool": "collector.search", "target": target, "status": r.status,
                "summary": f"{len(r.items)} listing(s)",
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


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Render the primary 3-pane workspace shell."""
    models, default_model = await _model_state()
    return templates.TemplateResponse(request, "index.html", {
        "suppliers": _supplier_statuses(),
        "history": HISTORY,
        "snapshot": SNAPSHOT,
        "blocked_words": collector.BLOCKED_WORDS,
        "adapter_count": len(ADAPTERS),
        "ollama_models": models,
        "default_model": default_model,
        "ollama_online": bool(models),
        "ollama_url": OLLAMA_URL,
    })


@app.post("/api/search", response_class=HTMLResponse)
async def search(request: Request, medicine_name: list[str] = Form(...)):
    """Execute read-only supplier queries for one or more medicines and return HTMX fragments."""
    names = [name.strip() for name in medicine_name if name.strip()]
    t0 = time.perf_counter()
    rows, warnings, traces = [], [], []
    for name in names:
        r_rows, r_warn, r_traces = await _collect(name)
        rows.extend(r_rows)
        warnings.extend(r_warn)
        traces.extend(r_traces)

    duration_ms = int((time.perf_counter() - t0) * 1000)
    ts = datetime.now().strftime("%H:%M:%S")
    label = ", ".join(names)

    SNAPSHOT.update(
        query=label, rows=rows, warnings=warnings,
        duration_ms=duration_ms, timestamp=ts,
    )
    HISTORY.insert(0, {"query": label, "count": len(rows), "timestamp": ts})
    del HISTORY[12:]

    return templates.TemplateResponse(request, "partials/results.html", {
        "multi_query": len(names) > 1,
        "rows": rows,
        "warnings": warnings,
        "traces": traces,
        "duration_ms": duration_ms,
        "timestamp": ts,
        "history": HISTORY,
        "snapshot": SNAPSHOT,
    })


@app.delete("/api/history", response_class=HTMLResponse)
def clear_history(request: Request):
    """Clear all entries from the in-memory session history."""
    HISTORY.clear()
    return templates.TemplateResponse(request, "partials/history.html", {"history": HISTORY})


@app.delete("/api/history/{index}", response_class=HTMLResponse)
def delete_history_item(request: Request, index: int):
    """Remove a single session history entry by zero-based index."""
    if 0 <= index < len(HISTORY):
        HISTORY.pop(index)
    return templates.TemplateResponse(request, "partials/history.html", {"history": HISTORY})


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
