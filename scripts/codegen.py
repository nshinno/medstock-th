"""Interactive CLI utility for recording supplier search flows one portal at a time.

Launches Playwright Codegen for a single user-selected supplier (loading its persisted
storage state from ``.auth/<id>.json`` when available) and writes the resulting
asynchronous Python script to ``recordings/<id>.py`` for adaptation into
``src/medstock/suppliers/`` modules.

Usage: ``python scripts/codegen.py``
"""
import subprocess
import sys
from pathlib import Path

# Resolve local package imports without requiring an editable pip installation.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from medstock.config import RECORDINGS_DIR, SUPPLIERS, login_file, supplier_id  # noqa: E402

LINE = "=" * 60


def recording_file(name: str) -> Path:
    """Return the output transcript path for the specified supplier."""
    return RECORDINGS_DIR / f"{supplier_id(name)}.py"


def record_one(name: str, url: str) -> None:
    """Launch an isolated Playwright Codegen session for a single supplier."""
    RECORDINGS_DIR.mkdir(exist_ok=True)
    state = login_file(name)
    out = recording_file(name)

    print(f"\n{LINE}\n  Recording: {name}\n{LINE}")
    print("  1. A Playwright Codegen window is opening for this supplier.")
    if state.exists():
        print("  2. Your saved login session has been loaded automatically.")
    else:
        print("  2. No saved login found; sign in inside the window if prompted.")
    print("  3. Search for a medicine and open the result/detail view.")
    print("     (Read-only: do NOT click add-to-cart, checkout, or order.)")
    print("  4. Close the browser window when finished to save the recording.\n")

    cmd = [
        sys.executable, "-m", "playwright", "codegen",
        "--target", "python-async",
        "-o", str(out),
    ]
    if state.exists():
        cmd += ["--load-storage", str(state)]
    cmd.append(url)

    subprocess.run(cmd, check=False)
    if out.exists():
        print(f"\n  Saved recording: {out.relative_to(RECORDINGS_DIR.parent)}\n")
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
