"""Auto-generated read-only search adapter for Jaidee Pharma."""
from playwright.async_api import Page

from medstock.suppliers._base import extract_items

START_URL = "https://jaideepharma.com/shop/"


async def search(page: Page, medicine_name: str) -> list[str]:
    """Execute a read-only medicine search on Jaidee Pharma and return per-card inner_text()."""
    await page.get_by_placeholder("ค้นหาสินค้า,บริษัท,ชื่อยาสามัญ").click()
    await page.get_by_placeholder("ค้นหาสินค้า,บริษัท,ชื่อยาสามัญ").fill(medicine_name)
    await page.get_by_placeholder("ค้นหาสินค้า,บริษัท,ชื่อยาสามัญ").press("Enter")
    await page.wait_for_load_state("domcontentloaded")
    await page.wait_for_timeout(1500)
    return await extract_items(page)
