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

- **HTMX (HTML-over-the-wire):** Forms and buttons post to FastAPI endpoints that return rendered Jinja2 HTML partials. Responses use `hx-swap-oob="true"` to synchronize multiple regions in a single round-trip (e.g., updating `#results`, `#history-rail`, `#supplier-rail`, `#supplier-count`, and `#assistant-context` together after a search).
- **Alpine.js (Client-Side Interactivity):** Manages zero-latency UI state inside the browser — medicine tabs, multi-column sorting, supplier checkbox filtering, Light/Dark theme persistence, and autocomplete dropdown navigation.
- **Markdown Rendering:** Local Ollama replies are rendered client-side with `marked` and sanitized with `DOMPurify` before display.

| Endpoint | Transport | Purpose |
|---|---|---|
| `GET /` · `GET /login` | Full HTML | Renders the main workspace shell (`index.html`) or sign-in screen (`login.html`) |
| `POST /api/auth/login` · `/api/auth/logout` | JSON / Redirect | Authenticates Owner/Staff against `app_users` and manages signed `HttpOnly` cookies |
| `POST /api/search` | HTMX HTML + OOB | Queries Supabase cache (or live Playwright fallback) and updates results, history, supplier status, and summary |
| `GET /api/suggest` | JSON (`fetch`) | Blends personal stock sheet with local SQLite FTS5 / Supabase `this_medicine_terminology` (`pg_trgm`) |
| `POST /api/stock/*` · `DELETE /api/stock/{id}` | HTMX / `fetch` | Manages `pharmacy_stock` (Excel import, add/delete, inline qty & reorder flags) |
| `POST /api/suppliers/check` · `/login*` | HTMX HTML + OOB | Runs headless preflight checks or launches visible Chrome for manual supplier re-login |
| `POST /api/chat` · `/api/chat/clear` | HTMX HTML | Runs grounded Pharmacy Agent (`agent.py` + `llm.py`) against local Ollama with multi-turn memory |
| `POST /api/voice/transcribe` | JSON (`fetch`) | Transcribes 16 kHz browser WAV audio via local `paxa-poopeyasr-50m` (`voice.py`) |
| `GET /api/history/{i}` · `DELETE /api/history*` | HTMX HTML | Restores saved snapshots or removes entries from Supabase `search_history` |
| `POST /api/session/new` · `GET /api/models` | HTMX HTML | Resets active comparison workspace or refreshes installed Ollama models |
| `GET /lang/{lang}` | HTMX / Redirect | Switches `EN` / `TH` cookie without full-page flicker |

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
  reference/                Extracted official THIS datasets (TMT / TTMT .xls)
  catalog/                  Pharmacy stock sheet (StockBal_MinMax.xlsx)
  cache/                    Generated SQLite FTS5 index (tmt_index.db) & fallback history.json
docs/
  SETUP_GUIDE.md            Plain-language installation and setup guide
  CODEBASE_GUIDE.md         Mermaid flowcharts, complete file reference, and DB schema
  ARCHITECTURE.md           System architecture, safety invariants, and endpoint map
  AI_ROADMAP.md             AI Engineer portfolio milestones & evaluation plan
scripts/
  login_setup.py            Interactive CLI to capture manual supplier sessions (.auth/)
  codegen.py                One-by-one Playwright Codegen + automatic adapter generator
  sync_catalog.py           Preflight session check + parallel Supabase catalog sync
  build_tmt_index.py        Official THIS (TMT/TTMT) SQLite FTS5 + Supabase pg_trgm indexer
src/medstock/
  config.py                 Repository paths, .env loader, SUPPLIERS registry & Ollama config
  db.py                     PostgreSQL (Supabase) persistence (6 tables, persistent connection)
  collector.py              Headless async Playwright runner, preflight check & read-only guard
  search_utils.py           Tiered fallback generator, relevance filter, dedup & LASA classifier
  parsing.py                Bilingual metadata extractor, dosage-form & short-expiry classifier
  catalog.py                Stock Excel loader + hybrid SQLite/Supabase THIS autocomplete
  agent.py                  Deterministic pre-computation & grounding engine for Pharmacy AI
  llm.py                    Low-temperature multi-turn local Ollama client
  voice.py                  Local Paxa PoopeyASR (50M int8) speech-to-text with pharmacy boost
  suppliers/                Auto-discovered supplier adapters + shared card extractor (_base.py)
  web/
    app.py                  FastAPI routes (search, stock, auth, suppliers, voice, chat, history)
    i18n.py                 English / Thai UI strings, unit & dosage-form localization
    templates/              Jinja2 + HTMX + Alpine.js + Tailwind templates (index, login, partials)
    static/                 Theme CSS, offline Tailwind build, Lenis scroll, Markdown & WAV recorder JS
tests/
  test_core.py              Zero-network pytest suite (parsing, LASA, cutoffs, agent, i18n, FastAPI)
pyproject.toml              Package metadata, pytest src/ config & FastAPI CLI entrypoint
.env.example                Documented environment variable template
```
