"""Deterministic, read-only asynchronous supplier collector built on Playwright.

Safety invariant: every browser context registers a network-level route interceptor that
aborts all non-GET HTTP methods and any request whose URL path matches transactional
substrings, preventing unintended state mutations (e.g., cart or order submission).
"""
import asyncio
import random
import sys
import threading
from collections.abc import Coroutine
from dataclasses import dataclass, field
from typing import Any, TypeVar

from playwright.async_api import Browser, Route, async_playwright

from medstock.config import AUTH_DIR
from medstock.search_utils import build_search_tiers, is_relevant
from medstock.suppliers import ADAPTERS

_T = TypeVar("_T")
_PW_LOOP_LOCK = threading.Lock()
_PW_LOOP: asyncio.AbstractEventLoop | None = None


def _loop_supports_subprocess(loop: asyncio.AbstractEventLoop) -> bool:
    """Return False when the active loop cannot spawn subprocesses (e.g., Windows SelectorEventLoop)."""
    # Non-BaseEventLoop implementations (e.g. uvloop.Loop on macOS/Linux) implement subprocess_exec natively.
    fn = getattr(type(loop), "_make_subprocess_transport", None)
    return fn is not asyncio.BaseEventLoop._make_subprocess_transport


def _get_playwright_loop() -> asyncio.AbstractEventLoop:
    """Start a single persistent daemon thread with a subprocess-capable loop for Playwright."""
    global _PW_LOOP
    with _PW_LOOP_LOCK:
        if _PW_LOOP is not None and not _PW_LOOP.is_closed():
            return _PW_LOOP
        ready = threading.Event()
        holder: dict[str, asyncio.AbstractEventLoop] = {}

        def _worker() -> None:
            loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            holder["loop"] = loop
            ready.set()
            loop.run_forever()

        threading.Thread(target=_worker, name="medstock-playwright-loop", daemon=True).start()
        ready.wait()
        _PW_LOOP = holder["loop"]
        return _PW_LOOP


async def run_on_playwright_loop(coro: Coroutine[Any, Any, _T]) -> _T:
    """Run a Playwright coroutine on a subprocess-capable loop (fixes Windows `fastapi dev` SelectorEventLoop)."""
    try:
        running = asyncio.get_running_loop()
        run_here = running is _PW_LOOP or _loop_supports_subprocess(running)
        fut = None if run_here else asyncio.run_coroutine_threadsafe(coro, _get_playwright_loop())
    except BaseException:
        coro.close()
        raise
    if run_here:
        return await coro
    assert fut is not None
    return await asyncio.wrap_future(fut, loop=running)

# Path segments associated with state-mutating e-commerce actions; blocked unconditionally.
BLOCKED_WORDS = ("/cart", "/order", "/checkout", "/buy")
# Explicit allowlist of verified read-only catalog search POST endpoints (never transactional).
ALLOWED_READ_POSTS = (
    "https://spdrug.com/api/product/list",
    "https://spdrug.com/api/product/count",
)
# URL heuristics used to detect session expiration via authentication redirects.
LOGIN_HINTS = ("/login", "/signin", "/sign-in", "/sign_in", "/sso", "/auth")

# Terminal execution status codes returned per supplier.
OK = "OK"
AUTH_EXPIRED = "AUTH_EXPIRED"
NOT_SET_UP = "NOT_SET_UP"
ERROR = "ERROR"

LOGIN_EXPIRED_MESSAGE = "Login expired. Please log in again."


@dataclass
class SupplierResult:
    """Structured outcome of a single supplier query execution."""

    supplier: str
    status: str
    items: list[str] = field(default_factory=list)  # Raw inner_text() payloads per listing card.
    matched_items: list[tuple[str, str]] = field(default_factory=list)  # (raw_text, matched_query)
    tried_queries: list[str] = field(default_factory=list)
    message: str = ""


def configured_suppliers() -> list[str]:
    """Enumerate registered supplier identifiers possessing a persisted storage-state file."""
    if not AUTH_DIR.exists():
        return []
    return sorted(p.stem for p in AUTH_DIR.glob("*.json") if p.stem in ADAPTERS)


async def _safety_blocker(route: Route) -> None:
    """Enforce read-only execution by aborting transactional URLs and non-allowlisted non-GET requests."""
    req = route.request
    url = req.url.lower().split("?")[0]
    if any(w in url for w in BLOCKED_WORDS):
        await route.abort()
    elif req.method != "GET" and url not in ALLOWED_READ_POSTS:
        await route.abort()
    else:
        await route.continue_()


async def _looks_like_login(page) -> bool:
    """Heuristically determine whether the current document represents an authentication gate."""
    url = page.url.lower()
    if any(h in url for h in LOGIN_HINTS):
        return True
    try:
        if await page.locator("input[type=password]:visible").count() > 0:
            return True
        if await page.locator("form input[type=password]").count() > 0:
            return True
    except Exception:
        return False
    return False


async def _run_one(
    browser: Browser,
    supplier_id: str,
    medicine_name: str,
    extended_search: bool = False,
) -> SupplierResult:
    """Execute a single supplier adapter with deterministic tiered fallback and fault containment."""
    state = AUTH_DIR / f"{supplier_id}.json"
    adapter = ADAPTERS.get(supplier_id)
    if adapter is None:
        return SupplierResult(supplier_id, ERROR, message="No search recipe for this supplier yet.")
    if not state.exists():
        return SupplierResult(supplier_id, NOT_SET_UP,
                              message="Not logged in yet. Run scripts/login_setup.py.")
    tiers = build_search_tiers(medicine_name) or [medicine_name]
    context = await browser.new_context(storage_state=str(state))
    page = None
    try:
        await context.route("**/*", _safety_blocker)  # applies to every tab/popup
        page = await context.new_page()
        page.set_default_timeout(20_000)
        await page.goto(adapter.START_URL, wait_until="domcontentloaded", timeout=25_000)
        if await _looks_like_login(page):
            return SupplierResult(supplier_id, AUTH_EXPIRED, message=LOGIN_EXPIRED_MESSAGE)

        items: list[str] = []
        matched_items: list[tuple[str, str]] = []
        tried: list[str] = []
        for tier_query in tiers:
            tried.append(tier_query)
            raw_found = await adapter.search(page, tier_query)
            # Filter out unrelated default-catalog rows returned by portals on zero-hit queries.
            found = [raw for raw in raw_found if is_relevant(medicine_name, raw.splitlines()[0] if raw else "", raw)]
            if found:
                items.extend(found)
                matched_items.extend((raw, tier_query) for raw in found)
                if not extended_search:
                    break
        return SupplierResult(
            supplier_id, OK, items=items, matched_items=matched_items, tried_queries=tried,
        )
    except Exception as e:
        # A failed search on a login page means the session expired, not a broken supplier.
        if page is not None and await _looks_like_login(page):
            return SupplierResult(supplier_id, AUTH_EXPIRED, message=LOGIN_EXPIRED_MESSAGE)
        return SupplierResult(supplier_id, ERROR,
                              message=f"Could not read this supplier's results ({type(e).__name__}).")
    finally:
        await context.close()


async def _check_one(browser: Browser, supplier_id: str) -> SupplierResult:
    """Verify whether a supplier's saved session is still authenticated without scraping."""
    state = AUTH_DIR / f"{supplier_id}.json"
    adapter = ADAPTERS.get(supplier_id)
    if adapter is None:
        return SupplierResult(supplier_id, ERROR, message="No adapter configured.")
    if not state.exists():
        return SupplierResult(supplier_id, NOT_SET_UP, message="Not logged in yet.")
    context = await browser.new_context(storage_state=str(state))
    page = None
    try:
        await context.route("**/*", _safety_blocker)
        page = await context.new_page()
        page.set_default_timeout(20_000)
        await page.goto(adapter.START_URL, wait_until="domcontentloaded", timeout=25_000)
        await page.wait_for_timeout(800)
        if await _looks_like_login(page):
            return SupplierResult(supplier_id, AUTH_EXPIRED, message=LOGIN_EXPIRED_MESSAGE)
        return SupplierResult(supplier_id, OK, message="Active")
    except Exception as e:
        if page is not None and await _looks_like_login(page):
            return SupplierResult(supplier_id, AUTH_EXPIRED, message=LOGIN_EXPIRED_MESSAGE)
        return SupplierResult(supplier_id, ERROR, message=f"Connection error ({type(e).__name__}).")
    finally:
        await context.close()


async def _preflight_check_impl(ids: list[str]) -> list[SupplierResult]:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            return list(await asyncio.gather(*[_check_one(browser, s) for s in ids]))
        finally:
            await browser.close()


async def preflight_check(supplier_ids: list[str] | None = None) -> list[SupplierResult]:
    """Concurrently verify authentication status across all target suppliers."""
    ids = supplier_ids or list(ADAPTERS)
    return await run_on_playwright_loop(_preflight_check_impl(ids))


async def sync_supplier_batch(
    browser: Browser,
    supplier_id: str,
    queries: list[str],
    delay_s: float = 0.8,
    delay_jitter: float = 0.8,
    on_progress=None,
) -> tuple[str, list[tuple[str, str]], str]:
    """Batch-scrape ``queries`` for one supplier reusing a single read-only browser context."""
    state = AUTH_DIR / f"{supplier_id}.json"
    adapter = ADAPTERS.get(supplier_id)
    if adapter is None:
        return ERROR, [], "No adapter configured."
    if not state.exists():
        return NOT_SET_UP, [], "Not logged in yet."

    context = await browser.new_context(storage_state=str(state))
    page = None
    collected: list[tuple[str, str]] = []
    try:
        await context.route("**/*", _safety_blocker)
        page = await context.new_page()
        page.set_default_timeout(20_000)
        await page.goto(adapter.START_URL, wait_until="domcontentloaded", timeout=25_000)
        if await _looks_like_login(page):
            return AUTH_EXPIRED, [], LOGIN_EXPIRED_MESSAGE

        total = len(queries)
        for idx, query in enumerate(queries, 1):
            tiers = build_search_tiers(query) or [query]
            for tier_query in tiers:
                try:
                    raw_found = await adapter.search(page, tier_query)
                except Exception:
                    if await _looks_like_login(page):
                        return AUTH_EXPIRED, [], LOGIN_EXPIRED_MESSAGE
                    raw_found = []
                found = [
                    raw for raw in raw_found
                    if is_relevant(query, raw.splitlines()[0] if raw else "", raw)
                ]
                if found:
                    collected.extend((raw, query) for raw in found)
                    break
            if on_progress:
                on_progress(idx, total, query, len(collected))
            if delay_s > 0:
                await asyncio.sleep(delay_s + random.uniform(0.0, max(0.0, delay_jitter)))
        return OK, collected, ""
    except Exception as e:
        if page is not None and await _looks_like_login(page):
            return AUTH_EXPIRED, [], LOGIN_EXPIRED_MESSAGE
        return ERROR, [], f"Sync failed ({type(e).__name__})."
    finally:
        await context.close()


async def _search_all_impl(
    medicine_name: str,
    ids: list[str],
    extended_search: bool = False,
) -> list[SupplierResult]:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            tasks = [_run_one(browser, s, medicine_name, extended_search=extended_search) for s in ids]
            return list(await asyncio.gather(*tasks))
        finally:
            await browser.close()


async def search_all(
    medicine_name: str,
    supplier_ids: list[str] | None = None,
    extended_search: bool = False,
) -> list[SupplierResult]:
    """Dispatch read-only searches concurrently across target suppliers under a shared browser."""
    ids = supplier_ids or list(ADAPTERS)
    return await run_on_playwright_loop(_search_all_impl(medicine_name, ids, extended_search=extended_search))


if __name__ == "__main__":
    import sys
    for r in asyncio.run(search_all(" ".join(sys.argv[1:]) or "paracetamol")):
        print(r)
