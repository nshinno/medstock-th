# MedStock-TH

Local, read-only medicine stock and price comparator for Thai pharmacy owners, paired with a grounded local Ollama assistant.

> **New to Python or Terminal?** Follow the plain-language, step-by-step guide in [**docs/SETUP_GUIDE.md**](docs/SETUP_GUIDE.md).

---

## Why MedStock-TH

Pharmacy owners often check 4–5 B2B supplier portals manually to compare stock availability, promotions, and delivery times. MedStock-TH automates **read-only** lookups using deterministic Playwright sessions and summarizes results with a **local LLM (Ollama)** — keeping supplier logins and business data strictly on your machine.

### Core Guardrails
- **Deterministic Read-Only Collector:** Network-level route interception aborts every non-`GET` request and any URL containing `/cart`, `/order`, `/checkout`, or `/buy`. It never adds items to a cart or places orders.
- **No LLM Browser Control:** Playwright runs deterministic per-supplier adapters; the local LLM only answers questions grounded in the latest comparison snapshot.
- **Local-First Privacy:** Saved sessions (`.auth/`), recordings (`recordings/`), and business data stay local and are excluded by `.gitignore`.

---

## Architecture

```mermaid
flowchart LR
    UI["Local Web UI<br/>(Jinja2 + HTMX + Alpine.js + Tailwind)"]
    API["FastAPI Backend<br/>(src/medstock/web/app.py)"]
    COL["Playwright Collector<br/>(Headless, GET-only Blocker)"]
    AUTH[".auth/*.json<br/>(Manual Sessions)"]
    SUP["Supplier Portals<br/>(Concurrent Adapters)"]
    LLM["Local Ollama<br/>(http://localhost:11434)"]

    UI <--> API
    API --> COL
    AUTH --> COL
    COL <--> SUP
    API <--> LLM
```

---

## Quickstart (Developers)

```bash
# 1. Create environment and install dependencies
conda create -n medstock-th python=3.12 -y
conda activate medstock-th
pip install -r requirements.txt
python -m playwright install chromium

# 2. (Optional) Pull a local Ollama model for the Assistant tab
ollama pull scb10x/typhoon2.1-gemma3-4b  # Recommended for Thai (SCB 10X Typhoon)
# or lightweight alternative: ollama pull qwen2.5:1.5b

# 3. Save manual supplier logins into .auth/
python scripts/login_setup.py

# 4. Start the local Web UI
fastapi dev src/medstock/web/app.py
```

Open **http://127.0.0.1:8000** in your browser.

---

## Features

- **Search & Compare:** Query one or multiple medicines concurrently across configured suppliers, inspect collapsible per-supplier execution traces (`collector.search`), compare stock/price/ETA in a hairline table, and flag expired logins (`AUTH_EXPIRED`) gracefully.
- **Assistant (Local Ollama):** Chat grounded in the live comparison snapshot, with live model switching (`GET /api/models`), `localStorage` model persistence, and immediate thinking feedback.
- **Session History & Inspector:** Clickable session history with per-item/bulk deletion, live snapshot metadata, and Light/Dark theme switching.
- **Interactive CLI Helpers:** One-by-one `scripts/login_setup.py` (manual login/OTP/CAPTCHA capture) and `scripts/codegen.py` (authenticated Playwright Codegen recorder).

---

## Project Structure

```text
docs/
  SETUP_GUIDE.md            Step-by-step non-technical installation & setup handbook
  DESIGN-vercel.md          UI design system reference
scripts/
  login_setup.py            Interactive CLI to save manual supplier logins (.auth/)
  codegen.py                Interactive CLI to record supplier search flows (one at a time)
src/medstock/
  config.py                 Repository paths, SUPPLIERS registry, and Ollama config
  collector.py              Async Playwright runner + read-only network safety blocker
  parsing.py                Heuristic listing parser (Stage 2 TMT normalization hook)
  llm.py                    Async Ollama client grounded in the live search snapshot
  suppliers/                Per-supplier read-only adapters + per-card extraction (_base.py)
  web/
    app.py                  FastAPI routes (/, /api/search, /api/chat, /api/models, /api/history)
    templates/              Jinja2 + HTMX + Alpine.js + Tailwind templates
    static/                 Theme CSS, vendored Lenis smooth scroll, client JS
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| Browser Automation | Playwright (Async Python, headless, network-level route guard) |
| Backend | FastAPI, Pydantic, HTTPX |
| Frontend | Jinja2, HTMX, Alpine.js, Tailwind CSS, Lenis |
| Local AI | Ollama (`qwen2.5:1.5b` default, switchable in UI) |

---

## Roadmap

- **Milestone 1 (Complete):** Manual Playwright session capture, read-only concurrent collector, per-card extraction, 3-pane local Web UI, and local Ollama Q&A integration.
- **Stage 2 (Planned):** SQLite Thai Medical Terminology (TMT) normalization for exact cross-supplier SKU matching and unit-price comparison.
