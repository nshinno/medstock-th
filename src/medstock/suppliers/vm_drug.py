"""Read-only search adapter for VM Drug."""
from playwright.async_api import Page

from medstock.suppliers._base import generic_search

START_URL = "https://www.vmdrug.co.th/portal"


async def search(page: Page, medicine_name: str) -> list[str]:
    """Execute a read-only medicine query on VM Drug.

    Replace ``generic_search`` with site-specific selectors after recording a
    logged-in search via ``python scripts/codegen.py``.
    """
    return await generic_search(page, medicine_name)
