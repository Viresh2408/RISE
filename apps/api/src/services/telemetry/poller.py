"""Telemetry poller — Prometheus read-through -> HealthSnapshot aggregates (WS-2).

NO raw time-series in SQL: raw samples live in Prometheus; RISE persists only
AGGREGATES (``HealthSnapshot`` rows) plus query references. Prometheus-down
yields ``status="unavailable"`` with the error recorded — never synthesized
metrics, never invented incidents.
"""

from __future__ import annotations

import logging
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[5]
for _p in (str(_ROOT), str(_ROOT / "packages" / "rise-core"),
           str(_ROOT / "packages" / "mcp-servers" / "mcp-observability")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _prometheus_base() -> str:
    return os.environ.get("PROMETHEUS_URL", "http://localhost:9090").rstrip("/")


def scrape_prometheus(promql: str, *, timeout_s: float = 5.0,
                      client: Any = None) -> dict[str, Any]:
    """Run an instant query against Prometheus; raise on unreachable."""
    import httpx
    url = f"{_prometheus_base()}/api/v1/query"
    close_client = False
    if client is None:
        client = httpx.Client(timeout=timeout_s)
        close_client = True
    try:
        resp = client.get(url, params={"query": promql})
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "success":
            raise RuntimeError(f"Prometheus query status={data.get('status')}")
        return data.get("data", {})
    finally:
        if close_client:
            try:
                client.close()
            except Exception:
                pass


def query_health(project_id: Any, *, service_id: Any = None,
                 promql: str = "up",
                 tenant_id: Any = None,
                 db: Any = None,
                 client: Any = None) -> dict[str, Any]:
    """Scrape Prometheus and build (optionally persist) a HealthSnapshot dict.

    Returns ``{"status": healthy|degraded|unavailable, "summary": {...}}``.
    - Reachable + up==1 for all series -> healthy; any 0 -> degraded.
    - Unreachable -> ``status="unavailable"`` with ``summary={"error": ...}``.
    When ``db`` + ``tenant_id`` are supplied, the aggregate is persisted as a
    ``HealthSnapshot`` row (references + aggregate only, no raw samples).
    """
    from db.models import HealthSnapshot
    try:
        data = scrape_prometheus(promql, client=client)
        series = data.get("result", [])
        if not series:
            status = "unknown"
            summary: dict[str, Any] = {"query": promql, "series_count": 0,
                                       "down_count": 0,
                                       "note": "no series returned"}
        else:
            down = [s for s in series
                    if str((s.get("value") or [None, "1"])[1]) != "1"]
            status = "degraded" if down else "healthy"
            summary = {"query": promql, "series_count": len(series),
                       "down_count": len(down)}
    except Exception as exc:
        logger.warning("telemetry poller: Prometheus unavailable: %s", exc)
        status = "unavailable"
        summary = {"query": promql, "error": f"source unavailable: {exc}"}

    snapshot = {"project_id": str(project_id),
                "service_id": str(service_id) if service_id else None,
                "status": status, "summary": summary,
                "captured_at": datetime.now(timezone.utc).isoformat()}
    if db is not None and tenant_id is not None and status != "unavailable":
        try:
            row = HealthSnapshot(
                id=uuid.uuid4(), tenant_id=tenant_id, project_id=project_id,
                service_id=service_id, status=status, summary=summary)
            db.add(row)
            db.flush()
        except Exception as exc:
            logger.warning("telemetry poller: snapshot persist failed: %s", exc)
    elif db is not None and tenant_id is not None:
        # Persist the honest "unavailable" marker too — absence of telemetry is
        # itself a signal, and an explicit row beats a silent gap.
        try:
            row = HealthSnapshot(
                id=uuid.uuid4(), tenant_id=tenant_id, project_id=project_id,
                service_id=service_id, status=status, summary=summary)
            db.add(row)
            db.flush()
        except Exception as exc:
            logger.warning("telemetry poller: snapshot persist failed: %s", exc)
    return snapshot
