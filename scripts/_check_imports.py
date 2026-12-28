# -*- coding: utf-8 -*-
import importlib

mods = ["uvicorn", "fastapi", "sqlalchemy", "redis", "qdrant_client", "langgraph"]
for m in mods:
    try:
        mod = importlib.import_module(m)
        print("OK ", m, getattr(mod, "__version__", ""))
    except Exception as e:
        print("MISS", m, type(e).__name__, str(e)[:80])
