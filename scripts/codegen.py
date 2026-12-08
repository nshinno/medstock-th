"""Record searches for ALL your suppliers at once with Playwright codegen.

1. Log in first:  python scripts/login_setup.py
2. Run:           python scripts/codegen.py
   One browser window opens per supplier in SUPPLIERS, already logged in.
3. In each window, search for a medicine by hand. Do NOT click cart/order/buy.
4. Close each window when done. Recordings are saved to recordings/<supplier_id>.py
5. Turn them into adapters (see src/medstock/suppliers/__init__.py).
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from medstock.config import RECORDINGS_DIR, SUPPLIERS, login_file, supplier_id  # noqa: E402


def main() -> None:
    if not SUPPLIERS:
        print("No suppliers yet. Add them to SUPPLIERS in src/medstock/config.py.")
        return
    RECORDINGS_DIR.mkdir(exist_ok=True)
    procs = []
    for name, url in SUPPLIERS.items():
        state = login_file(name)
        cmd = [sys.executable, "-m", "playwright", "codegen", "--target", "python-async",
               "-o", str(RECORDINGS_DIR / f"{supplier_id(name)}.py")]
        if state.exists():
            cmd += ["--load-storage", str(state)]
        else:
            print(f"Note: no saved login for {name}; log in inside its window.")
        procs.append(subprocess.Popen(cmd + [url]))
        print(f"Opened window for {name}")
    print("\nClose each window when you are finished recording.")
    for p in procs:
        p.wait()
    print(f"Done. Recordings are in {RECORDINGS_DIR}")


if __name__ == "__main__":
    main()
