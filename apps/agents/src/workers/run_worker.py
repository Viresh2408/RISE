"""Standalone durable graph worker for ``stream:events``.

The API process can start the consumer as a lifespan task for local development,
but production runs it here in its own Deployment so graph execution survives API
restarts/deploys and can be scaled independently.

Run with::

    python -m apps.agents.src.workers.run_worker

Environment:
- ``REDIS_URL`` / ``DATABASE_URL`` — backing services (Postgres required for the
  durable ``PostgresSaver`` checkpointer; MemorySaver is local/test only).
- ``EVENT_CONSUMER_POLL_SECONDS`` — idle poll interval (default 2s).
- ``WORKER_METRICS_PORT`` — when set, serves ``/metrics``, ``/healthz`` and
  ``/readyz`` on that port (Prometheus text format, no extra dependency).
- ``LOG_LEVEL`` — logging level (default INFO).

Shutdown is graceful: SIGINT/SIGTERM finish the in-flight poll, close the
checkpointer connection, and exit. The consumer still XACKs only after a graph
step completes, so an interrupted poll is reclaimed on the next start.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

_ROOT = Path(__file__).resolve().parents[4]
for _path in (_ROOT, _ROOT / "packages" / "rise-core"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

logger = logging.getLogger("rise.worker")

_STOP = threading.Event()
_METRICS_LOCK = threading.Lock()


@dataclass
class WorkerMetrics:
    acked_total: int = 0
    failed_polls_total: int = 0
    stream_length: int = 0
    stream_pending: int = 0
    up: bool = False


_METRICS = WorkerMetrics()


def _update_metrics(**values: Any) -> None:
    with _METRICS_LOCK:
        for key, value in values.items():
            setattr(_METRICS, key, value)


def _snapshot_metrics() -> WorkerMetrics:
    with _METRICS_LOCK:
        return WorkerMetrics(
            acked_total=_METRICS.acked_total,
            failed_polls_total=_METRICS.failed_polls_total,
            stream_length=_METRICS.stream_length,
            stream_pending=_METRICS.stream_pending,
            up=_METRICS.up,
        )


def render_metrics(metrics: WorkerMetrics) -> str:
    """Render Prometheus text exposition for the worker gauges/counters."""
    lines = [
        "# HELP rise_worker_up Whether the last poll reached Redis/Postgres.",
        "# TYPE rise_worker_up gauge",
        f"rise_worker_up {1 if metrics.up else 0}",
        "# HELP rise_worker_events_acked_total Stream entries acked after processing.",
        "# TYPE rise_worker_events_acked_total counter",
        f"rise_worker_events_acked_total {metrics.acked_total}",
        "# HELP rise_worker_failed_polls_total Poll attempts that raised.",
        "# TYPE rise_worker_failed_polls_total counter",
        f"rise_worker_failed_polls_total {metrics.failed_polls_total}",
        "# HELP rise_events_stream_length Total entries currently in stream:events.",
        "# TYPE rise_events_stream_length gauge",
        f"rise_events_stream_length {metrics.stream_length}",
        "# HELP rise_events_stream_pending Entries pending acknowledgement in the group.",
        "# TYPE rise_events_stream_pending gauge",
        f"rise_events_stream_pending {metrics.stream_pending}",
    ]
    return "\n".join(lines) + "\n"


class _MetricsHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
        if self.path in ("/healthz", "/readyz"):
            body = b"ok\n" if _snapshot_metrics().up else b"unavailable\n"
            self.send_response(200 if _snapshot_metrics().up else 503)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/metrics":
            body = render_metrics(_snapshot_metrics()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        logger.debug("worker metrics: " + format, *args)


def start_metrics_server(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("0.0.0.0", port), _MetricsHandler)
    thread = threading.Thread(target=server.serve_forever, name="worker-metrics", daemon=True)
    thread.start()
    logger.info("Worker metrics server listening on :%d", port)
    return server


def _stream_depth(redis_client: Any) -> tuple[int, int]:
    """Best-effort (XLEN, XPENDING) for the consumable stream."""
    from apps.agents.src.workers.event_consumer import CONSUMER_GROUP, EVENTS_STREAM

    length = 0
    pending = 0
    try:
        length = int(redis_client.xlen(EVENTS_STREAM))
    except Exception:
        pass
    try:
        summary = redis_client.xpending(EVENTS_STREAM, CONSUMER_GROUP)
        if isinstance(summary, dict):
            pending = int(summary.get("pending", 0) or 0)
        elif isinstance(summary, (list, tuple)) and summary:
            pending = int(summary[0] or 0)
    except Exception:
        pass
    return length, pending


def _install_signal_handlers() -> None:
    def _handle(_signum: int, _frame: Any) -> None:
        logger.info("Shutdown signal received; finishing current poll")
        _STOP.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle)
        except (ValueError, OSError):  # pragma: no cover - non-main thread/platform
            pass


def run(
    *,
    redis_url: Optional[str] = None,
    poll_interval_s: Optional[float] = None,
) -> int:
    """Run the consumer loop until a shutdown signal is received."""
    from apps.agents.src.workers.event_consumer import (
        close_checkpointer,
        consume_once,
        get_checkpointer,
    )
    from db.session import SessionLocal

    url = redis_url or os.getenv("REDIS_URL", "redis://localhost:6379/0") or "redis://localhost:6379/0"
    interval = (
        poll_interval_s
        if poll_interval_s is not None
        else float(os.getenv("EVENT_CONSUMER_POLL_SECONDS", "2"))
    )
    port = int(os.getenv("WORKER_METRICS_PORT", "0") or 0)
    server = start_metrics_server(port) if port else None

    redis_client: Any = None
    checkpointer: Any = None
    backoff_s = 5.0
    try:
        while not _STOP.is_set():
            try:
                if redis_client is None:
                    import redis as _redis

                    redis_client = _redis.Redis.from_url(url, decode_responses=False)
                    redis_client.ping()
                if checkpointer is None:
                    checkpointer = get_checkpointer()
                db = SessionLocal()
                try:
                    acked = consume_once(redis_client, checkpointer=checkpointer, db=db)
                finally:
                    db.close()
                length, pending = _stream_depth(redis_client)
                _update_metrics(
                    acked_total=_snapshot_metrics().acked_total + int(acked or 0),
                    stream_length=length,
                    stream_pending=pending,
                    up=True,
                )
                backoff_s = 5.0
            except Exception as exc:
                logger.warning("Worker poll failed (retry in %.0fs): %s", backoff_s, exc)
                snapshot = _snapshot_metrics()
                _update_metrics(failed_polls_total=snapshot.failed_polls_total + 1, up=False)
                redis_client = None
                checkpointer = None
                if _STOP.wait(backoff_s):
                    break
                backoff_s = min(backoff_s * 2, 120.0)
                continue
            _STOP.wait(interval)
    finally:
        close_checkpointer()
        if server is not None:
            server.shutdown()
            server.server_close()
    return 0


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv(_ROOT / ".env")
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    _install_signal_handlers()
    from apps.agents.src.workers.event_consumer import CONSUMER_GROUP, EVENTS_STREAM

    logger.info(
        "Starting durable graph worker (stream=%s group=%s pid=%d)",
        EVENTS_STREAM,
        CONSUMER_GROUP,
        os.getpid(),
    )
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
