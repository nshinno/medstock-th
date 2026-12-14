"""Daily morning catalog sync with preflight supplier health checks and Supabase persistence.

Workflow:
  1. Checks every configured supplier's session health first and prints a status table.
  2. Clears stale rows in Supabase for any supplier that is Expired / Offline / Not linked
     (so pharmacists never see outdated yesterday prices).
  3. Batch-scrapes the local medicine catalog (``StockBal_MinMax.xlsx``) for all active
     suppliers using a shared read-only browser, then atomically replaces each supplier's
     listings in Supabase.

Usage:
  python scripts/sync_catalog.py                  # Interactive preflight + full catalog sync
  python scripts/sync_catalog.py --yes            # Non-interactive (for morning cron / launchd)
  python scripts/sync_catalog.py --limit 10       # Quick test with first 10 catalog items
  python scripts/sync_catalog.py --check-only     # Only print supplier status table
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from playwright.async_api import async_playwright  # noqa: E402

from medstock import catalog, collector, db  # noqa: E402
from medstock.config import SUPPLIERS, supplier_id  # noqa: E402
from medstock.parsing import parse_listing  # noqa: E402
from medstock.search_utils import dedup_key  # noqa: E402
from medstock.suppliers import ADAPTERS  # noqa: E402

LINE = "=" * 64


def _display_name(sid: str) -> str:
    for name in SUPPLIERS:
        if supplier_id(name) == sid:
            return name
    return sid.replace("_", " ").title()


def _print_status_table(results: list[collector.SupplierResult]) -> None:
    print(f"\n{LINE}\n  MedStock Supplier Preflight Status\n{LINE}")
    for r in results:
        name = _display_name(r.supplier)
        badge = {
            collector.OK: "[OK]      Active",
            collector.AUTH_EXPIRED: "[EXPIRED] Sign-in expired",
            collector.NOT_SET_UP: "[NO AUTH] Not linked",
            collector.ERROR: "[OFFLINE] Error",
        }.get(r.status, r.status)
        detail = f" — {r.message}" if r.status != collector.OK and r.message else ""
        print(f"  {name:<22} {badge}{detail}")
    print(LINE)


async def run_sync(args: argparse.Namespace) -> int:
    """Execute preflight session checks, clear failed suppliers, and sync active portals in parallel."""
    if not db.is_configured():
        print("ERROR: DATABASE_URL is not set. Add it to .env first.")
        return 1

    db.init_schema()

    target_ids = sorted(ADAPTERS.keys())
    print("Checking supplier sessions before sync...")
    preflight = await collector.preflight_check(target_ids)
    _print_status_table(preflight)

    active = [r.supplier for r in preflight if r.status == collector.OK]
    failed = [r for r in preflight if r.status != collector.OK]

    if args.check_only:
        return 0 if not failed else 2

    if failed and not args.yes:
        print("\nSome suppliers are not active. Their old prices will be cleared (no stale data).")
        ans = input("Continue syncing active suppliers? [Y/n]: ").strip().lower()
        if ans == "n":
            print("Cancelled. Run scripts/login_setup.py (or click Sign in in the Web UI) first.")
            return 0

    # Strict fresh-only policy: clear stale rows for any failed/expired supplier immediately.
    for r in failed:
        st = "expired" if r.status == collector.AUTH_EXPIRED else (
            "no_auth" if r.status == collector.NOT_SET_UP else "error"
        )
        db.clear_supplier_on_failure(r.supplier, _display_name(r.supplier), st, r.message)

    if not active:
        print("\nNo active suppliers to sync.")
        return 1

    queries = catalog.load_catalog()
    if args.limit and args.limit > 0:
        queries = queries[: args.limit]
    if not queries:
        print("No medicines found in StockBal_MinMax.xlsx.")
        return 1

    print(f"\nSyncing {len(queries)} medicine(s) in parallel across {len(active)} active supplier(s)...")
    print(f"Polite pacing: 1 tab per supplier, {args.delay:.1f}s–{args.delay + args.jitter:.1f}s random delay between queries.\n")
    t0 = time.perf_counter()

    async def _sync_one(browser, sid: str) -> tuple[str, str, int]:
        name = _display_name(sid)

        def _progress(idx: int, total: int, q: str, count: int) -> None:
            if idx == 1 or idx % 10 == 0 or idx == total:
                print(f"  [{name:<18}] {idx:3d}/{total} · {count:4d} rows · {q[:32]}", flush=True)

        status, pairs, msg = await collector.sync_supplier_batch(
            browser, sid, queries, delay_s=args.delay, delay_jitter=args.jitter, on_progress=_progress
        )
        if status != collector.OK:
            st = "expired" if status == collector.AUTH_EXPIRED else "error"
            db.clear_supplier_on_failure(sid, name, st, msg)
            print(f"  [{name:<18}] FAILED ({status}): {msg} — cleared stale rows.", flush=True)
            return name, status, 0

        parsed_rows: list[dict] = []
        seen: set[tuple[str, str, str, str, str]] = set()
        for raw, query_term in pairs:
            parsed = parse_listing(raw)
            key = dedup_key(sid, parsed)
            if key in seen:
                continue
            seen.add(key)
            parsed_rows.append({"query_term": query_term, **parsed})

        db.replace_supplier_listings(sid, name, parsed_rows)
        print(f"  [{name:<18}] SAVED {len(parsed_rows)} fresh listing(s) to Supabase.", flush=True)
        return name, collector.OK, len(parsed_rows)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            summary = await asyncio.gather(*[_sync_one(browser, sid) for sid in active])
        finally:
            await browser.close()

    elapsed = time.perf_counter() - t0
    total_saved = sum(n for _, _, n in summary)
    print(f"\n{LINE}\n  Done in {elapsed:.1f}s · {total_saved} total listings saved to Supabase.\n{LINE}")
    return 0


def main() -> None:
    """Parse CLI arguments and launch the asynchronous catalog synchronization workflow."""
    parser = argparse.ArgumentParser(description="Preflight check and daily parallel Supabase sync for MedStock-TH.")
    parser.add_argument("--yes", "-y", action="store_true", help="Skip interactive confirmation prompt.")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of catalog items (for testing).")
    parser.add_argument("--delay", type=float, default=0.8, help="Minimum delay (s) between queries per supplier.")
    parser.add_argument("--jitter", type=float, default=0.8, help="Random extra delay (0..jitter s) to mimic human pacing.")
    parser.add_argument("--check-only", action="store_true", help="Run preflight status check only.")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run_sync(args)))


if __name__ == "__main__":
    main()
