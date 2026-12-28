"""Qdrant client singleton for the knowledge service.

Reads connection settings from environment variables so no config object needs
to be threaded through callers:

    QDRANT_URL      — full URL, e.g. ``http://localhost:6333``  (default)
    QDRANT_API_KEY  — optional; omit for unauthenticated local dev
"""

from __future__ import annotations

import os
from functools import lru_cache

from qdrant_client import QdrantClient


@lru_cache(maxsize=1)
def get_qdrant_client() -> QdrantClient:
    """Return a cached Qdrant client configured from environment variables.

    The cache is process-scoped.  In tests that need a fresh client (e.g. after
    monkey-patching env vars) call ``get_qdrant_client.cache_clear()`` first.
    """
    url = os.getenv("QDRANT_URL", "http://localhost:6333")
    raw_key = (os.getenv("QDRANT_API_KEY") or "").strip()
    # Placeholder copied from .env.example must not be sent — qdrant-client
    # warns "Api key is used with an insecure connection" when any key is
    # sent over plain http. Local dev runs unauthenticated, so drop it.
    if not raw_key or raw_key.lower().startswith("your_") or raw_key.lower().endswith("_here"):
        api_key = None
    else:
        api_key = raw_key
    timeout = float(os.getenv("QDRANT_TIMEOUT", "10.0"))

    return QdrantClient(url=url, api_key=api_key, timeout=timeout)

