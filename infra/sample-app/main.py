"""RISE demo target app (WS-2): tiny API with Prometheus metrics + toggleable fault.

GET /health      -> {"status": "ok"} (or 500 when the fault is armed)
GET /metrics     -> Prometheus text exposition (http_requests_total, pool_in_use)
POST /fault/arm  -> arm the connection-pool fault (error spike, like the
                    existing monitor patterns: pool exhaustion -> 5xx)
POST /fault/clear -> clear the fault (recovery the verifier can measure)
"""

from __future__ import annotations

import time

from fastapi import FastAPI, Response
import uvicorn

app = FastAPI(title="rise-sample-app")

_STARTED = time.time()
_FAULT_ARMED = False
_REQUESTS_TOTAL = 0
_ERRORS_TOTAL = 0


@app.get("/health")
def health():
    if _FAULT_ARMED:
        return Response(content='{"status":"pool_exhausted"}', status_code=500,
                        media_type="application/json")
    return {"status": "ok", "uptime_s": round(time.time() - _STARTED, 1)}


@app.get("/metrics")
def metrics():
    # Minimal Prometheus text format — no client library needed.
    body = (
        "# HELP http_requests_total Total HTTP requests.\n"
        "# TYPE http_requests_total counter\n"
        f'http_requests_total{{job="rise-sample-app",status="200"}} {_REQUESTS_TOTAL - _ERRORS_TOTAL}\n'
        f'http_requests_total{{job="rise-sample-app",status="500"}} {_ERRORS_TOTAL}\n'
        "# HELP pool_in_use Simulated DB pool usage (0-25).\n"
        "# TYPE pool_in_use gauge\n"
        f"pool_in_use {_ERRORS_TOTAL and 25 or 4}\n"
        'up{job="rise-sample-app"} 1\n'
    )
    return Response(content=body, media_type="text/plain; version=0.0.4")


@app.post("/fault/arm")
def arm_fault():
    global _FAULT_ARMED
    _FAULT_ARMED = True
    return {"fault": "armed"}


@app.post("/fault/clear")
def clear_fault():
    global _FAULT_ARMED
    _FAULT_ARMED = False
    return {"fault": "cleared"}


@app.middleware("http")
async def _count(request, call_next):
    global _REQUESTS_TOTAL, _ERRORS_TOTAL
    _REQUESTS_TOTAL += 1
    resp = await call_next(request)
    if resp.status_code >= 500:
        _ERRORS_TOTAL += 1
    return resp


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8001)
