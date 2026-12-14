# MedStock-TH — AI Engineer Portfolio Roadmap & To-Do List

A structured, milestone-driven checklist to turn **MedStock-TH** from a working pharmacy comparator into an **AI Engineer portfolio flagship** backed by measurable benchmarks, neuro-symbolic safety guardrails, and bilingual Thai/English ML pipelines.

---

## Completed Foundation

- [x] **Read-Only Playwright Collector (`src/medstock/collector.py`):** Headless async collection across Forte 2022 Korat, SP Drug, and Jaidee Pharma with network-level blocking on `/cart`, `/order`, `/checkout`, `/buy`.
- [x] **Deterministic Tiered Fallback & LASA Guardrail (`src/medstock/search_utils.py`):** 3-tier query fallback, relevance filter, deduplication, and formulation safety (`BETNOVATE` ≠ `BETNOVATE-N`).
- [x] **Supabase Persistence & Parallel Sync (`src/medstock/db.py`, `scripts/sync_catalog.py`):** Daily cached listings, preflight session checks, stale clearing on failure, search history, and pharmacy stock management.
- [x] **Official THIS Terminology Autocomplete (`scripts/build_tmt_index.py`, `src/medstock/catalog.py`):** 29,498 official Thai TMT & TTMT terms indexed in local SQLite FTS5 (`1–15 ms`) and Supabase `this_medicine_terminology` (`pg_trgm`).
- [x] **Structured Grounded Pharmacy Agent (`src/medstock/agent.py`, `src/medstock/llm.py`):** Deterministic Python pre-computation for local Ollama (`Typhoon` / `Qwen`), low-temperature grounding (`0.15`), multi-turn memory, Staff price redaction, and `Verified from:` chips.
- [x] **Local Thai/English Voice ASR (`src/medstock/voice.py`):** Paxa Labs `paxa-poopeyasr-50m` (`int8`, ~57 MB) with 69 pharmacy boost words and 16 kHz Web Audio WAV capture.

---

## Milestone 1 — Finish & Verify Voice Command Integration

- [x] Accept gated repo terms at [paxalabs/paxa-poopeyasr-50m](https://huggingface.co/paxalabs/paxa-poopeyasr-50m) and authenticate via `hf auth login`.
- [ ] Test the Assistant microphone button with 3 Thai & English pharmacy voice queries (e.g., *"วันนี้ควรสั่งซื้อยาอะไรบ้าง"*, *"เช็คราคาพาราเซตามอล"*).
- [ ] *(Optional upgrade)* Add a **Voice-to-Action Intent Router** so speaking *"เช็คราคาออกซิโนส"* can directly trigger a price search or stock lookup.
- [ ] Commit & push `voice.py` and UI changes to `main`.

---

## Milestone 2 — Post-Generation Claim Verifier *(Core Novelty #1)*

> **Goal:** Make a compact local 4B model (`Typhoon2.5-4B`) achieve near-0% numerical hallucination and 100% LASA safety by verifying generated claims deterministically before display.

- [ ] Create `src/medstock/verifier.py`:
  - Extract every `฿` price, expiry date (`DD/MM/YYYY`), stock count, and supplier name from Ollama's draft response.
  - Cross-check each extracted claim against the `[DATA:*]` ground-truth JSON produced by `agent.py`.
  - Detect LASA formulation conflation (e.g., conflating `BETNOVATE` with `BETNOVATE-N` or mixing `10s Foil` with `100s Bottle` prices).
- [ ] Wire a single-pass self-correction loop in `llm.py`: if `verifier.py` flags an ungrounded price or LASA violation, append a strict correction prompt and retry once (max 1 retry).
- [ ] Display a crisp **`Claims verified`** (or **`Warning: unverified claim`**) badge on every Assistant turn in `partials/chat.html`.
- [ ] Add unit tests verifying the verifier catches synthetic hallucinated prices, swapped suppliers, and LASA merges.

---

## Milestone 3 — Automated Ablation Benchmark (`evals/`) *(Portfolio Proof)*

> **Goal:** Prove quantitatively that your **Neuro-Symbolic + Verified RAG** architecture beats a naive LLM wrapper on real noisy Thai pharmacy data.

- [ ] Build `evals/pharmacy_golden.json` (30–40 labeled Thai + English test cases):
  - Cheapest in-stock selection & net promo unit economics (`ซื้อ 10 แถม 2`).
  - LASA safety traps (`BETNOVATE` vs `BETNOVATE-N`, `120mg/5ml` vs `250mg/5ml`).
  - Short-expiry clearance traps (`< 6m` / `ขายขาด` vs slightly pricier long-expiry lot).
  - Out-of-stock / missing-data refusal (must refuse to invent prices).
  - Role-based access control test (`Staff` role must never leak wholesale prices).
- [ ] Build `scripts/eval_agent.py` to run a **3-way architectural ablation** across `qwen2.5:1.5b` and `scb10x/typhoon2.5-qwen3-4b`:
  1. **Baseline:** Raw scraped supplier text → LLM directly.
  2. **+ Structured Pre-Computation & THIS TMT Grounding** (`agent.py`).
  3. **+ Post-Generation Claim Verifier** (`verifier.py`).
- [ ] Measure & log to `evals/results.md`:
  - **Numerical Hallucination Rate (%)**
  - **LASA Safety Pass Rate (%)**
  - **Refusal Accuracy on Missing Data (%)**
  - **End-to-End Latency (p50 / p95 seconds)**
- [ ] *(Bonus)* Run a **Voice ASR Ablation** measuring Thai/English drug Word Error Rate (WER) on PoopeyASR **without** vs. **with** your pharmacy boost vocabulary.

---

## Milestone 4 — Hybrid SKU → THIS TMT Entity Resolution *(Core Novelty #2)*

> **Goal:** Solve a genuine bilingual healthcare ML problem: mapping messy cross-supplier titles (`OXYNOSE 0.05% (ADULTS) 10 ML.` vs `OXYNOSE SPRAY 0.05% 10ml [ชุมชน]`) to a single canonical official **THIS TMT ID** with 0% LASA conflation.

- [ ] Create a 50-SKU labeled golden dataset (`evals/sku_tmt_golden.json`) from real Forte, SP Drug, and Jaidee Pharma listings mapped to official `TMTID(TPU)` / `TMTID(GPU)` codes.
- [ ] Enable `pgvector` in Supabase and embed official `this_medicine_terminology` entries using a multilingual model (`BAAI/bge-m3` or `intfloat/multilingual-e5-small`).
- [ ] Implement a **2-stage Hybrid Entity Resolver (`src/medstock/entity_resolver.py`)**:
  - **Stage 1 (Recall):** Hybrid BM25/trigram + dense vector Top-10 retrieval (Reciprocal Rank Fusion).
  - **Stage 2 (Precision / LASA Guardrail):** Deterministic strength, salt/suffix (`-N`, `CR`, `SR`), and dosage-form verification.
- [ ] Benchmark **Lexical-only vs. Dense-only vs. Hybrid + LASA Guardrail** on Top-1 Accuracy, Top-5 Recall, and LASA False-Merge Rate.
- [ ] Persist resolved `tmt_id` on `supplier_listings` so identical medicines across suppliers can be grouped canonically.

---

## Milestone 5 — Production Polish & Portfolio Packaging

- [ ] Enforce the full **Owner vs. Staff RBAC matrix** strictly on backend & UI (hide raw supplier cards, supplier re-login, stock delete/import, and AI price access for `staff`).
- [ ] *(Optional)* Add **Supplier Rules & PO Draft Tracker** (`supplier_rules` table: free-shipping minimum, credit terms, return policy + per-supplier LINE/Excel export).
- [ ] *(Optional)* Add **Hybrid PDF RAG (`pgvector` + RRF)** for Thai GPP regulations, drug leaflets, or supplier policy PDFs with page citations.
- [ ] Update `README.md` with:
  - **Ablation Benchmark Table** (Milestone 3 results)
  - **SKU → THIS TMT Entity Resolution Table** (Milestone 4 results)
  - Architecture diagram + clean Light/Dark screenshots or short demo GIF.
