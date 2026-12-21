# MedStock-TH — Step-by-Step Setup Guide

This guide walks you through installing and running **MedStock-TH** from scratch — no prior programming experience required. Everything runs **locally on your computer**; your supplier passwords and pharmacy searches are never uploaded anywhere.

---

## Before You Start (One-Time Installs)

Install these three free tools if you don't already have them:

1. **Google Chrome** — [google.com/chrome](https://www.google.com/chrome/) (recommended for logging into supplier websites)
2. **Miniconda (Python)** — [docs.anaconda.com/miniconda](https://docs.anaconda.com/miniconda/)
3. **Ollama (Local AI Assistant)** — [ollama.com/download](https://ollama.com/download) *(optional if you only want supplier search)*

---

## Step 1 — Download MedStock-TH

Open the **Terminal** app (macOS) or **Anaconda Prompt** (Windows) and run:

```bash
git clone https://github.com/nshinno/medstock-th.git
cd medstock-th
```

---

## Step 2 — Create the Python Environment & Install Packages

Copy and paste these four commands one by one:

```bash
conda create -n medstock-th python=3.12 -y
conda activate medstock-th
pip install -r requirements.txt
python -m playwright install chromium
```

> **Tip:** Every time you open a new Terminal window later, run `conda activate medstock-th` and `cd medstock-th` first.

---

## Step 3 — Set Up the Local AI Model (Ollama)

1. Open the **Ollama** app (or run `ollama serve` in a separate terminal).
2. Pull a local model:

```bash
# Recommended for Thai language (SCB 10X Typhoon)
ollama pull scb10x/typhoon2.5-qwen3-4b

# Lightweight bilingual alternative (~1 GB)
ollama pull qwen2.5:1.5b
```

Check your installed models:

```bash
ollama list
```

You can pull additional models anytime (see [ollama.com/scb10x](https://ollama.com/scb10x) for more Typhoon variants) and switch between them directly inside the web UI.

---

## Step 4 — Configure Your Supplier List

Open `src/medstock/config.py` in any text editor and replace the placeholder entries in `SUPPLIERS` with your own pharmacy supplier portals:

```python
SUPPLIERS: dict[str, str] = {
    "Supplier A": "https://supplier-a.example.com/login",
    "Supplier B": "https://supplier-b.example.com/login",
    "Supplier C": "https://supplier-c.example.com/portal",
}
```

Add or remove suppliers as needed, then save the file.

---

## Step 5 — Save Your Supplier Logins (One-Time per Supplier)

Run:

```bash
python scripts/login_setup.py
```

1. Type the number of a supplier and press **Enter**.
2. A visible browser window opens. Log in normally (password, OTP, or CAPTCHA).
3. Once you see that you are logged in, return to the Terminal and press **Enter** (do **not** close the browser window yourself).
4. Repeat for any other suppliers, then press **Enter** on a blank prompt to finish.

Your login cookies are saved privately inside `.auth/` on your computer only.

---

## Step 6 — Start the Web App

Run:

```bash
fastapi dev src/medstock/web/app.py
```

Open your browser and go to:

**http://127.0.0.1:8000**

- **Search & Compare:** Type one or more medicine names (use **+ Add another medicine** for batches) and click **Search**. Searches run silently in the background (`headless=True`).
- **Assistant:** Switch to **Assistant** via the top-bar switcher (or press `3`), pick your Ollama model in **Preferences**, and ask questions about the latest search results in Thai or English.
- **Theme & Language:** Click your account at the bottom-left of the sidebar to open **Preferences** for Light/Dark mode, EN/TH language, and AI model selection.

To stop the app, press `Ctrl + C` in the Terminal.

---

## Optional — Recording Custom Selectors for a Supplier

If a supplier portal changes its layout (or you add a new supplier), record its search flow once:

```bash
python scripts/codegen.py
```

Select the supplier, type a medicine name and press **Enter** (wait for the results list — do **not** click into a single product), then close the browser. Your session and adapter (`src/medstock/suppliers/<id>.py`) are generated automatically; restart `fastapi dev` to load it.

---

## Optional — Supabase Cache, THIS Terminology & Voice Commands

1. **Supabase PostgreSQL (Fast Cached Search, Stock & History):**
   Create a free project in **Southeast Asia (Singapore)**, copy the **Session pooler** URI, and save it in a local `.env` file (gitignored):
   ```env
   DATABASE_URL=postgresql://postgres.<project-ref>:<password>@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres
   ```
   Then run `python scripts/sync_catalog.py --limit 10` to verify preflight checks and sync.
2. **Official THIS (TMT + TTMT) Autocomplete:**
   Extract the official Thai Medicines Terminology (`TMTRF*`) and Herbal (`MasterTTMT*.xls`) files into `data/reference/`, then build the local SQLite + Supabase index:
   ```bash
   python scripts/build_tmt_index.py
   ```
3. **Thai/English Voice Commands (`paxa-poopeyasr-50m`):**
   Accept the gated model terms at [huggingface.co/paxalabs/paxa-poopeyasr-50m](https://huggingface.co/paxalabs/paxa-poopeyasr-50m) and authenticate once:
   ```bash
   hf auth login
   ```

---

## Troubleshooting

| Problem | Fix |
|---|---|
| **`Sign-in expired` warning in the UI** | Click **Sign in again** directly in the sidebar or warning banner (or re-run `python scripts/login_setup.py`). |
| **`Ollama offline` or empty model list** | Open the Ollama app (or run `ollama serve`), then open **Preferences** and click the **Refresh (↻)** button next to AI Model. |
| **`fastapi: command not found` or `please install fastapi[standard]`** | Make sure you ran `conda activate medstock-th` and `pip install -r requirements.txt`. |
| **Raw `{% if suppliers %}` text appears in the browser** | Do not open `index.html` directly from Finder/Explorer. Always start `fastapi dev src/medstock/web/app.py` and open `http://127.0.0.1:8000`. |
| **`This browser or app may not be secure` (Google Sign-In)** | Google blocks automated browsers from Google OAuth. Use the supplier's standard username/password login instead. |
