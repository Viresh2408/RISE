"""WS-7 — durable event->graph consumer semantics."""

from __future__ import annotations

import time
import uuid

import pytest


class FakeStreamRedis:
    """Minimal in-memory Redis-Stream + KV fake for consumer-group semantics."""

    def __init__(self):
        self.streams: dict[str, list[tuple[str, dict]]] = {}
        self.groups: dict[tuple[str, str], dict] = {}
        self.pending: dict[tuple[str, str], dict[str, dict]] = {}
        self.acked: dict[tuple[str, str], set[str]] = {}
        self.kv: dict[str, str] = {}
        self.seq = 0
        self.dlq: list[dict] = []

    # -- streams --
    def xadd(self, stream, fields, *a, **k):
        self.seq += 1
        eid = f"{int(time.time()*1000)}-{self.seq}"
        self.streams.setdefault(stream, []).append((eid, dict(fields)))
        return eid

    def xgroup_create(self, stream, group, id="0", mkstream=False):
        if (stream, group) in self.groups:
            raise Exception("BUSYGROUP Consumer Group name already exists")
        self.groups[(stream, group)] = {"last": "0-0"}
        self.pending[(stream, group)] = {}
        if mkstream:
            self.streams.setdefault(stream, [])

    def xreadgroup(self, group, consumer, streams, count=10, block=0):
        out = []
        for stream, pos in streams.items():
            entries = []
            pend = self.pending.setdefault((stream, group), {})
            acked = self.acked.setdefault((stream, group), set())
            for eid, fields in self.streams.get(stream, [])[:]:
                if eid in pend or eid in acked:
                    continue
                if len(entries) >= count:
                    break
                entries.append((eid, dict(fields)))
                pend[eid] = {
                    "consumer": consumer,
                    "ts": time.time(),
                    "fields": dict(fields),
                }
            out.append((stream, entries))
        return out

    def xack(self, stream, group, *ids):
        pend = self.pending.setdefault((stream, group), {})
        acked = self.acked.setdefault((stream, group), set())
        n = 0
        for i in ids:
            eid = i.decode() if isinstance(i, bytes) else str(i)
            acked.add(eid)
            if eid in pend:
                del pend[eid]
                n += 1
            else:
                n += 1
        return n

    def xautoclaim(self, stream, group, consumer, min_idle_ms, start, count=20):
        pend = self.pending.setdefault((stream, group), {})
        now = time.time()
        claimed = []
        for eid, info in list(pend.items()):
            if (now - info["ts"]) * 1000 >= min_idle_ms:
                info["consumer"] = consumer
                info["ts"] = now
                claimed.append((eid, dict(info["fields"])))
                if len(claimed) >= count:
                    break
        return "0-0", claimed

    def xrange(self, stream, start, end):
        return [
            (eid, dict(f)) for eid, f in self.streams.get(stream, []) if eid == start
        ]

    # -- kv --
    def get(self, k):
        return self.kv.get(k)

    def set(self, k, v, ex=None, nx=False):
        if nx and k in self.kv:
            return None
        self.kv[k] = v
        return True


def _publish(redis_client, incident_id, tenant_id):
    from apps.api.src.services.ingestion.dlq import EVENTS_STREAM

    return redis_client.xadd(
        EVENTS_STREAM,
        {
            "incident_id": str(incident_id),
            "tenant_id": str(tenant_id),
            "source": "alertmanager",
            "event_type": "high_error_rate",
            "resource_id": "svc-a",
            "severity_hint": "SEV2",
        },
    )


def _publish_with_event_id(redis_client, event_id, incident_id, tenant_id):
    from apps.api.src.services.ingestion.dlq import EVENTS_STREAM

    return redis_client.xadd(
        EVENTS_STREAM,
        {
            "event_id": str(event_id),
            "incident_id": str(incident_id),
            "tenant_id": str(tenant_id),
            "project_id": str(uuid.uuid4()),
            "source": "alertmanager",
            "event_type": "high_error_rate",
            "resource_id": "svc-a",
            "severity_hint": "SEV2",
        },
    )


def test_alert_results_in_agent_run_without_manual_trigger():
    from apps.agents.src.workers import event_consumer as _ec

    r = FakeStreamRedis()
    tenant_id, incident_id = uuid.uuid4(), uuid.uuid4()
    _publish(r, incident_id, tenant_id)
    calls = []

    def _fake_run(t, i, payload, checkpointer=None):
        calls.append((t, i))
        assert checkpointer is not None  # consumer always injects a checkpointer

    from langgraph.checkpoint.memory import MemorySaver

    n = _ec.consume_once(r, run_graph=_fake_run, checkpointer=MemorySaver())
    assert n == 1 and len(calls) == 1
    assert calls[0] == (str(tenant_id), str(incident_id))


def test_redelivered_event_id_does_not_double_run():
    from apps.agents.src.workers import event_consumer as _ec
    from langgraph.checkpoint.memory import MemorySaver

    r = FakeStreamRedis()
    tenant_id, incident_id = uuid.uuid4(), uuid.uuid4()
    eid = _publish(r, incident_id, tenant_id)
    calls = []
    _ec.consume_once(
        r, run_graph=lambda *a, **k: calls.append(1), checkpointer=MemorySaver()
    )
    assert len(calls) == 1
    # Simulate redelivery of the SAME entry id (at-least-once): re-inject pending.
    from apps.api.src.services.ingestion.dlq import EVENTS_STREAM

    r.pending[(EVENTS_STREAM, _ec.CONSUMER_GROUP)][eid] = {
        "consumer": "other",
        "ts": time.time(),
        "fields": {
            "incident_id": str(incident_id),
            "tenant_id": str(tenant_id),
            "source": "x",
        },
    }
    _ec.consume_once(
        r, run_graph=lambda *a, **k: calls.append(1), checkpointer=MemorySaver()
    )
    assert len(calls) == 1  # idempotent: no second run


def test_same_application_event_id_across_transport_entries_runs_once():
    from apps.agents.src.workers import event_consumer as _ec
    from langgraph.checkpoint.memory import MemorySaver

    r = FakeStreamRedis()
    tenant_id, incident_id, event_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    _publish_with_event_id(r, event_id, incident_id, tenant_id)
    calls = []
    _ec.consume_once(
        r, run_graph=lambda *a, **k: calls.append(1), checkpointer=MemorySaver()
    )
    assert len(calls) == 1

    # A republish gets a new Redis transport ID but retains the persisted event
    # identity, so it must be acknowledged without a second graph run.
    _publish_with_event_id(r, event_id, incident_id, tenant_id)
    _ec.consume_once(
        r, run_graph=lambda *a, **k: calls.append(1), checkpointer=MemorySaver()
    )
    assert len(calls) == 1


def test_poison_message_goes_to_dlq_not_infinite_loop():
    from apps.agents.src.workers import event_consumer as _ec
    from langgraph.checkpoint.memory import MemorySaver

    r = FakeStreamRedis()
    from apps.api.src.services.ingestion.dlq import EVENTS_STREAM

    r.xadd(EVENTS_STREAM, {"bogus": "no-ids-at-all"})
    calls = []
    n = _ec.consume_once(
        r, run_graph=lambda *a, **k: calls.append(1), checkpointer=MemorySaver()
    )
    assert calls == [] and n == 1  # acked via DLQ path, graph never invoked


def test_no_ack_before_processing_and_reclaim_resumes():
    """Kill-worker-mid-run: entry stays pending, reclaim reprocesses it."""
    from apps.agents.src.workers import event_consumer as _ec
    from langgraph.checkpoint.memory import MemorySaver

    r = FakeStreamRedis()
    tenant_id, incident_id = uuid.uuid4(), uuid.uuid4()
    _publish(r, incident_id, tenant_id)

    def _crash(*a, **k):
        raise RuntimeError("worker died mid-run")

    n = _ec.consume_once(r, run_graph=_crash, checkpointer=MemorySaver())
    assert n == 0  # never ack-on-failure
    from apps.api.src.services.ingestion.dlq import EVENTS_STREAM

    assert len(r.pending[(EVENTS_STREAM, _ec.CONSUMER_GROUP)]) == 1
    calls = []
    # Age the pending entry so reclaim picks it up.
    for info in r.pending[(EVENTS_STREAM, _ec.CONSUMER_GROUP)].values():
        info["ts"] -= 120
    n2 = _ec.consume_once(
        r, run_graph=lambda *a, **k: calls.append(1), checkpointer=MemorySaver()
    )
    assert n2 == 1 and len(calls) == 1


def test_consumer_uses_postgres_saver_when_configured(monkeypatch):
    from apps.agents.src.workers import event_consumer as _ec

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/rise")
    import apps.agents.src.workers.event_consumer as _mod

    seen = {}

    class _FakeSaver:
        @classmethod
        def from_conn_string(cls, url):
            seen["url"] = url
            inst = cls()
            seen["inst"] = inst
            return inst

        def __enter__(self):
            seen["entered"] = True
            return self

        def __exit__(self, *a):
            return False

        def setup(self):
            seen["setup"] = True

    monkeypatch.setitem(
        __import__("sys").modules,
        "langgraph.checkpoint.postgres",
        __import__("types").ModuleType("x"),
    )
    import sys as _sys
    import types as _types

    fake_mod = _types.ModuleType("langgraph.checkpoint.postgres")
    fake_mod.PostgresSaver = _FakeSaver
    _sys.modules["langgraph.checkpoint.postgres"] = fake_mod
    cp = _mod.get_checkpointer()
    assert isinstance(cp, _FakeSaver) and seen["url"].startswith("postgresql://")
    assert seen.get("entered") is True


def test_postgres_saver_setup_failure_is_not_swallowed(monkeypatch):
    from apps.agents.src.workers import event_consumer as _ec
    import sys as _sys
    import types as _types

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/rise")

    class _BrokenSaver:
        @classmethod
        def from_conn_string(cls, url):
            return cls()

        def __enter__(self):
            return self

        def setup(self):
            raise RuntimeError("checkpoint schema unavailable")

    fake_mod = _types.ModuleType("langgraph.checkpoint.postgres")
    fake_mod.PostgresSaver = _BrokenSaver
    monkeypatch.setitem(_sys.modules, "langgraph.checkpoint.postgres", fake_mod)

    with pytest.raises(RuntimeError, match="checkpoint schema unavailable"):
        _ec.get_checkpointer()


def test_bounded_retries_dlq_starved_pending_without_reclaim():
    from apps.agents.src.workers import event_consumer as _ec
    from apps.api.src.services.ingestion.dlq import DLQ_STREAM, EVENTS_STREAM
    from langgraph.checkpoint.memory import MemorySaver

    class _StarvedRedis(FakeStreamRedis):
        def xpending_range(self, stream, group, start, end, count=20):
            pend = self.pending.get((stream, group), {})
            return [
                {
                    "message_id": eid.encode(),
                    "consumer": b"live-worker",
                    "times_delivered": _ec.MAX_DELIVERIES + 2,
                }
                for eid in pend
            ]

        def xautoclaim(self, stream, group, consumer, min_idle_ms, start, count=20):
            return "0-0", []

    r = _StarvedRedis()
    tenant_id, incident_id = uuid.uuid4(), uuid.uuid4()
    _publish(r, incident_id, tenant_id)
    r.xgroup_create(EVENTS_STREAM, _ec.CONSUMER_GROUP, mkstream=True)
    r.xreadgroup(_ec.CONSUMER_GROUP, "live-worker", {EVENTS_STREAM: ">"})
    calls = []
    n = _ec.consume_once(
        r,
        run_graph=lambda *a, **k: calls.append(1),
        checkpointer=MemorySaver(),
    )
    assert calls == []
    assert n == 1
    assert not r.pending.get((EVENTS_STREAM, _ec.CONSUMER_GROUP))
    assert r.streams.get(DLQ_STREAM)
