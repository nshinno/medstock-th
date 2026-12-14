"""Interactive CLI utility for recording supplier search flows one portal at a time.

Launches Playwright Codegen for a single user-selected supplier (loading its persisted
storage state from ``.auth/<id>.json`` when available), writes the raw recording to
``recordings/<id>.py``, and automatically generates a parameterized, read-only adapter
in ``src/medstock/suppliers/<id>.py`` using ``extract_items(page)``.

Usage: ``python scripts/codegen.py``
"""
import re
import subprocess
import sys
from pathlib import Path

# Resolve local package imports without requiring an editable pip installation.
ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "src"))

from medstock.config import AUTH_DIR, RECORDINGS_DIR, SUPPLIERS, login_file, supplier_id  # noqa: E402
from medstock.suppliers import ADAPTERS  # noqa: E402

SUPPLIERS_DIR = ROOT_DIR / "src" / "medstock" / "suppliers"
LINE = "=" * 60

# Matches recorded `.fill("...")` or `.fill('...')` calls to parameterize with `medicine_name`.
FILL_LITERAL_RE = re.compile(r'\.fill\((["\'])(?:\\.|(?!\1).)*\1\)')
GOTO_URL_RE = re.compile(r'await page\.goto\((["\'])(.*?)\1')
LOGIN_FIELD_RE = re.compile(r'password|passwd|username|user_?name|email|login|signin|รหัสผ่าน|ชื่อผู้ใช้', re.I)


def recording_file(name: str) -> Path:
    """Return the output transcript path for the specified supplier."""
    return RECORDINGS_DIR / f"{supplier_id(name)}.py"


def start_url_for(name: str, fallback_url: str, has_auth: bool) -> str:
    """Prefer the authenticated portal START_URL when a saved session exists."""
    if has_auth:
        adapter = ADAPTERS.get(supplier_id(name))
        if adapter and getattr(adapter, "START_URL", None):
            return adapter.START_URL
    return fallback_url


def build_adapter_source(name: str, recording_text: str, default_url: str) -> tuple[str, bool]:
    """Convert a raw Playwright Codegen script into a parameterized supplier adapter.

    Returns ``(source_code, parameterized_ok)``. Uses the last non-login ``.fill(...)``
    call as the search input so accidental login steps during recording don't hijack
    ``medicine_name``.
    """
    start_url = default_url
    raw_steps: list[str] = []

    for raw_line in recording_text.splitlines():
        line = raw_line.strip()
        if not line.startswith("await page.") or line == "await page.close()":
            continue
        # Capture the first non-login goto as START_URL and omit duplicate initial navigation.
        m_goto = GOTO_URL_RE.search(line)
        if m_goto and not raw_steps:
            if "/login" not in m_goto.group(2).lower():
                start_url = m_goto.group(2)
            continue
        # Drop any login-form interactions if the user had to sign in during recording.
        if LOGIN_FIELD_RE.search(line):
            continue
        raw_steps.append(line)

    # Parameterize the LAST recorded `.fill("...")` call (the actual search box, not an earlier field).
    fill_indices = [i for i, ln in enumerate(raw_steps) if FILL_LITERAL_RE.search(ln)]
    parameterized = False
    if fill_indices:
        target_idx = fill_indices[-1]
        raw_steps[target_idx] = FILL_LITERAL_RE.sub(".fill(medicine_name)", raw_steps[target_idx], count=1)
        parameterized = True

    steps = [f"    {ln}" for ln in raw_steps]
    body = "\n".join(steps) if steps else "    pass"
    source = (
        f'"""Auto-generated read-only search adapter for {name}."""\n'
        "from playwright.async_api import Page\n\n"
        "from medstock.suppliers._base import extract_items\n\n"
        f'START_URL = "{start_url}"\n\n\n'
        "async def search(page: Page, medicine_name: str) -> list[str]:\n"
        f'    """Execute a read-only medicine search on {name} and return per-card inner_text()."""\n'
        f"{body}\n"
        '    await page.wait_for_load_state("domcontentloaded")\n'
        "    await page.wait_for_timeout(1500)\n"
        "    return await extract_items(page)\n"
    )
    return source, parameterized


def generate_adapter(name: str, rec_path: Path, default_url: str) -> None:
    """Write a parameterized adapter in ``src/medstock/suppliers/<id>.py`` from a recording."""
    sid = supplier_id(name)
    adapter_path = SUPPLIERS_DIR / f"{sid}.py"
    if adapter_path.exists():
        ans = input(f"  Overwrite existing adapter src/medstock/suppliers/{sid}.py? [y/N]: ").strip().lower()
        if ans != "y":
            print("  Kept existing adapter unchanged.\n")
            return
    source, parameterized = build_adapter_source(name, rec_path.read_text(encoding="utf-8"), default_url)
    adapter_path.write_text(source, encoding="utf-8")
    print(f"  Generated adapter: src/medstock/suppliers/{sid}.py")
    if not parameterized:
        print("  WARNING: No search box typing (.fill) was detected in your recording!")
        print("           Re-record and type a medicine name into the search box, then press Enter.")
    print("  Next step: restart `fastapi dev src/medstock/web/app.py` to load the updated adapter.\n")


def record_one(name: str, url: str) -> None:
    """Launch an isolated Playwright Codegen session and auto-generate its supplier adapter."""
    AUTH_DIR.mkdir(exist_ok=True)
    RECORDINGS_DIR.mkdir(exist_ok=True)
    state = login_file(name)
    out = recording_file(name)
    has_auth = state.exists()
    target_url = start_url_for(name, url, has_auth)

    print(f"\n{LINE}\n  Recording: {name}\n{LINE}")
    print(f"  Opening: {target_url}")
    if has_auth:
        print("  1. Your saved login session has been loaded automatically.")
    else:
        print("  1. No saved login found; sign in inside the window (it will be saved automatically).")
    print("  2. Type a medicine name in the search box and press Enter (or click Search).")
    print("     WAIT for the results list — do NOT click into a single product or add-to-cart.")
    print("  3. Close the browser window when finished to save and generate the adapter.\n")

    cmd = [
        sys.executable, "-m", "playwright", "codegen",
        "--target", "python-async",
        "--save-storage", str(state),
        "-o", str(out),
    ]
    if Path("/Applications/Google Chrome.app").exists():
        cmd += ["--channel", "chrome"]
    if has_auth:
        cmd += ["--load-storage", str(state)]
    cmd.append(target_url)

    subprocess.run(cmd, check=False)
    if out.exists():
        print(f"\n  Saved recording: {out.relative_to(ROOT_DIR)}")
        generate_adapter(name, out, target_url)
    else:
        print(f"\n  No recording file was created for {name}.\n")


def print_menu(names: list[str]) -> None:
    """Display configured suppliers alongside their authentication and recording status."""
    print(f"\n{LINE}\n  MedStock - Record supplier search flows (one at a time)\n{LINE}")
    for i, name in enumerate(names, 1):
        rec = "[x] recorded" if recording_file(name).exists() else "[ ] pending "
        auth = "auth ok" if login_file(name).exists() else "no auth"
        print(f"  {i}. {name:<22} {rec}   ({auth})")
    print("\n  Type a number to record that supplier,")
    print("  or press Enter (leave blank) when you are finished.")


def main() -> None:
    """Run the interactive single-supplier recording loop until terminated by the user."""
    names = list(SUPPLIERS)
    if not names:
        print("No suppliers yet. Open src/medstock/config.py and add them to SUPPLIERS.")
        return
    try:
        while True:
            print_menu(names)
            choice = input("\n  Your choice: ").strip()
            if choice == "":
                break
            if choice.isdigit() and 1 <= int(choice) <= len(names):
                name = names[int(choice) - 1]
                record_one(name, SUPPLIERS[name])
            else:
                print(f"\n  Please type a number from 1 to {len(names)}, or press Enter to finish.")
    except (KeyboardInterrupt, EOFError):
        print()
    print(f"\n  Finished. Recordings are stored in {RECORDINGS_DIR}\n")


if __name__ == "__main__":
    main()
