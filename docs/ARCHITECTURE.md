# Architecture & Safety Design

This document details the system architecture, read-only execution guarantees, deterministic search pipeline, and repository layout of **MedStock-TH**.

---

## System Architecture

```mermaid
flowchart LR
    UI["Local Web UI<br/>(Jinja2 · HTMX · Alpine.js · Tailwind)"]
    API["FastAPI Backend<br/>(src/medstock/web/app.py)"]
    SEARCH["Tiered Fallback & Dedup<br/>(search_utils.py · parsing.py)"]
    COL["Async Playwright Collector<br/>(Headless · Read-Only Guard)"]
    AUTH[".auth/*.json"]
    SUP["Auto-Discovered Adapters<br/>(src/medstock/suppliers/)"]
    CAT["Local Autocomplete<br/>(catalog.py · StockBal*.xlsx)"]
    LLM["Local Ollama<br/>(http://localhost:11434)"]

    UI <--> API
    API --> CAT
    API --> SEARCH
    SEARCH <--> COL
    AUTH --> COL
    COL <--> SUP
    API <--> LLM
```

---

## Frontend ↔ Backend Communication

MedStock-TH avoids a separate JavaScript build pipeline by pairing **FastAPI + Jinja2** on the server with **HTMX + Alpine.js** in the browser:

- **HTMX (HTML-over-the-wire):** Forms and buttons post to FastAPI endpoints that return rendered Jinja2 HTML partials. Responses use `hx-swap-oob="true"` to synchronize multiple regions in a single round-trip (e.g., updating `#results`, `#history-list`, `#supplier-rail`, `#snapshot-card`, and `#assistant-context` together after a search).
- **Alpine.js (Client-Side Interactivity):** Manages zero-latency UI state inside the browser — medicine tabs, multi-column sorting, supplier checkbox filtering, Light/Dark theme persistence, and autocomplete dropdown navigation.
- **Markdown Rendering:** Local Ollama replies are rendered client-side with `marked` and sanitized with `DOMPurify` before display.

| Endpoint | Transport | Purpose |
|---|---|---|
| `GET /` | Full HTML | Renders the main workspace shell (`index.html`) |
| `POST /api/search` | HTMX HTML + OOB | Runs concurrent headless Playwright search, updates results, history, supplier status badges, and summary |
| `GET /api/suggest` | JSON (`fetch`) | Returns local Excel catalog autocomplete suggestions (`catalog.py`) |
| `POST /api/chat` | HTMX HTML | Sends user prompt + active snapshot to local Ollama (`llm.py`) and appends reply bubble |
| `GET /api/history` · `DELETE /api/history` | HTMX HTML | Restores a saved comparison table or clears session history (`data/history.json`) |
| `POST /api/session/new` | HTMX HTML + OOB | Resets the active comparison workspace |
| `GET /api/models` | HTMX HTML | Refreshes available local Ollama models |
| `POST /lang/{lang}` | HTMX HTML | Switches `EN` / `TH` cookie and swaps `#app-shell` without full page flicker |

---

## Safety & Privacy Invariants

1. **Network-Level Read-Only Enforcement (`src/medstock/collector.py`):**
   - Every Playwright browser context registers `context.route("**/*", _safety_blocker)`.
   - Requests targeting transactional paths (`/cart`, `/order`, `/checkout`, `/buy`) are aborted unconditionally.
   - Non-`GET` requests are aborted unless explicitly listed in `ALLOWED_READ_POSTS` (reserved exclusively for verified read-only catalog search APIs).
2. **Strict Separation of Automation and LLM:**
   - Playwright executes deterministic, per-supplier Python adapters — the LLM never controls the browser or rewrites search queries.
   - Ollama (`src/medstock/llm.py`) receives only the serialized active snapshot to answer user questions.
3. **Formulation Safety (`src/medstock/search_utils.py`):**
   - `classify_match()` ensures distinct formulations, strengths, or pack volumes (e.g., `BETNOVATE` vs `BETNOVATE-N`, `60ML` vs `120ML`) are never merged as exact matches.
4. **Local-Only Data:**
   - `.auth/`, `recordings/`, `data/`, `.env*`, and `*.xlsx` stock sheets are excluded in `.gitignore`.

---

## Deterministic Search Pipeline

1. **Tier Generation (`build_search_tiers`):**
   - **Tier 1:** Exact cleaned user query (e.g., `BETNOVATE-N CREAM 15G.`).
   - **Tier 2:** Punctuation, pack-size/volume/strength, and dosage-form stripped variants (`BETNOVATE-N CREAM`, `BETNOVATE-N`).
   - **Tier 3:** Core brand/drug stem (`BETNOVATE`).
2. **Execution (`collector.py`):**
   - **Default (Stop-Early Fallback):** Runs Tier 1 first per shop; falls back to Tier 2/3 only when a shop returns 0 relevant hits, stopping as soon as matches are found.
   - **Extended Search:** Runs all tiers per shop to surface alternative strengths, forms, and pack sizes.
   - **Relevance Guard (`is_relevant`):** Discards unrelated default-catalog rows returned by portals on zero-hit queries.
3. **Deduplication & Normalization (`parsing.py`, `search_utils.py`):**
   - Normalizes prices to a uniform `฿` suffix (`63.00 ฿`), extracts stock, unit, expiry, lot, and promotion metadata, and deduplicates across tiers via `(shop_id, normalized_title, unit, price, expiry_or_lot)`.

---

## Repository Layout

```text
data/                       Local-only datasets & runtime cache (gitignored)
  raw/                      Original official archives (TMTRF*.zip, MasterTTMT*.zip)
  reference/                Extracted official Thai terminology datasets (TMT / TTMT)
  catalog/                  Pharmacy stock sheet (StockBal_MinMax.xlsx)
  cache/                    Local fallback state (history.json)
docs/
  SETUP_GUIDE.md            Plain-language installation and setup guide
  ARCHITECTURE.md           System architecture, safety invariants, and pipeline reference
scripts/
  login_setup.py            Interactive CLI to capture manual supplier sessions (.auth/)
  codegen.py                One-by-one Playwright Codegen + automatic adapter generator
  sync_catalog.py           Preflight session check + daily Supabase catalog sync
src/medstock/
  config.py                 Repository paths, SUPPLIERS registry, DB & Ollama config
  db.py                     PostgreSQL (Supabase) cache & search history persistence
  collector.py              Headless async Playwright runner, preflight check & read-only guard
  search_utils.py           Tiered fallback generator, relevance filter, dedup & classifier
  parsing.py                Bilingual per-card metadata extractor and price normalizer
  catalog.py                Zero-dependency Excel stock-sheet loader + fuzzy autocomplete
  llm.py                    Async Ollama client grounded in the live snapshot
  suppliers/                Auto-discovered supplier adapters + shared card extractor (_base.py)
  web/
    app.py                  FastAPI routes (/, /lang, /api/search, /api/suggest, /api/suppliers/*, /api/chat, /api/history, /api/models)
    i18n.py                 English / Thai UI strings and unit localization
    templates/              Jinja2 + HTMX + Alpine.js + Tailwind templates
    static/                 Theme CSS, vendored Lenis smooth scroll, client JS
```
