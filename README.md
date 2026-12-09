# MedStock-TH

Local, read-only medicine stock and price comparator for pharmacy owners.  
Uses deterministic Playwright sessions to check configured suppliers concurrently and displays results in a local FastAPI Web UI.

> **Read-only safety:** Every browser context aborts all non-`GET` requests and any URL containing `/cart`, `/order`, `/checkout`, or `/buy`. It never adds items to a cart or places orders.

---

## 1. Prerequisites

- **Python 3.10+** (Conda or `venv`)
- **Google Chrome** (recommended for supplier login setup; falls back to bundled Chromium)

## 2. Install

Create and activate an environment (example using Conda):

```bash
conda create -n medstock-th python=3.12 -y
conda activate medstock-th
```

Install Python packages and Playwright's Chromium browser:

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

## 3. Configure Suppliers

Open `src/medstock/config.py` and add your suppliers to `SUPPLIERS`:

```python
SUPPLIERS: dict[str, str] = {
    "My Supplier": "https://supplier.example.com/login",
}
```

Each supplier's internal ID is its name in lowercase with spaces replaced by underscores (e.g., `"My Supplier"` → `my_supplier`).

## 4. Save Supplier Logins (One-Time Setup)

Run the login helper:

```bash
python scripts/login_setup.py
```

1. Pick a supplier by number.
2. A visible browser window opens. Log in manually (password, OTP, or CAPTCHA).
3. Return to the terminal and press **Enter** to save the session to `.auth/<supplier_id>.json`.
4. Press **Enter** on a blank prompt when finished.

If a supplier session expires later, the Web UI flags it as `Login expired` — re-run `scripts/login_setup.py` for that supplier.

## 5. Record & Register a Supplier Search Adapter

Record your search flow using your saved login:

```bash
python scripts/codegen.py
```

1. Pick a supplier by number to open a single Playwright Codegen window.
2. Search for a medicine by hand and open the result/detail view (do **not** click cart/order/buy).
3. Close the window; the async recording is saved to `recordings/<supplier_id>.py`, and the menu returns so you can record the next supplier or press **Enter** to finish.
4. Create `src/medstock/suppliers/<supplier_id>.py` exporting `START_URL` and `async def search(page, medicine_name: str) -> list[str]` returning raw listing card `inner_text()`.
5. Register the module in `ADAPTERS` inside `src/medstock/suppliers/__init__.py`.

## 6. Start the Local Web UI

```bash
fastapi dev src/medstock/web/app.py
```

Open **http://127.0.0.1:8000** in your browser.

- **Search & Compare:** Search one or more medicines with quantities, inspect per-supplier execution traces, and compare stock, price/promo, and delivery ETA.
- **Assistant Q&A (Local Ollama):** Chat grounded in the latest supplier snapshot. Make sure Ollama is running (`ollama serve`) and at least one model is pulled (e.g. `ollama pull llama3.2`). You can override defaults with `OLLAMA_URL` and `OLLAMA_MODEL`.
- **Theme Switch:** Toggle between Light and Dark mode in the top-right header.

---

## Project Structure

```text
scripts/
  login_setup.py        Save manual supplier logins into .auth/
  codegen.py            Interactive Playwright codegen recorder (one supplier at a time)
src/medstock/
  config.py             Paths and SUPPLIERS dictionary
  collector.py          Async Playwright runner + read-only network blocker
  parsing.py            Raw listing card parser (Stage 2 TMT hook)
  suppliers/            Per-supplier search adapters (registered in __init__.py)
  web/
    app.py              FastAPI routes (/ , /api/search , /api/chat)
    templates/          Jinja2 + HTMX + Alpine.js + Tailwind templates
    static/             CSS, Lenis smooth scroll, client JS
```

## Privacy

`.auth/`, `recordings/`, `data/`, `.env*`, and Playwright outputs are excluded in `.gitignore` so login cookies and pharmacy data stay local to your machine.
