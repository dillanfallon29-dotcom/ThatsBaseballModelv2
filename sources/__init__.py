"""Data-source modules. Each module owns one external source and exposes a
small set of functions that return plain Python dicts / pandas DataFrames.
The orchestrator (slate.py) calls them and assembles the per-game record."""
