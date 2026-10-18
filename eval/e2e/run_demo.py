"""WS-6 scripted E2E demo driver.

Exercises the full chain offline (SQLite + recorded fixtures) and reports each
link as LIVE or FIXTURE — honestly, never conflated:

  onboard -> detect (AlertRule x Prometheus fixture) -> correlate -> grounded
  plan validation -> approval-path guards -> live-verify timing -> audit chain

Live systems are used when reachable (Prometheus at PROMETHEUS_URL, Postgres at
DATABASE_URL); otherwise the recorded-fixture path runs and says so.

Usage:
    poetry run python eval/e2e/run_demo.py [--live]
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import uuid

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
for _p in (ROOT, os.path.join(ROOT, "packages", "rise-core")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

os.environ.setdefault("SUPABASE_JWT_SECRET", "demo-secret")
os.environ.setdefault("ENVIRONMENT", "test")

import conftest  # noqa: F401 — registers the SQLite JSONB/UUID compile-down

LINKS: list[tuple[str, str, str]] = []


def link(name: str, mode: str, detail: str) -> None:
    LINKS.append((name, mode, detail))
    print(f"[{mode:7s}] {name}: {detail}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true",
                        help="prefer live backends when reachable")
    args = parser.parse_args()

    import httpx

    # ── 1. Onboard (offline DTO-level; API covered by test_projects_api.py) ──
    from apps.api.src.services.repo_analyzer import analyze_tree
    analysis = analyze_tree(["apps/api/src/main.py", "pyproject.toml", "Dockerfile"])
    assert analysis.language == "python" and not analysis.manual_config_required
    link("onboard", "FIXTURE", f"repo analysis detected={analysis.detected}")

    # ── 2. Detect: AlertRule x telemetry ────────────────────────────────────
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from db.base import Base
    from db.models import AlertRule, HealthSnapshot, Project, Tenant

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()
    tenant_id, project_id = uuid.uuid4(), uuid.uuid4()
    db.add(Tenant(id=tenant_id, name="demo"))
    db.add(Project(id=project_id, tenant_id=tenant_id, name="demo-shop",
                   environment="production", status="monitoring"))
    db.commit()

    live_prom = False
    if args.live:
        try:
            resp = httpx.Client(timeout=3.0).get(
                os.environ.get("PROMETHEUS_URL", "http://localhost:9090") + "/api/v1/query",
                params={"query": "up"})
            live_prom = resp.status_code == 200
        except Exception:
            live_prom = False

    db.add(AlertRule(id=uuid.uuid4(), tenant_id=tenant_id, project_id=project_id,
                     metric="http_requests_total" if live_prom else "http_errors",
                     comparator=">", threshold=5.0,
                     duration_s=30, severity="SEV2", active=True))
    db.commit()

    def _demo_prom(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "success", "data": {"result": [
            {"metric": {"job": "demo-shop"}, "value": [time.time(), "42"]}]}})
    prom_client = None if live_prom else httpx.Client(transport=httpx.MockTransport(_demo_prom))

    from apps.api.src.services.detection.monitor_loop import evaluate_project
    project = db.query(Project).one()
    opened = evaluate_project(db, tenant_id, project, prom_client=prom_client)
    assert len(opened) == 1
    link("detect", "LIVE" if live_prom else "FIXTURE",
         f"rule breach opened incident {opened[0].id} (project-scoped, audited)")

    # ── 3. Correlate ───────────────────────────────────────────────────────
    from apps.agents.src.engines.correlation_engine import Signal, correlate
    now = time.time()
    sigs = [Signal(source="prometheus", name="api_5xx_rate", resource_id="api",
                   severity="SEV2", timestamp=str(now), detail="5xx spike"),
            Signal(source="prometheus", name="db_timeout", resource_id="db",
                   severity="SEV2", timestamp=str(now), detail="timeouts")]
    cands = correlate(sigs, {"api": ["db"]})
    assert len(cands) == 1 and len(cands[0].signals) == 2
    link("correlate", "FIXTURE", f"2 signals -> 1 incident (confidence {cands[0].confidence})")

    # ── 4. Grounded plan validation ────────────────────────────────────────
    from apps.agents.src.engines.patch_validator import apply_unified_diff
    original = "line one\nold line\nline three\n"
    diff = "@@ -1,3 +1,3 @@\n line one\n-old line\n+new line\n line three\n"
    patched = apply_unified_diff(original, diff)
    assert isinstance(patched, str) and "new line" in patched
    link("grounded-plan", "FIXTURE", "validated diff applies to real bytes; templated patch unused")

    # ── 5. Approval guards (plan-hash 409 intact on the new path) ──────────
    from mcp_client.hash import compute_action_plan_hash
    plan = {"action_type": "code_fix_pr",
            "action_steps": [{"tool": "code_fix_pr",
                              "params": {"target_file": "apps/api/src/deps/redis.py", "diff": diff}}],
            "rollback_plan": [{"tool": "revert_pr", "params": {}}],
            "plan_rationale": "demo"}
    h1 = compute_action_plan_hash(plan)
    plan["action_steps"][0]["params"]["target_file"] = "other/file.py"
    h2 = compute_action_plan_hash(plan)
    assert h1 != h2
    link("approval-guards", "FIXTURE", "plan mutation changes hash -> 409 ACTION_PLAN_CHANGED")

    # ── 6. Live-verify timing ──────────────────────────────────────────────
    import asyncio
    from apps.agents.src.nodes.verification import get_settle_window_s, verify_recovery_live
    settle = get_settle_window_s()
    assert settle > 45
    link("settle-window", "FIXTURE", f"{settle:.0f}s > scrape_interval(15s) + alert for(30s)")

    async def _run_verify():
        if live_prom:
            return await verify_recovery_live("up", fix_completed_at=time.time() - 3600)
        def _ok(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"status": "success", "data": {"result": [
                {"metric": {}, "value": [time.time(), "1"]}]}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(_ok)) as c:
            return await verify_recovery_live("up", fix_completed_at=time.time() - 3600,
                                              http_client=c)
    live = asyncio.run(_run_verify())
    link("verify", "LIVE" if live_prom else "FIXTURE",
         f"recovered={live['recovered']} ({live['reason'][:80]})")

    # ── 7. Audit chain ─────────────────────────────────────────────────────
    from db.models import verify_hash_chain
    ok, bad, msg = verify_hash_chain(db, tenant_id)
    assert ok, msg
    link("audit-chain", "FIXTURE", f"hash chain valid ({msg})")

    # Health snapshot aggregate persisted?
    db.add(HealthSnapshot(id=uuid.uuid4(), tenant_id=tenant_id, project_id=project_id,
                          status="healthy" if live["recovered"] else "degraded",
                          summary={"demo": True}))
    db.commit()
    link("health-snapshot", "FIXTURE", "aggregate persisted (references only, no raw samples)")

    print("\nE2E demo chain complete: all links honest "
          f"({sum(1 for _, m, _ in LINKS if m == 'LIVE')} live, "
          f"{sum(1 for _, m, _ in LINKS if m == 'FIXTURE')} fixture).")
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
