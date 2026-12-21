"""Fast, zero-network unit & integration tests for MedStock-TH core modules and Web API."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from html.parser import HTMLParser

from fastapi.testclient import TestClient

from medstock import agent, collector, config, parsing, search_utils
from medstock.web import app as web_app
from medstock.web.i18n import FORM_LABELS, STOCK_KEYS, TRANSLATIONS, localize_form, localize_unit


# ── parsing.py ───────────────────────────────────────────────────────────────

def test_parse_listing_dosage_forms_and_image_stripping():
    raw = (
        "NIZORAL SHAMPOO 50x6ml.(ซอง)\n"
        "รหัสสินค้า 18911\n"
        "ชื่อตัวยา: ketoconazole\n"
        "หมดอายุ 11/05/2029\n"
        "฿127.00 / ขวด;Bottle\n"
        "IMG: https://cdn.example.com/nizoral.jpg\n"
        "URL: https://www.forte2022korat.com/product/18911"
    )
    row = parsing.parse_listing(raw)
    assert row["raw_item"] == "NIZORAL SHAMPOO 50x6ml.(ซอง)"
    assert row["dosage_form"] == "Solution"
    assert row["price"] == "127.00 ฿"
    assert row["price_num"] == 127.0
    assert row["unit"] == "ขวด;Bottle"
    assert row["image_url"] == "https://cdn.example.com/nizoral.jpg"
    assert row["product_url"] == "https://www.forte2022korat.com/product/18911"
    assert "IMG:" not in row["raw_text"]
    assert "URL:" not in row["raw_text"]
    assert "brand" not in row


def test_supplier_product_fallback_and_xss_guard():
    assert "forte2022korat.com/product?search=SELSUN" in config.supplier_product_fallback_url("forte_2022_korat", "SELSUN")
    assert "jaideepharma.com/?s=SELSUN&post_type=product" in config.supplier_product_fallback_url("jaidee_pharma", "SELSUN")
    assert config.supplier_product_fallback_url("sp_drug", "SELSUN") == "https://spdrug.com/product/list"

    # Malicious javascript: URL must be rejected and replaced by safe fallback URL
    groups = [{
        "medicine": "selsun",
        "rows": [{
            "supplier": "Forte 2022 Korat",
            "raw_item": "SELSUN 60ml",
            "product_url": "javascript:alert(1)",
            "stock": "In stock",
            "price": "127.00 ฿",
            "price_num": 127.0,
        }],
    }]
    loc = web_app._localize_groups(groups, "en", TRANSLATIONS["en"], can_see_price=True)
    assert loc[0]["rows"][0]["product_url"].startswith("https://www.forte2022korat.com/")


def test_parse_price_tiers_multi_unit():
    raw = "AMLOPINE 5mg\nราคาต่อหน่วย: ฿15.75 / แผง;Foil | ฿152.50 / กล่อง (x10) (>=2)"
    tiers = parsing.parse_price_tiers(raw)
    assert len(tiers) == 2
    assert tiers[0]["price_num"] == 15.75
    assert tiers[0]["volume"] == 1
    assert tiers[1]["price_num"] == 152.50
    assert tiers[1]["volume"] == 10
    assert tiers[1]["min_qty"] == 2


def test_classify_expiry_thresholds():
    today = date.today()
    assert parsing.classify_expiry((today - timedelta(days=5)).isoformat()) == "expired"
    assert parsing.classify_expiry((today + timedelta(days=60)).isoformat()) == "critical"
    assert parsing.classify_expiry((today + timedelta(days=240)).isoformat()) == "warn"
    assert parsing.classify_expiry((today + timedelta(days=500)).isoformat()) == "ok"
    assert parsing.classify_expiry("9999-99-99") == "ok"


def test_dosage_form_inhaler_and_solution():
    assert parsing.extract_dosage_form("ยาดมผสมสมุนไพรตราหงส์ไทย 10กรัม") == "Spray"
    assert parsing.extract_dosage_form("แอลกอฮอล์ 70% ศิริบัญชา 450ml") == "Solution"
    assert parsing.extract_dosage_form("SELSUN 60ml") == "Solution"


# ── search_utils.py ──────────────────────────────────────────────────────────

def test_lasa_formulation_safety_and_tiers():
    tiers = search_utils.build_search_tiers("BETNOVATE-N CREAM 15G.")
    assert tiers[0] == "BETNOVATE-N CREAM 15G."
    assert "BETNOVATE-N" in tiers
    assert tiers[-1] == "BETNOVATE"

    assert search_utils.classify_match("BETNOVATE CREAM 15G", "BETNOVATE-N CREAM 15G") == "variant_match"
    assert search_utils.classify_match("BETNOVATE-N CREAM 15G", "BETNOVATE CREAM 15G") == "variant_match"
    assert search_utils.classify_match("BETNOVATE-N CREAM 15G", "BETNOVATE-N CREAM 15gm") == "exact_match"


def test_relevance_guard_rejects_unrelated_default_catalog():
    assert search_utils.is_relevant("SELSUN 60ml", "SELSUN 60ml.(FEZ)")
    assert not search_utils.is_relevant("SELSUN 60ml", "PARACETAMOL 500mg 100's")


# ── config.py ────────────────────────────────────────────────────────────────

def test_supplier_canonical_names_and_schedule_states():
    assert config.supplier_id("SP Drug") == "sp_drug"
    assert config.supplier_name("sp_drug") == "SP Drug"
    assert config.supplier_name("Sp Drug") == "SP Drug"

    # Monday 10:00 -> Forte (Mon/Wed/Fri 14:00) is open_today
    mon_morning = datetime(2026, 12, 21, 10, 0)
    sched_open = config.supplier_schedule("forte_2022_korat", "en", now=mon_morning)
    assert sched_open["cutoff_state"] == "open_today"

    # Monday 15:00 -> Forte 14:00 cutoff passed
    mon_afternoon = datetime(2026, 12, 21, 15, 0)
    sched_passed = config.supplier_schedule("forte_2022_korat", "en", now=mon_afternoon)
    assert sched_passed["cutoff_state"] == "passed_today"

    # Tuesday 10:00 -> Forte next cutoff is upcoming (Wed)
    tue_morning = datetime(2026, 12, 22, 10, 0)
    sched_up = config.supplier_schedule("forte_2022_korat", "en", now=tue_morning)
    assert sched_up["cutoff_state"] == "upcoming"


# ── agent.py ─────────────────────────────────────────────────────────────────

def test_agent_reports_all_tied_lowest_suppliers_and_redacts_staff_prices():
    snap = {
        "query": "selsun",
        "timestamp": "18/12 13:57",
        "rows": [
            {"supplier": "Forte 2022 Korat", "raw_item": "SELSUN 60ml", "stock": "In stock", "price": "127.00 ฿", "price_num": 127.0, "unit": "Bottle", "expiry": "11/05/2029", "expiry_key": "2029-05-11"},
            {"supplier": "SP Drug", "raw_item": "SELSUN 60ml", "stock": "In stock", "price": "127.00 ฿", "price_num": 127.0, "unit": "Box", "expiry": "06/05/2029", "expiry_key": "2029-05-06"},
        ],
        "groups": [{
            "medicine": "selsun",
            "rows": [
                {"supplier": "Forte 2022 Korat", "raw_item": "SELSUN 60ml", "stock": "In stock", "price": "127.00 ฿", "price_num": 127.0, "unit": "Bottle", "expiry": "11/05/2029", "expiry_key": "2029-05-11"},
                {"supplier": "SP Drug", "raw_item": "SELSUN 60ml", "stock": "In stock", "price": "127.00 ฿", "price_num": 127.0, "unit": "Box", "expiry": "06/05/2029", "expiry_key": "2029-05-06"},
            ],
        }],
        "warnings": [],
    }
    owner_summary, _ = agent._summarize_snapshot(snap, can_see_price=True)
    assert owner_summary is not None
    med = owner_summary["medicines"][0]
    assert med["lowest_in_stock_suppliers"] == ["Forte 2022 Korat", "SP Drug"]
    assert med["lowest_in_stock_price"] == "127.00 ฿"

    staff_summary, _ = agent._summarize_snapshot(snap, can_see_price=False)
    assert staff_summary is not None
    staff_med = staff_summary["medicines"][0]
    assert staff_med["lowest_in_stock_price"] is None
    assert staff_med["lowest_in_stock_suppliers"] == []
    assert all("price" not in opt for opt in staff_med["top_options"])


# ── i18n.py ──────────────────────────────────────────────────────────────────

def test_i18n_en_th_key_parity_and_localizers():
    assert set(TRANSLATIONS["en"]) == set(TRANSLATIONS["th"])
    assert set(FORM_LABELS["en"]) == set(FORM_LABELS["th"])
    for key in STOCK_KEYS.values():
        assert key in TRANSLATIONS["en"] and key in TRANSLATIONS["th"]
    assert localize_unit("ขวด;Bottle", "en") == "Bottle"
    assert localize_unit("ขวด;Bottle", "th") == "ขวด"
    assert localize_unit("ก.1ขวด", "en") == "Box · 1 Bottle"
    assert localize_form("Solution", "en") == "Solution"


# ── collector.py ─────────────────────────────────────────────────────────────

def test_collector_loop_detection_and_readonly_safety():
    loop = asyncio.new_event_loop()
    try:
        assert collector._loop_supports_subprocess(loop) is True
    finally:
        loop.close()

    try:
        import uvloop
        uv = uvloop.new_event_loop()
        try:
            assert collector._loop_supports_subprocess(uv) is True
        finally:
            uv.close()
    except ImportError:
        pass


# ── web/app.py ───────────────────────────────────────────────────────────────

def test_web_app_routes_and_context_bridge_consistency(monkeypatch):
    monkeypatch.setattr(web_app.db, "is_configured", lambda: False)

    async def _mock_models():
        return ["qwen2.5:1.5b"]

    monkeypatch.setattr(web_app.llm, "list_models", _mock_models)

    client = TestClient(web_app.app)

    r_home = client.get("/")
    assert r_home.status_code == 200
    assert 'id="assistant-context"' in r_home.text
    assert "view-switcher" in r_home.text

    r_login = client.get("/login")
    assert r_login.status_code == 200

    r_new = client.post("/api/session/new")
    assert r_new.status_code == 200
    assert 'id="assistant-context" hx-swap-oob="true" class="context-bridge"' in r_new.text

    r_sug = client.get("/api/suggest?q=para")
    assert r_sug.status_code == 200
    assert "items" in r_sug.json()


def test_rendered_html_has_no_duplicate_ids_or_attributes(monkeypatch):
    monkeypatch.setattr(web_app.db, "is_configured", lambda: False)

    async def _mock_models():
        return ["qwen2.5:1.5b"]

    monkeypatch.setattr(web_app.llm, "list_models", _mock_models)

    class _Checker(HTMLParser):
        def __init__(self):
            super().__init__()
            self.ids: dict[str, int] = {}
            self.issues: list[str] = []

        def handle_starttag(self, tag, attrs):
            seen: set[str] = set()
            for k, v in attrs:
                if k in seen:
                    self.issues.append(f"L{self.getpos()[0]}: dup attr {k!r} on <{tag}>")
                seen.add(k)
                if k == "id" and v:
                    if v in self.ids:
                        self.issues.append(f"L{self.getpos()[0]}: dup id {v!r} (first L{self.ids[v]})")
                    self.ids[v] = self.getpos()[0]

    client = TestClient(web_app.app)
    for url in ("/", "/login"):
        res = client.get(url)
        assert res.status_code == 200
        chk = _Checker()
        chk.feed(res.text)
        assert not chk.issues, f"{url} HTML issues: {chk.issues}"
