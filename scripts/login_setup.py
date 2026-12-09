"""Interactive CLI utility for capturing manual Playwright authentication sessions.

Launches a visible browser context so users can complete passwords, OTP challenges,
or CAPTCHAs manually, then persists cookies and local storage to ``.auth/<id>.json``
for subsequent headless read-only collection.

Usage: ``python scripts/login_setup.py``
"""
import sys
from pathlib import Path

# Resolve local package imports without requiring an editable pip installation.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from playwright.sync_api import sync_playwright  # noqa: E402

from medstock.config import AUTH_DIR, SUPPLIERS, login_file  # noqa: E402

LINE = "=" * 56


def open_browser(p):
    """Launch system Google Chrome when available; fall back to bundled Chromium."""
    try:
        return p.chromium.launch(channel="chrome", headless=False)
    except Exception:
        return p.chromium.launch(headless=False)


def save_login(name: str, url: str) -> None:
    """Open an isolated browser context for manual login and serialize its storage state."""
    AUTH_DIR.mkdir(exist_ok=True)
    print(f"\n{LINE}\n  Logging in to: {name}\n{LINE}")
    print("  Step 1. A browser window is opening. Please wait a moment.")
    print("  Step 2. Log in there as you normally do")
    print("          (password, OTP code, or 'I am not a robot' are all fine).")
    print("  Step 3. When you can see you are logged in, come back to THIS window.")
    print("  Step 4. Press Enter here. Do not close the browser window yourself.\n")
    try:
        with sync_playwright() as p:
            browser = open_browser(p)
            context = browser.new_context()
            context.new_page().goto(url)
            input("  >>> Press Enter here once you are logged in... ")
            context.storage_state(path=str(login_file(name)))
            browser.close()
    except Exception as e:
        print(f"\n  Sorry, the login for {name} was NOT saved.")
        print("  (The browser may have been closed early, or the website did not open.)")
        print(f"  Technical detail: {type(e).__name__}")
        print("  Please choose it from the list and try again.\n")
        return
    print(f"\n  Done! Your login for {name} is saved on this computer only.\n")


def print_menu(names: list[str]) -> None:
    """Display configured suppliers alongside their persisted session status."""
    print(f"\n{LINE}\n  MedStock - Save your supplier logins\n{LINE}")
    for i, n in enumerate(names, 1):
        status = "[x] saved" if login_file(n).exists() else "[ ] not saved yet"
        print(f"  {i}. {n:<25} {status}")
    print("\n  Type a number to log in to that supplier,")
    print("  or just press Enter (leave it blank) when you are finished.")


def main() -> None:
    """Run the interactive supplier selection loop until terminated by the user."""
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
                save_login(name, SUPPLIERS[name])
            else:
                print(f"\n  Please type a number from 1 to {len(names)}, or press Enter to finish.")
    except (KeyboardInterrupt, EOFError):
        print()
    print("\n  All finished. Next step: start the web page (see README.md).\n")


if __name__ == "__main__":
    main()
