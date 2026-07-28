"""
Inventory Management reporting suite.

Every report is a thin folder (``utils.py`` + ``views.py``) that builds a
declarative *section spec*; the shared engine in :mod:`.base` renders that spec
to both a PDF (new-tab inline) and an Excel workbook (live formulas + native
charts), so all reports look and behave identically.
"""
