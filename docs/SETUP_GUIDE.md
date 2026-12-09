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
ollama pull scb10x/typhoon2.1-gemma3-4b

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

- **Search & Compare:** Type one or more medicine names (use **+ Add medicine** for batches) and click **Search**. Searches run silently in the background (`headless=True`).
- **Assistant:** Switch to the **Assistant** tab, pick your Ollama model, and ask questions about the latest search results in Thai or English.
- **Theme Switch:** Use the toggle in the top-right corner to switch between Light and Dark mode.

To stop the app, press `Ctrl + C` in the Terminal.

---

## Optional — Recording Custom Selectors for a Supplier

If a supplier's search box or product list needs custom selectors after you log in:

```bash
python scripts/codegen.py
```

1. Pick one supplier from the menu.
2. Search for a medicine in the opened window (do **not** click cart, checkout, or order).
3. Close the browser window — the recording is saved to `recordings/<supplier_id>.py`.
4. Copy the search steps and product card selector into `src/medstock/suppliers/<supplier_id>.py`.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| **`Login expired` warning in the UI** | Re-run `python scripts/login_setup.py` and sign in to that supplier again. |
| **`Ollama offline` in the right panel** | Open the Ollama app (or run `ollama serve`), then click the **Refresh (↻)** button next to the model dropdown. |
| **`fastapi: command not found` or `please install fastapi[standard]`** | Make sure you ran `conda activate medstock-th` and `pip install -r requirements.txt`. |
| **Raw `{% if suppliers %}` text appears in the browser** | Do not open `index.html` directly from Finder/Explorer. Always start `fastapi dev src/medstock/web/app.py` and open `http://127.0.0.1:8000`. |
| **`This browser or app may not be secure` (Google Sign-In)** | Google blocks automated browsers from Google OAuth. Use the supplier's standard username/password login instead. |
