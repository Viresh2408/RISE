"""Fail-closed preflight and measurement harness for live staging certification.

This harness never fabricates evidence, never auto-approves, and never creates
PRs or commits. It only measures real, configured staging endpoints and records
BLOCKED for every item that requires external authority or infrastructure.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

REQUIRED_ENV = (
    "RISE_LIVE_API_URL",
    "RISE_LIVE_API_TOKEN",
    "RISE_LIVE_PROMETHEUS_URL",
    "RISE_LIVE_LOKI_URL",
    "RISE_LIVE_HEALTH_URL",
    "RISE_AUTHORIZED_REPO",
    "RISE_LIVE_KUBECONFIG",
    "RISE_LIVE_TENANT_ID",
)
OPTIONAL_ENV = (
    "RISE_LIVE_ALERTMANAGER_URL",
    "RISE_LIVE_OPA_URL",
    "RISE_LIVE_DASHBOARD_URL",
)

ARTIFACT_DIR = Path(__file__).resolve().parent / "artifacts"


def _latency_stats(samples: list[float], status: int) -> dict[str, Any]:
    ordered = sorted(samples)
    return {
        "n": len(samples),
        "status": status,
        "min_ms": round(ordered[0], 2),
        "mean_ms": round(statistics.mean(ordered), 2),
        "p50_ms": round(statistics.median(ordered), 2),
        "p95_ms": round(ordered[int(0.95 * (len(ordered) - 1))], 2),
        "max_ms": round(ordered[-1], 2),
    }


def _probe(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    n: int = 20,
) -> dict[str, Any]:
    samples: list[float] = []
    status = 0
    error = ""
    for _ in range(n):
        t0 = time.perf_counter()
        try:
            resp = client.get(url, headers=headers)
            status = resp.status_code
            samples.append(round((time.perf_counter() - t0) * 1000, 2))
        except Exception as exc:
            error = type(exc).__name__
            samples.append(round((time.perf_counter() - t0) * 1000, 2))
    if not samples or status == 0:
        return {"STATUS": "FAIL", "error": error or "unreachable", "url": url}
    return {
        "STATUS": "PASS" if status == 200 else "FAIL",
        **_latency_stats(samples, status),
    }


def run(env: dict[str, str]) -> dict[str, Any]:
    missing = [k for k in REQUIRED_ENV if not (env.get(k) or "").strip()]
    report: dict[str, Any] = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "mode": "live-staging-certification",
        "required_env": list(REQUIRED_ENV),
        "optional_env": list(OPTIONAL_ENV),
        "missing_env": missing,
        "checks": {},
        "remediation_steps": {},
    }
    if missing:
        report["verdict"] = "BLOCKED"
        report["reason"] = (
            "Missing required live environment configuration; no network calls made"
        )
        for step in (
            "api_health",
            "monitoring_sources",
            "website_health",
            "authenticated_api",
            "concurrency",
            "resource_utilization",
            "audit_chain",
        ):
            report["checks"][step] = {
                "STATUS": "BLOCKED",
                "reason": "missing env: " + ", ".join(missing),
            }
        for step in (
            "detection_and_rca",
            "grounded_remediation_plan",
            "human_approval_and_policy",
            "actual_remediation_execution",
            "independent_verification",
            "incident_resolution",
        ):
            report["remediation_steps"][step] = {
                "STATUS": "BLOCKED",
                "reason": "missing live environment",
            }
        return report

    api = env["RISE_LIVE_API_URL"].rstrip("/")
    prom = env["RISE_LIVE_PROMETHEUS_URL"].rstrip("/")
    loki = env["RISE_LIVE_LOKI_URL"].rstrip("/")
    health = env["RISE_LIVE_HEALTH_URL"]
    headers = {"Authorization": "Bearer " + env["RISE_LIVE_API_TOKEN"]}

    with httpx.Client(timeout=15.0, trust_env=False) as client:
        hz = _probe(client, api + "/healthz", n=20)
        rz = _probe(client, api + "/readyz", n=20)
        report["checks"]["api_health"] = {
            "STATUS": (
                "PASS" if hz["STATUS"] == "PASS" and rz["STATUS"] == "PASS" else "FAIL"
            ),
            "healthz": hz,
            "readyz": rz,
        }

        try:
            targets = client.get(prom + "/api/v1/targets", timeout=10.0)
            alerts = client.get(prom + "/api/v1/alerts", timeout=10.0)
            labels = client.get(loki + "/loki/api/v1/labels", timeout=10.0)
            active = len(targets.json().get("data", {}).get("activeTargets", []))
            firing = len(alerts.json().get("data", {}).get("alerts", []))
            loki_labels = len(labels.json().get("data", []))
            report["checks"]["monitoring_sources"] = {
                "STATUS": (
                    "PASS"
                    if targets.status_code == 200
                    and alerts.status_code == 200
                    and labels.status_code == 200
                    else "FAIL"
                ),
                "prometheus_targets": active,
                "prometheus_firing_alerts": firing,
                "loki_labels": loki_labels,
            }
        except Exception as exc:
            report["checks"]["monitoring_sources"] = {
                "STATUS": "FAIL",
                "error": type(exc).__name__,
            }

        try:
            h = client.get(health, timeout=10.0)
            report["checks"]["website_health"] = {
                "STATUS": "PASS" if h.status_code == 200 else "FAIL",
                "http_status": h.status_code,
            }
        except Exception as exc:
            report["checks"]["website_health"] = {
                "STATUS": "FAIL",
                "error": type(exc).__name__,
            }

        endpoints = {
            "projects": api + "/api/v1/projects",
            "incidents": api + "/api/v1/incidents",
            "policies": api + "/api/v1/policies",
            "audit": api + "/api/v1/audit",
        }
        auth = {
            name: _probe(client, url, headers=headers, n=20)
            for name, url in endpoints.items()
        }
        projects = client.get(endpoints["projects"], headers=headers, timeout=10.0)
        repo_seen = (
            env["RISE_AUTHORIZED_REPO"] in projects.text
            if projects.status_code == 200
            else False
        )
        report["checks"]["authenticated_api"] = {
            "STATUS": (
                "PASS"
                if all(v["STATUS"] == "PASS" for v in auth.values()) and repo_seen
                else "FAIL"
            ),
            "authorized_repo_present": repo_seen,
            "latency": auth,
        }

        def one(_: int) -> tuple[int, float]:
            t0 = time.perf_counter()
            try:
                r = client.get(endpoints["projects"], headers=headers)
                return r.status_code, round((time.perf_counter() - t0) * 1000, 2)
            except Exception:
                return 0, round((time.perf_counter() - t0) * 1000, 2)

        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(one, range(40)))
        codes = [c for c, _ in results]
        lat = [m for _, m in results]
        report["checks"]["concurrency"] = {
            "STATUS": "PASS" if codes.count(200) == 40 else "FAIL",
            "n": len(results),
            "workers": 20,
            "status_counts": {str(c): codes.count(c) for c in set(codes)},
            **_latency_stats(lat, 200),
        }

    kube = env["RISE_LIVE_KUBECONFIG"]
    try:
        top = subprocess.run(
            ["kubectl", "top", "pods", "--kubeconfig", kube, "-A", "--no-headers"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        report["checks"]["resource_utilization"] = {
            "STATUS": "PASS" if top.returncode == 0 else "FAIL",
            "pods_measured": len(
                [line for line in top.stdout.splitlines() if line.strip()]
            ),
        }
    except Exception as exc:
        report["checks"]["resource_utilization"] = {
            "STATUS": "FAIL",
            "error": type(exc).__name__,
        }

    try:
        chain = subprocess.run(
            [
                sys.executable,
                "scripts/verify_chain.py",
                "--tenant-id",
                env["RISE_LIVE_TENANT_ID"],
            ],
            cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True,
            text=True,
            timeout=60,
        )
        report["checks"]["audit_chain"] = {
            "STATUS": "PASS" if chain.returncode == 0 else "FAIL",
            "tail": (chain.stdout or chain.stderr)[-400:],
        }
    except Exception as exc:
        report["checks"]["audit_chain"] = {
            "STATUS": "FAIL",
            "error": type(exc).__name__,
        }

    for step, reason in (
        (
            "detection_and_rca",
            "Requires live AlertRule and genuine incident; harness does not manufacture incidents",
        ),
        (
            "grounded_remediation_plan",
            "Requires live GitHub file fetch against authorized repo",
        ),
        (
            "human_approval_and_policy",
            "Requires named human approver and persisted approval anchor; harness never auto-approves",
        ),
        (
            "actual_remediation_execution",
            "Requires canonical github_service commit via approve_action with human approval",
        ),
        (
            "independent_verification",
            "Requires live PR re-fetch and Prometheus settle-window re-measure",
        ),
        (
            "incident_resolution",
            "Requires verified remediation and live Postgres audit chain",
        ),
    ):
        report["remediation_steps"][step] = {"STATUS": "BLOCKED", "reason": reason}

    checks = [v["STATUS"] for v in report["checks"].values()]
    report["verdict"] = (
        "FAIL" if "FAIL" in checks else "BLOCKED (remediation requires human approval)"
    )
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    return report


def main() -> int:
    env_file = os.getenv("RISE_LIVE_ENV_FILE", ".env.live-certification")
    if Path(env_file).is_file():
        from dotenv import load_dotenv

        load_dotenv(env_file, override=True)
    report = run(dict(os.environ))
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    out = Path(
        os.getenv(
            "RISE_PHASE6_CERT_OUTPUT",
            str(ARTIFACT_DIR / "phase6-live-certification.json"),
        )
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))
    if report["verdict"] == "FAIL":
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
