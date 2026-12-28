"""Multi-signal correlation engine (WS-3).

Groups simultaneous runtime signals (e.g. API 5xx + DB timeout + DB CPU high)
into ONE evidence-based incident candidate. Correlation of *concurrent* signals
is deliberately separate from past-incident similarity (similarity_engine).

Honesty rules:
- Confidence is DERIVED from the inputs (signal count, source diversity,
  topology proximity) — never hardcoded, never a static claim.
- A single signal still produces a valid single-signal incident; multiple
  signals are not required.
- No I/O here: pure function over caller-supplied signals + topology.
"""

from __future__ import annotations

import logging
from collections import deque
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

SeverityLiteral = Literal["SEV1", "SEV2", "SEV3", "SEV4"]


class Signal(BaseModel):
    """One runtime observation (alert breach, health-check failure, event)."""

    source: str = Field(description="Origin, e.g. 'prometheus', 'health-poller', 'alertmanager'.")
    name: str = Field(description="Signal name, e.g. 'api_5xx_rate', 'db_timeout'.")
    resource_id: str = Field(description="Affected resource, e.g. service name.")
    severity: str = Field(default="SEV3", description="SEV1..SEV4 (or critical/high/medium/low).")
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    detail: str = Field(default="")


class CorrelatedIncident(BaseModel):
    """One incident candidate produced from a cluster of signals."""

    title: str
    severity: SeverityLiteral = "SEV3"
    signals: list[Signal] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    correlation_rationale: str = ""
    confidence: float = Field(ge=0.0, le=1.0, default=0.5)


_SEVERITY_ORDER = {"SEV1": 0, "critical": 0, "SEV2": 1, "high": 1,
                   "SEV3": 2, "medium": 2, "warning": 2,
                   "SEV4": 3, "low": 3, "info": 3, "unknown": 3}


def normalize_severity(raw: str) -> str:
    s = (raw or "").strip()
    if s in ("SEV1", "SEV2", "SEV3", "SEV4"):
        return s
    lowered = s.lower()
    for sev in ("SEV1", "SEV2", "SEV3", "SEV4"):
        if lowered == sev.lower():
            return sev
    mapping = {"critical": "SEV1", "high": "SEV2", "medium": "SEV3",
               "warning": "SEV3", "low": "SEV4", "info": "SEV4"}
    return mapping.get(lowered, "SEV4")


def _parse_ts(value: str) -> float:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return 0.0


def _connected(a: str, b: str, topology: dict[str, list[str]]) -> bool:
    """True when two resources are the same or linked via the dependency graph."""
    if a == b:
        return True
    if not topology:
        return a == b
    # Undirected BFS over adjacency.
    neighbours: dict[str, set[str]] = {}
    for node, deps in topology.items():
        neighbours.setdefault(node, set()).update(deps or [])
        for d in deps or []:
            neighbours.setdefault(d, set()).add(node)
    seen = {a}
    queue = deque([a])
    while queue:
        node = queue.popleft()
        for nxt in neighbours.get(node, ()):
            if nxt == b:
                return True
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return False


def _derive_confidence(cluster: list[Signal]) -> float:
    """Deterministic confidence from cluster shape: never hardcoded.

    base 0.50 + 0.12 per additional signal + 0.08 for multi-source, capped 0.95.
    """
    n = len(cluster)
    sources = {s.source for s in cluster}
    score = 0.50 + 0.12 * max(0, n - 1) + (0.08 if len(sources) > 1 else 0.0)
    return round(min(0.95, score), 2)


def correlate(
    signals: list[Signal],
    topology: Optional[dict[str, list[str]]] = None,
    window_s: float = 300.0,
) -> list[CorrelatedIncident]:
    """Cluster signals into incident candidates.

    A signal joins the current cluster when it falls within ``window_s`` of the
    cluster's latest signal AND touches a connected resource. Otherwise it
    starts a new candidate. Empty input yields no candidates (never a phantom).
    """
    topology = topology or {}
    if not signals:
        return []
    ordered = sorted(signals, key=lambda s: _parse_ts(s.timestamp))
    clusters: list[list[Signal]] = []
    for sig in ordered:
        placed = False
        sig_ts = _parse_ts(sig.timestamp)
        for cluster in clusters:
            latest_ts = _parse_ts(cluster[-1].timestamp)
            if abs(sig_ts - latest_ts) <= window_s and any(
                _connected(sig.resource_id, member.resource_id, topology) for member in cluster
            ):
                cluster.append(sig)
                placed = True
                break
        if not placed:
            clusters.append([sig])

    incidents: list[CorrelatedIncident] = []
    for cluster in clusters:
        ordered_cluster = sorted(cluster, key=lambda s: _parse_ts(s.timestamp))
        severities = [normalize_severity(s.severity) for s in ordered_cluster]
        top_severity = min(severities, key=lambda s: _SEVERITY_ORDER.get(s, 3))
        names = sorted({s.name for s in ordered_cluster})
        resources = sorted({s.resource_id for s in ordered_cluster})
        if len(ordered_cluster) == 1:
            s = ordered_cluster[0]
            title = f"{s.name} on {s.resource_id}"
            rationale = (f"Single-signal incident: {s.name} ({s.source}) on "
                         f"{s.resource_id}. No other signals in the correlation window.")
        else:
            title = f"Correlated failure: {' + '.join(names)} on {'/'.join(resources)}"
            rationale = (f"{len(ordered_cluster)} signals from "
                         f"{len({s.source for s in ordered_cluster})} source(s) within {window_s:g}s "
                         f"on connected resources ({', '.join(resources)}): "
                         + "; ".join(f"{s.name}@{s.resource_id} [{s.source}]" for s in ordered_cluster))
        evidence = [
            {"source": s.source, "type": "metric" if "metric" in s.source or s.source in ("prometheus", "alertmanager") else "event",
             "description": f"{s.name} on {s.resource_id}: {s.detail or s.severity}",
             "reference": f"{s.source}:{s.name}:{s.resource_id}"}
            for s in ordered_cluster
        ]
        incidents.append(CorrelatedIncident(
            title=title[:255], severity=top_severity,  # type: ignore[arg-type]
            signals=ordered_cluster, evidence=evidence,
            correlation_rationale=rationale,
            confidence=_derive_confidence(ordered_cluster),
        ))
    return incidents
