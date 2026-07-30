"""
Bulk upload for the inventory master data (UoM, categories, sub-categories, items).

Each spec module registers its own spec instance on import, and each viewset
imports the spec it drives. Since `inventory_management/urls.py` imports the
viewsets, registration happens naturally as routes are wired — nothing here needs
to import anything, and no `AppConfig.ready()` hook is involved.
"""
