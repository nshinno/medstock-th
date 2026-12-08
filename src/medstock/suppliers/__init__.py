"""Supplier adapters. Register each one in ADAPTERS.

To add a supplier:
  1. Record a search with:  python -m playwright codegen <supplier-site>
  2. Create src/medstock/suppliers/<supplier_id>.py with:
        START_URL = "..."   # page with the search box (needs login)
        async def search(page, medicine_name: str) -> list[str]:
            ...             # codegen steps using medicine_name; return card.inner_text() per card
     Read-only only: never click add-to-cart / order / buy.
  3. Register it below. The key must match the supplier id
     (name in lowercase, spaces -> underscores; see src/medstock/config.py).
  4. Add the name and login URL to SUPPLIERS in src/medstock/config.py.
"""

ADAPTERS: dict = {}
