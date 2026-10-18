"""WS-3 — correlation engine: multi-signal -> one incident; single -> one valid."""

from __future__ import annotations

from datetime import datetime, timezone

from apps.agents.src.engines.correlation_engine import Signal, correlate


def _sig(name, resource, source="prometheus", severity="SEV2", ts="2026-10-12T00:00:00+00:00"):
    return Signal(source=source, name=name, resource_id=resource,
                  severity=severity, timestamp=ts, detail=f"{name} firing")


def test_three_concurrent_signals_collapse_into_one_incident():
    """Spec headline: API 5xx + DB timeout + DB CPU high -> ONE incident."""
    signals = [_sig("api_5xx_rate", "api"), _sig("db_timeout", "db"),
               _sig("db_cpu_high", "db")]
    topology = {"api": ["db"], "db": []}
    out = correlate(signals, topology, window_s=300.0)
    assert len(out) == 1
    assert len(out[0].signals) == 3
    assert out[0].correlation_rationale
    assert 0.0 < out[0].confidence <= 0.95
    assert len(out[0].evidence) == 3


def test_single_signal_produces_valid_incident():
    """Review Focus: multiple signals NOT required for a valid incident."""
    out = correlate([_sig("api_5xx_rate", "api")], {}, window_s=300.0)
    assert len(out) == 1
    assert len(out[0].signals) == 1
    assert out[0].evidence and out[0].correlation_rationale


def test_disconnected_signals_stay_separate():
    a = _sig("api_5xx_rate", "api")
    b = _sig("worker_crash", "worker")
    out = correlate([a, b], {"api": [], "worker": []}, window_s=300.0)
    assert len(out) == 2


def test_signals_outside_window_stay_separate():
    a = _sig("api_5xx_rate", "api", ts="2026-10-12T00:00:00+00:00")
    b = _sig("api_5xx_rate", "api", ts="2026-10-12T02:00:00+00:00")
    out = correlate([a, b], {"api": []}, window_s=300.0)
    assert len(out) == 2


def test_empty_input_yields_no_phantom_incident():
    assert correlate([], {}) == []


def test_confidence_derived_not_hardcoded():
    one = correlate([_sig("x", "a")], {})[0].confidence
    three = correlate([_sig("x", "a"), _sig("y", "a", source="health-poller"),
                       _sig("z", "a")], {})[0].confidence
    assert three > one  # more independent signals -> higher derived confidence


def test_severity_takes_max():
    out = correlate([_sig("a", "svc", severity="SEV3"), _sig("b", "svc", severity="SEV1")], {})
    assert out[0].severity == "SEV1"
