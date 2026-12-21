# MedStock-TH

A local-first, read-only medicine stock, price comparison, and grounded AI advisory platform for independent pharmacies in Thailand — powered by deterministic Playwright automation, Supabase PostgreSQL caching, official **THIS** (*Thai Medicines Terminology*) indexing, local **Ollama** reasoning, and **Paxa PoopeyASR** Thai voice commands.

---

## Documentation

| Guide | Audience | Contents |
|---|---|---|
| [**Setup Guide**](docs/SETUP_GUIDE.md) | First-time users & pharmacy owners | Step-by-step installation, supplier login capture, optional Supabase / THIS TMT / voice setup |
| [**Codebase Guide**](docs/CODEBASE_GUIDE.md) | Developers & portfolio reviewers | End-to-end Mermaid flowcharts, complete file-by-file reference, and PostgreSQL schema |
| [**Architecture & Safety**](docs/ARCHITECTURE.md) | Engineers & security reviewers | System diagram, read-only network guardrails, frontend ↔ backend transport, and search pipeline |
| [**AI Engineering Roadmap**](docs/AI_ROADMAP.md) | AI/ML reviewers | Milestone plan for claim verification, ablation benchmarks, and hybrid SKU → TMT entity resolution |

---

## Key Capabilities

- **Concurrent Multi-Supplier Comparison:** Query one or multiple medicines across authenticated B2B portals headlessly, with per-medicine tabs, dosage-form quick filters (`Tablet`, `Syrup`, `Cream`…), Supplier & Unit checkbox filters, multi-column sorting, short-expiry risk cues (`Expired`, `< 6m`, `< 1y`), and expandable inline raw-card drawers.
- **Deterministic Tiered Fallback & LASA Safety:** Steps through exact query → size/form stripped → core stem, discarding default-catalog noise and separating distinct strengths or LASA formulations (e.g., `BETNOVATE` ≠ `BETNOVATE-N`) under a verification divider.
- **Pharmacy Stock & Reorder Management:** Dedicated **Stock** tab backed by Supabase (`pharmacy_stock`), supporting `.xlsx` import, status pills (`Out`, `Low`, `Flagged`), zero-jump inline quantity/flag updates, column sorting, and 1-click or multi-select batch comparison.
- **Official THIS (TMT + TTMT) Autocomplete:** Indexes 29,498 official modern and Thai herbal drug terms into local SQLite FTS5 (`1–15 ms`) and Supabase `pg_trgm`, blended with personal stock lists and clickable *"Did you mean"* recovery chips.
- **Grounded Local Pharmacy AI + Thai Voice:** Deterministic Python pre-computation (`agent.py`) feeds verified stock, price, supplier cutoff, expiry, and THIS TMT facts into local **Ollama** (`temperature: 0.2`, multi-turn memory, `Sources:` chips), paired with local **Paxa PoopeyASR (50M int8)** voice commands with domain vocabulary boosting.
- **Role-Based Access & Read-Only Guardrails:** Signed `HttpOnly` cookie auth (`Owner` vs. `Staff` with server-side wholesale price redaction) and network-level Playwright route interception blocking `/cart`, `/order`, `/checkout`, `/buy`, and non-allowlisted `POST` requests.

---

## Architecture & Tech Stack

MedStock-TH uses a **server-rendered, no-build-step architecture**:

- **FastAPI + Jinja2** serve the primary shell and HTML partials directly from Python.
- **HTMX** handles server round-trips (search, stock import, history, language switching, supplier re-login, AI chat) with out-of-band (`hx-swap-oob`) synchronization across panes.
- **Alpine.js** manages zero-latency client state (tabs, facet filters, multi-column sorting, inline raw-card drawers, theme toggle, autocomplete, and Web Audio WAV voice capture).
- **Playwright, PostgreSQL, Ollama, & PoopeyASR** run strictly on the backend — the LLM never controls the browser or mutates supplier state.

See [**Architecture & Safety**](docs/ARCHITECTURE.md#frontend--backend-communication) for the full diagram and endpoint map.

| Layer | Technologies |
|---|---|
| Backend & Persistence | FastAPI, Jinja2, Pydantic, HTTPX, PostgreSQL / Supabase (`psycopg 3`), SQLite FTS5 |
| Frontend | HTMX, Alpine.js, Tailwind CSS, Lenis, Marked + DOMPurify, Web Audio API |
| Browser Automation | Playwright (Async Python, headless, read-only route interception) |
| Local AI & Speech | Ollama (`scb10x/typhoon2.5-qwen3-4b` / `qwen2.5:1.5b`), Paxa Labs `paxa-poopeyasr-50m` (`int8`) |

---

## Quick Start

```bash
# 1. Clone and create Python environment
git clone https://github.com/nshinno/medstock-th.git
cd medstock-th
conda create -n medstock-th python=3.12 -y
conda activate medstock-th
pip install -r requirements.txt
python -m playwright install chromium

# 2. (Optional) Pull a local Ollama model for the Pharmacy Advisor
ollama pull scb10x/typhoon2.5-qwen3-4b   # Recommended for Thai (SCB 10X Typhoon)
# Lightweight alternative (~1 GB): ollama pull qwen2.5:1.5b

# 3. Capture manual supplier logins (stored privately in .auth/)
python scripts/login_setup.py

# 4. Launch the local Web UI (or run `pytest` to verify core tests)
fastapi dev src/medstock/web/app.py
```

Open **http://127.0.0.1:8000** (or **/login** for role-based sign-in).

---

## Roadmap

See [**docs/AI_ROADMAP.md**](docs/AI_ROADMAP.md) for the active AI Engineering milestones:
- **Milestone 1:** Voice command integration (`paxa-poopeyasr-50m`) & verification.
- **Milestone 2:** Post-generation numeric & LASA claim verifier (`verifier.py`).
- **Milestone 3:** Automated 3-way ablation benchmark (`evals/`) measuring hallucination & LASA safety.
- **Milestone 4:** Hybrid multilingual SKU → official **THIS TMT** entity resolution (`pgvector` + deterministic verifier).
