# MedStock-TH

A local-first, read-only medicine price and stock comparison platform for independent pharmacies in Thailand, paired with a grounded local Ollama assistant.

---

## Documentation

| Guide | Audience | Contents |
|---|---|---|
| [**Setup Guide**](docs/SETUP_GUIDE.md) | Pharmacy owners & first-time users | Plain-language installation from scratch, supplier login setup, and troubleshooting |
| [**Codebase Guide**](docs/CODEBASE_GUIDE.md) | Maintainers & contributors | Visual flowcharts, complete file-by-file reference, and Supabase schema overview |
| [**Architecture & Safety**](docs/ARCHITECTURE.md) | Developers & reviewers | System diagram, read-only network guardrails, tiered fallback pipeline, and endpoint map |

---

## Key Features

- **Concurrent Multi-Supplier Comparison:** Query one or multiple medicines simultaneously across authenticated B2B pharmacy portals in headless mode, organized into per-medicine tabs with multi-column sorting, supplier checkbox filtering, and normalized `฿` pricing.
- **Deterministic Tiered Fallback & Variant Safety:** Automatically recovers zero-hit queries by stepping through exact input → size/form-stripped query → core drug stem, filtering unrelated default-catalog rows and separating distinct strengths or formulations under a verification divider when **Extended search** is enabled.
- **Local Catalog Autocomplete:** Zero-dependency prefix, substring, and fuzzy typo suggestions loaded from an optional local Excel stock sheet (`StockBal_MinMax.xlsx`).
- **Pharmacy-First Bilingual Interface (`EN` / `TH`):** Flicker-free HTMX language switching, localized packaging units, Light/Dark theme toggle, and persisted search history (`data/history.json`) with instant table restoration.
- **Grounded Local AI Assistant:** Local Ollama Q&A (`scb10x/typhoon2.1-gemma3-4b` recommended for Thai, or `qwen2.5:1.5b`) grounded strictly in the active comparison snapshot, with live model switching.
- **Read-Only by Construction:** Network-level route interception blocks all transactional endpoints (`/cart`, `/order`, `/checkout`, `/buy`) and non-allowlisted non-`GET` requests. Credentials and business data remain local and excluded via `.gitignore`.

---

## Installation

### Prerequisites
- **Python 3.10+** (Conda or `venv`)
- **Google Chrome** (recommended for manual supplier login capture)
- **Ollama** (optional, for the local Assistant tab)

### Setup & Run

```bash
# 1. Clone the repository
git clone https://github.com/nshinno/medstock-th.git
cd medstock-th

# 2. Create an isolated environment and install dependencies
conda create -n medstock-th python=3.12 -y
conda activate medstock-th
pip install -r requirements.txt
python -m playwright install chromium

# 3. (Optional) Pull a local Ollama model
ollama pull scb10x/typhoon2.1-gemma3-4b   # Recommended for Thai (SCB 10X Typhoon)
# Lightweight alternative (~1 GB): ollama pull qwen2.5:1.5b

# 4. Capture manual supplier logins (stored locally in .auth/)
python scripts/login_setup.py

# 5. Launch the local Web UI
fastapi dev src/medstock/web/app.py
```

Open **http://127.0.0.1:8000** in your browser.

---

## Architecture & Tech Stack

MedStock-TH uses a **server-rendered, no-build-step architecture** — no separate React/Node frontend or REST-to-SPA state sync is required:

- **FastAPI + Jinja2** serve the main shell and HTML partials directly from Python.
- **HTMX** connects user actions (search, history restore, language switch, AI chat) to FastAPI endpoints and swaps returned HTML fragments — including out-of-band (`hx-swap-oob`) updates for live supplier health badges, the summary panel, and the Assistant context banner.
- **Alpine.js** handles instant client-side state (tabs, multi-column sorting, supplier checkboxes, theme toggle, autocomplete keyboard navigation), fetching JSON from `/api/suggest`.
- **Playwright & Ollama** run strictly on the backend: FastAPI runs headless read-only supplier adapters concurrently and sends only the active result snapshot to local Ollama (`http://localhost:11434`).

For the full system diagram, endpoint map, and safety invariants, see [**Architecture & Safety**](docs/ARCHITECTURE.md#frontend--backend-communication).

| Layer | Technologies |
|---|---|
| Backend | FastAPI, Jinja2, Pydantic, HTTPX, Python stdlib (`difflib`, `zipfile`, `xml.etree`) |
| Frontend | HTMX, Alpine.js, Tailwind CSS, Lenis, Marked + DOMPurify |
| Browser Automation | Playwright (Async Python, headless, read-only route interception) |
| Local AI | Ollama (`http://localhost:11434`) |

---

## Roadmap

- **Milestone 1 (Complete):** Manual session capture, read-only concurrent collector, tiered fallback & variant safety, per-card extraction, local catalog autocomplete, bilingual Web UI, and grounded Ollama assistant.
- **Stage 2 (Planned):** SQLite Thai Medical Terminology (TMT) normalization for standardized cross-supplier SKU matching and per-unit price indexing.
