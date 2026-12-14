"""Standalone graph worker: metrics, one poll, and graceful checkpointer close."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

import apps.agents.src.workers.event_consumer as consumer
import apps.agents.src.workers.run_worker as worker


@pytest.fixture(autouse=True)
def _reset_worker_state(monkeypatch):
    worker._STOP.clear()
    monkeypatch.setattr(
        worker, "_METRICS", worker.WorkerMetrics()
    )
    monkeypatch.delenv("WORKER_METRICS_PORT", raising=False)
    yield
    worker._STOP.clear()


def test_render_metrics_exposes_lag_and_health():
    text = worker.render_metrics(
        worker.WorkerMetrics(
            acked_total=5,
            failed_polls_total=1,
            stream_length=12,
            stream_pending=4,
            up=True,
        )
    )

    assert "rise_worker_up 1" in text
    assert "rise_worker_events_acked_total 5" in text
    assert "rise_worker_failed_polls_total 1" in text
    assert "rise_events_stream_length 12" in text
    assert "rise_events_stream_pending 4" in text
    assert "# TYPE rise_events_stream_pending gauge" in text


def test_stream_depth_reads_xlen_and_xpending():
    fake = SimpleNamespace(
        xlen=lambda stream: 9,
        xpending=lambda stream, group: {"pending": 3},
    )

    assert worker._stream_depth(fake) == (9, 3)


def test_run_polls_once_updates_metrics_then_stops(monkeypatch):
    polled: list[int] = []

    def fake_consume(redis_client, *, checkpointer=None, db=None):
        polled.append(1)
        worker._STOP.set()  # simulate shutdown after the in-flight poll
        return 3

    class FakeRedis:
        def ping(self):
            return True

        def xlen(self, stream):
            return 7

        def xpending(self, stream, group):
            return {"pending": 2}

    import redis as redis_mod

    monkeypatch.setattr(
        redis_mod.Redis, "from_url", classmethod(lambda cls, *a, **k: FakeRedis())
    )
    monkeypatch.setattr(consumer, "consume_once", fake_consume)
    monkeypatch.setattr(consumer, "get_checkpointer", lambda: object())
    closed: list[int] = []
    monkeypatch.setattr(consumer, "close_checkpointer", lambda: closed.append(1))

    import db.session as db_session

    fake_db = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(db_session, "SessionLocal", lambda: fake_db)

    assert worker.run(redis_url="redis://test:6379/0", poll_interval_s=0) == 0
    assert polled == [1]
    snapshot = worker._snapshot_metrics()
    assert snapshot.acked_total == 3
    assert snapshot.stream_length == 7
    assert snapshot.stream_pending == 2
    assert snapshot.up is True
    assert closed == [1]


def test_run_marks_unhealthy_then_stops_on_backoff(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("redis down")

    import redis as redis_mod

    monkeypatch.setattr(redis_mod.Redis, "from_url", classmethod(boom))
    monkeypatch.setattr(consumer, "get_checkpointer", lambda: object())
    monkeypatch.setattr(consumer, "close_checkpointer", lambda: None)

    import db.session as db_session

    monkeypatch.setattr(db_session, "SessionLocal", lambda: SimpleNamespace(close=lambda: None))

    original_wait = worker._STOP.wait

    def stop_after_first_backoff(timeout=None):
        worker._STOP.set()
        return original_wait(0)

    monkeypatch.setattr(worker._STOP, "wait", stop_after_first_backoff)

    worker.run(redis_url="redis://test:6379/0")
    snapshot = worker._snapshot_metrics()
    assert snapshot.failed_polls_total == 1
    assert snapshot.up is False


def test_close_checkpointer_exits_and_clears(monkeypatch):
    calls: list[tuple] = []

    class FakeCM:
        def __exit__(self, *args):
            calls.append(args)

    monkeypatch.setattr(consumer, "_PG_CHECKPOINTER_CM", FakeCM())
    consumer.close_checkpointer()
    assert calls == [(None, None, None)]
    assert consumer._PG_CHECKPOINTER_CM is None

    consumer.close_checkpointer()  # idempotent no-op


def test_event_consumer_enabled_env_gate(monkeypatch):
    from apps.api.src.main import _event_consumer_enabled

    monkeypatch.delenv("EVENT_CONSUMER_ENABLED", raising=False)
    assert _event_consumer_enabled() is True
    for off in ("0", "false", "no", "off", "FALSE", " Off "):
        monkeypatch.setenv("EVENT_CONSUMER_ENABLED", off)
        assert _event_consumer_enabled() is False
    monkeypatch.setenv("EVENT_CONSUMER_ENABLED", "1")
    assert _event_consumer_enabled() is True


def test_stop_event_is_threading_event():
    assert isinstance(worker._STOP, threading.Event)
