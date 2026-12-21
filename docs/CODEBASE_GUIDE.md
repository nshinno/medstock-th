# MedStock-TH — Complete Codebase Guide

This guide explains the full **MedStock-TH** repository end-to-end: how the pieces connect, how data flows through the system, and what every single file does.

---

## 1. System Overview

MedStock-TH is a **local-first, read-only medicine price and stock comparison platform** for Thai pharmacies. It combines four clean layers:

1. **Read-Only Supplier Collector (`Playwright`):** Logs in manually once (`.auth/`), then scrapes live prices headlessly with network-level blocking on `/cart`, `/order`, `/checkout`, `/buy` and non-allowlisted `POST` requests.
2. **Daily Sync + Instant Search (`Supabase PostgreSQL`):** A morning parallel sync script (`scripts/sync_catalog.py`) caches your pharmacy's stock list into Supabase so searches return in **< 1 second**, with automatic live fallback on cache misses and an on-demand **Live check** toggle.
3. **Official Thailand Autocomplete (`THIS` TMT + TTMT):** Indexes 29,498 official modern drugs (TMT) and Thai herbal medicines (TTMT) into local SQLite FTS5 (`1–15 ms`) + Supabase `pg_trgm` (for cloud/Vercel fallback), blended with your personal stock list.
4. **Server-Rendered Web UI + Grounded AI (`FastAPI` + `HTMX` + `Alpine.js` + `Ollama`):** No frontend build step. FastAPI serves Jinja2 HTML partials updated via HTMX out-of-band swaps, while local Ollama answers questions strictly from the active comparison snapshot.

---

## 2. Architecture & Data Flow Diagrams

### 2.1 High-Level System Architecture

```mermaid
flowchart TB
    subgraph Browser["Browser (No Build Step)"]
        UI["Jinja2 + HTMX + Alpine.js + Tailwind<br/>(index.html · results_body.html · app.js)"]
    end

    subgraph Server["FastAPI Backend (src/medstock/web/app.py)"]
        ROUTES["HTTP / HTMX Routes<br/>(/ · /api/search · /api/suggest · /api/chat · /api/suppliers/*)"]
        PARSE["Cleaning & Matching<br/>(parsing.py · search_utils.py)"]
        CAT["Autocomplete Engine<br/>(catalog.py)"]
    end

    subgraph Automation["Read-Only Playwright Engine"]
        COL["Async Collector + Safety Blocker<br/>(collector.py)"]
        ADAPT["Auto-Discovered Adapters<br/>(forte · jaidee · sp_drug)"]
        AUTH[".auth/*.json<br/>(Manual Sessions)"]
    end

    subgraph Storage["Data & AI"]
        SUPA[("Supabase PostgreSQL<br/>supplier_listings · supplier_sync_status<br/>search_history · this_medicine_terminology")]
        SQLITE[("Local SQLite FTS5<br/>data/cache/tmt_index.db")]
        XLSX["Personal Stock Sheet<br/>data/catalog/StockBal_MinMax.xlsx"]
        OLLAMA["Local Ollama<br/>http://localhost:11434"]
    end

    UI <-->|"HTML Partials + OOB Swaps + JSON"| ROUTES
    ROUTES --> CAT
    CAT --> XLSX
    CAT --> SQLITE
    CAT -.->|"Cloud Fallback"| SUPA
    ROUTES <--> SUPA
    ROUTES --> PARSE
    ROUTES --> COL
    AUTH --> COL
    COL <--> ADAPT
    ROUTES <-->|"Active Snapshot Only"| OLLAMA
```

---

### 2.2 Search Request Pipeline (`POST /api/search`)

```mermaid
flowchart TD
    START["User submits medicine name(s)"] --> CHECK{"Supabase configured<br/>AND Live check = OFF?"}
    CHECK -- Yes --> DB["db.search_cached()<br/>Query supplier_listings"]
    DB --> HIT{"Cached rows found?"}
    HIT -- Yes --> LOCALIZE
    HIT -- "No (Cache Miss)" --> LIVE
    CHECK -- No --> LIVE["collector.search_all()<br/>Headless Playwright + Safety Blocker"]

    LIVE --> TIER["Tiered Fallback per Supplier<br/>Tier 1: Exact -> Tier 2: No size/form -> Tier 3: Core stem"]
    TIER --> REL["is_relevant()<br/>Drop unrelated default-catalog rows"]
    REL --> PARSE["parse_listing()<br/>Price (฿), Price Tiers, Stock, Unit, Dosage Form, Expiry, Lot, Image"]
    PARSE --> DEDUP["dedup_key() + classify_match()<br/>Tag exact_match vs variant_match"]
    DEDUP --> CACHE["db.upsert_live_results()<br/>Cache fresh hits to Supabase"]
    CACHE --> LOCALIZE

    LOCALIZE["_localize_groups()<br/>localize_unit() · localize_form() · supplier_schedule()"] --> FILTER{"Extended search = OFF?"}
    FILTER -- Yes --> PERSUP["Per-supplier filter:<br/>Hide variants only if that supplier has exact hits"]
    FILTER -- No --> SAVE
    PERSUP --> SAVE["Save snapshot + append to search_history"]
    SAVE --> RENDER["Return results.html + HTMX OOB swaps<br/>(#results · #supplier-rail · #history-rail · #assistant-context)"]
```

---

### 2.3 Morning Sync & Preflight Flow (`scripts/sync_catalog.py`)

```mermaid
sequenceDiagram
    participant CLI as sync_catalog.py
    participant COL as collector.py (Playwright)
    participant PORTAL as Supplier Portals
    participant DB as Supabase PostgreSQL

    CLI->>COL: preflight_check() across all adapters
    COL->>PORTAL: Visit START_URL with .auth/*.json
    PORTAL-->>COL: Active / Expired / Offline
    COL-->>CLI: Print status table before scraping

    alt Supplier is Expired or Offline
        CLI->>DB: clear_supplier_on_failure() (delete stale rows, record status)
    end

    par Active Supplier 1 (1 polite tab)
        CLI->>COL: sync_supplier_batch(queries, delay 0.8-1.6s)
        COL->>PORTAL: Sequential search with human jitter
        COL-->>CLI: Parsed & deduplicated rows
        CLI->>DB: Atomic replace_supplier_listings()
    and Active Supplier 2 (1 polite tab)
        CLI->>COL: sync_supplier_batch(queries, delay 0.8-1.6s)
        COL->>PORTAL: Sequential search with human jitter
        COL-->>CLI: Parsed & deduplicated rows
        CLI->>DB: Atomic replace_supplier_listings()
    end
```

---

### 2.4 Seamless Autocomplete Flow (`GET /api/suggest`)

```mermaid
flowchart LR
    KEY["User types 'am' or 'oxynos'<br/>(120ms debounce)"] --> S1["Stage 1: Exact Prefix<br/>My List -> THIS TMT/TTMT"]
    S1 --> S2["Stage 2: Word-Start Match<br/>(Never mid-word like 'am' in 'CREAM')"]
    S2 --> S3["Stage 3: Fuzzy Typo Match<br/>(difflib on My List + SQLite/pg_trgm)"]
    S3 --> OUT["Dropdown Items<br/>Name + Generic Subtitle + Tag (My List / TMT / Herbal)"]
```

---

## 3. Complete File-by-File Reference

### 3.1 CLI Scripts (`scripts/`)

| File | Purpose | When You Run It |
|---|---|---|
| `scripts/login_setup.py` | Launches visible Chrome so you can log in manually (password, OTP, CAPTCHA) and saves `.auth/<id>.json`. | First-time setup or CLI re-login (also available inside the Web UI). |
| `scripts/codegen.py` | Opens Playwright Codegen one supplier at a time with your saved `.auth/` session and auto-generates parameterized adapters in `src/medstock/suppliers/<id>.py`. | When adding a new supplier website. |
| `scripts/sync_catalog.py` | Runs preflight session checks, clears stale rows for failed suppliers, then syncs `data/catalog/StockBal_MinMax.xlsx` in parallel (1 polite tab/supplier) into Supabase. | Every morning (or manually with `--limit 10` for testing). |
| `scripts/build_tmt_index.py` | Parses official THIS `TPU*.xls`, `VTM*.xls`, and `MasterTTMT*.xls` from `data/reference/` into local SQLite (`data/cache/tmt_index.db`) and uploads to Supabase `this_medicine_terminology`. | Once after downloading/updating official TMT/TTMT datasets. |

---

### 3.2 Core Backend Package (`src/medstock/`)

| File | Role & Key Functions |
|---|---|
| `src/medstock/config.py` | Central paths (`ROOT`, `AUTH_DIR`, `DATA_DIR`, `CATALOG_DIR`, `REFERENCE_DIR`, `CACHE_DIR`), `.env` loader, Ollama settings, `SUPPLIERS` registry, live `supplier_schedule()` cutoffs, `supplier_id()`, `supplier_name()`, `login_file()`. |
| `src/medstock/db.py` | Thread-safe persistent PostgreSQL (`psycopg 3`) client for Supabase with keepalives & statement timeout. Manages schema (`init_schema()`), atomic per-supplier swaps (`replace_supplier_listings()`), stale clearing (`clear_supplier_on_failure()`), cached search (`search_cached()`), search history CRUD, stock CRUD, and `pg_trgm` THIS terminology search. |
| `src/medstock/collector.py` | Headless async Playwright runner with cross-platform subprocess loop bridge (`run_on_playwright_loop()` for Windows `fastapi dev` + macOS `uvloop`). Registers `_safety_blocker` on every context and exposes `search_all()`, `preflight_check()`, and `sync_supplier_batch()`. |
| `src/medstock/search_utils.py` | Pure-Python deterministic search logic: `build_search_tiers()` (3-tier fallback), `is_relevant()` (drops default-catalog noise), `dedup_key()` (composite dedup), and `classify_match()` (`exact_match` vs `variant_match` with strict LASA formulation safety). |
| `src/medstock/parsing.py` | Bilingual regex parser (`parse_listing()`) extracting `price` (`฿` suffix), `price_num`, `price_tiers`, `stock`, `unit`, `expiry`, `expiry_key`, `lot`, `generic`, `dosage_form`, `promo`, `image_url`, and `raw_text`. Also provides `parse_price_tiers()`, `extract_dosage_form()`, and `classify_expiry()`. |
| `src/medstock/catalog.py` | Thread-local SQLite FTS5 autocomplete engine (`suggest_rich()`, `did_you_mean()`) and Excel stock sheet parser (`parse_stock_sheet_bytes()`, `load_stock_records()`). Blends `data/catalog/StockBal_MinMax.xlsx` with local SQLite FTS5 (`tmt_index.db`) or Supabase `this_medicine_terminology`. |
| `src/medstock/agent.py` | Deterministic grounding engine (`build_grounded_context()`). Pre-computes exact lowest in-stock prices (including ties), short-expiry alerts, supplier cutoffs, live `pharmacy_stock` Out/Low/Flagged counts, and official THIS TMT references before invoking Ollama. |
| `src/medstock/llm.py` | Low-temperature (`0.2`, `repeat_penalty: 1.18`), multi-turn async `httpx` client for local Ollama (`list_models()`, `ask()`), bypassing system HTTP proxies for loopback URLs and enforcing Staff price-redaction rules. |
| `src/medstock/voice.py` | Local Thai/English voice-to-text module powered by `paxalabs/paxa-poopeyasr-50m` (`weights="int8"`, lazy-loaded) with sanitized pharmacy word boosting (`transcribe_wav_bytes()`). |

---

### 3.3 Supplier Adapters (`src/medstock/suppliers/`)

| File | Role |
|---|---|
| `src/medstock/suppliers/__init__.py` | Auto-discovers every adapter module exposing `START_URL` and `async def search(page, medicine_name)` into the `ADAPTERS` dict. |
| `src/medstock/suppliers/_base.py` | Shared per-card `inner_text()` extractor (`extract_items()`) and lazy-image scanner (`extract_card_image()`) with empty-state and placeholder-logo filtering. |
| `src/medstock/suppliers/forte_2022_korat.py` | Direct GET search adapter for Forte 2022 Korat (`/product?search=...`) with passive JSON interception for multi-unit Foil/Box dynamic pricing. |
| `src/medstock/suppliers/jaidee_pharma.py` | WooCommerce search adapter for Jaidee Pharma (`/shop/`). |
| `src/medstock/suppliers/sp_drug.py` | AJAX table adapter for SP Drug with patient `/api/product/list` wait, JSON fallback, icon-based stock detection, and `>= 6`-cell modal filtering. |

---

### 3.4 Web Application (`src/medstock/web/`)

| File | Role |
|---|---|
| `src/medstock/web/app.py` | FastAPI application & route handlers: `/` (shell), `/login`, `/api/auth/*` (signed `HttpOnly` cookie RBAC), `/lang/{lang}`, `/api/search`, `/api/suggest`, `/api/stock/*`, `/api/suppliers/*`, `/api/voice/transcribe`, `/api/history*`, `/api/session/new`, `/api/models`, `/api/chat*`. |
| `src/medstock/web/i18n.py` | Symmetric `EN` / `TH` UI copy dictionary, `localize_unit()`, `localize_form()`, and cookie language resolver. |
| `src/medstock/web/templates/index.html` | Two-pane production workspace shell (collapsible left navigation/history rail, top-bar segmented `Compare | Stock | Assistant` switcher with `1`/`2`/`3` shortcuts & per-tab scroll memory, `⌘K` command palette, Suppliers & Preferences modals, voice capture, and pharmacy ECG loader). |
| `src/medstock/web/templates/login.html` | Standalone Light/Dark sign-in page with architectural dot-grid background, Remember Me (30-day vs session cookie), password toggle, and loading animations. |
| `src/medstock/web/templates/partials/stock.html` | Dedicated **Pharmacy Stock & Reorder** table: `All/Out/Low/Flagged` pills, Unit filter, sortable columns, zero-jump inline `−`/`+` qty & Flag SVG icon, Excel import, and 1-click / multi-select Compare. |
| `src/medstock/web/templates/partials/results.html` | HTMX response wrapper rendering `results_body.html` plus out-of-band (`hx-swap-oob`) updates for `#supplier-rail`, `#supplier-count`, `#history-rail`, and `#assistant-context`. |
| `src/medstock/web/templates/partials/results_body.html` | Decision-first comparison table: per-medicine tabs, unified 3-column KPI strip (with tied best-price suppliers), Dosage Form quick pills, Supplier & Unit popovers, multi-column sorting, Forte inline unit-tier selector, short-expiry cues, multi-row expandable Listing Details drawers, image lightbox, and optional raw inspector. |
| `src/medstock/web/templates/partials/assistant_context.html` | Single-source sticky Context Bridge Bar inside Assistant with 1-click **`View table →`** return pill (shared by `index.html`, `results.html`, and `empty_results.html`). |
| `src/medstock/web/templates/partials/suppliers_rail.html` | Supplier Connections modal list showing live status badges (`Active` / `Expired` / `Offline` / `Not linked`), delivery schedules/cutoffs, and inline `Sign in` → `Save login` / `Cancel` controls. |
| `src/medstock/web/templates/partials/history.html` | Persisted Recent Searches list (`dd/mm HH:MM`) with active-snapshot highlight and per-item delete (`×`). |
| `src/medstock/web/templates/partials/chat.html` | Assistant message bubble with `marked` + `DOMPurify` Markdown table rendering, `Sources:` grounding badges, and optional model/timing stats. |
| `src/medstock/web/templates/partials/model_select.html` | Ollama model `<select>` dropdown fragment refreshed via `/api/models`. |
| `src/medstock/web/templates/partials/empty_results.html` | Clean workspace reset fragment returned by `POST /api/session/new`. |
| `src/medstock/web/static/style.css` | Light & Dark clinical teal theme tokens, top-bar switcher, sticky context bridge, comparison table & drawer styles, Markdown prose/table containment, and restrained motion keyframes. |
| `src/medstock/web/static/app.js` | Client helpers: Lenis smooth scroll with per-tab position save/restore, `renderMarkdown()` (`marked` + `DOMPurify` with fence/indent unwrapping), HTMX hooks, and pure-JS 16 kHz mono WAV recorder (`MedStockVoice`). |

---

### 3.5 Packaging, Config & Tests

| Path | Role |
|---|---|
| `pyproject.toml` | Standard package metadata, `pytest` `src/` path config, and FastAPI CLI entrypoint (`medstock.web.app:app`). |
| `.env.example` | Safe environment variable template (`DATABASE_URL`, `OLLAMA_URL`, `OLLAMA_MODEL`, `APP_SECRET`). |
| `tailwind.config.js` | Tailwind CSS config for compiling the offline prebuilt stylesheet (`src/medstock/web/static/tailwind.css`). |
| `tests/test_core.py` | Fast, zero-network `pytest` regression suite covering parsing, LASA matching, supplier cutoffs, grounded agent ties/RBAC, i18n parity, `uvloop` compatibility, and FastAPI routes. |

---

### 3.5 Local Data Directory (`data/` — Gitignored)

```text
data/
├── raw/        Original untouched archives (TMTRF*.zip, MasterTTMT*.zip)
├── reference/  Extracted official THIS datasets (TMT / TTMT .xls files)
├── catalog/    Your pharmacy's private stock sheet (StockBal_MinMax.xlsx)
└── cache/      Generated local SQLite index (tmt_index.db) & fallback history.json
```

---

## 4. Supabase PostgreSQL Tables (`public` schema)

| Table | Purpose | Refresh Strategy |
|---|---|---|
| `supplier_listings` | Normalized daily medicine prices, stock, units, expiry, lot, promo, and `raw_text`. | Atomic replace per active supplier; cleared immediately if a supplier fails sync (no stale data). |
| `supplier_sync_status` | Latest per-supplier sync health (`ok` / `expired` / `error`), item count, and `synced_at`. | Upserted on every preflight / sync run. |
| `search_history` | Latest 12 searches with full JSONB snapshot (`groups`, `warnings`, `traces`). | Inserted on search, pruned to 12, cleared/deleted live from UI. |
| `this_medicine_terminology` | 29,498 official **THIS** (TMT + TTMT) drug & herbal terms with `pg_trgm` typo indexes. | Replaced via `scripts/build_tmt_index.py` when official releases update. |
| `pharmacy_stock` | Shop shelf balances (`sku`, `name`, `qty`, `unit`, `stock_min`, `stock_max`, `flagged`). | Seeded from `.xlsx`, edited live in the **Stock** tab. |
| `app_users` | Role-based accounts (`owner` / `staff`) with `scrypt` salted password hashes. | Seeded on first start; authenticated via `/login`. |
