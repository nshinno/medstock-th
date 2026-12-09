"""Registry of deterministic, read-only supplier search adapters.

Adapter contract:
  Each module registered in ``ADAPTERS`` must define:
    - ``START_URL: str`` — authenticated search entry URL.
    - ``async def search(page: Page, medicine_name: str) -> list[str]`` — executes
      a read-only query and returns raw ``inner_text()`` strings for matched cards.
"""
from medstock.suppliers import (
    forte_2022_korat,
    jaidee_pharma,
    pks_online,
    sp_drug,
    vm_drug,
)

ADAPTERS = {
    "forte_2022_korat": forte_2022_korat,
    "vm_drug": vm_drug,
    "sp_drug": sp_drug,
    "jaidee_pharma": jaidee_pharma,
    "pks_online": pks_online,
}
