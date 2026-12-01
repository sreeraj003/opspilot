"""Data export and report generation (Module 16).

Exports are built only from persisted, re-authorized OpsPilot artifacts: a
Module 12 execution result, a Module 13 business answer and Module 15
visualization configurations. No endpoint accepts SQL, rows or chart data from
the client. See docs/EXPORTS.md.

Layout::

    config.py      limits and the administrator-adjustable export settings
    schemas.py     Pydantic request and response models
    sources.py     loads and authorizes what an export contains (ExportContent)
    formatting.py  company locale, currency and timezone for cells and dates
    generators/    CSV, XLSX and PDF writers and the chart renderer (PNG)
    storage.py     the controlled file store (random names, no paths from input)
    service.py     ExportService: create, status, download, history, cancel, cleanup
    runner.py      background generation and the periodic cleanup sweep
"""
