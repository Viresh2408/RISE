"""Skip/exit reporting for the offline unit gate (scripts/run_unit_tests.py).

The unit gate must stay honest about what it did NOT run. This module collects,
per pytest session:

- passed / failed / skipped / deselected counts,
- every skipped test's nodeid + the actual skip reason string,
- a classification of each skip as *environment-blocked* (an explicitly
  verified external dependency — e.g. an unset env var, a non-provisioned
  harness, an unreachable Postgres/Redis) vs *requires follow-up*.

Classification is derived from the skip reason text the tests themselves emit
(keyword anchors verified against the skip conditions in this repo: beacon
list in :data:`ENVIRONMENT_SIGNALS`), never fabricated.

xfail/xpass outcomes are NOT skips and are excluded from skip counts.

The plugin is inert when driving via ``pytest -q`` directly; the runner
(instance) injects it so CI behavior of bare pytest is unchanged.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

# Keyword anchors found in the REAL skip conditions of this repository
# (verified against the skip code, not invented):
#   "is not set"        → env-var gate (apps/api/tests/test_incidents_real.py)
#                          and tests/integration/* runner hints
#   "not accessible"    → live Postgres probes (tests/test_database.py:64,
#                          apps/api/tests/test_incidents_real.py:384)
#   "not provisioned"   → E2E harness scaffolding (tests/e2e/test_e2e_placeholder.py)
#   "not reachable"     → live backend probes (tests/integration/*)
#   "required for"      → live-Postgres/RLS feature tests
#                          (tests/test_project_tenant_fk_integrity.py,
#                          tests/test_rls_project_scope.py,
#                          tests/test_migration_0009_backfill_integration.py)
#   "set rise_integration_" → pytest.skip("Set RISE_INTEGRATION_* ...") env-var
#                          gates in tests/integration/* (Redis locks,
#                          tenant transactions)
ENVIRONMENT_SIGNALS: tuple[str, ...] = (
    "is not set",
    "not accessible",
    "not reachable",
    "not provisioned",
    "required for",
    "set rise_integration_",
)


@dataclass(frozen=True)
class SkipItem:
    nodeid: str
    reason: str

    @property
    def environment_blocked(self) -> bool:
        """True when the skip reason names an external dependency state."""
        text = (self.reason or "").lower()
        return any(signal in text for signal in ENVIRONMENT_SIGNALS)

    @property
    def requires_follow_up(self) -> bool:
        """True when the skip is NOT explained by environment/infrastructure.

        Such a skip hides unimplemented or disabled behaviour and must be
        reviewed rather than accepted as the offline-gate status quo.
        """
        return not self.environment_blocked

    @property
    def expected(self) -> bool:
        """Environment-blocked skips are the documented offline-gate status quo."""
        return self.environment_blocked

    @property
    def classification(self) -> str:
        return (
            "environment-blocked" if self.environment_blocked else "requires-follow-up"
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "nodeid": self.nodeid,
            "reason": self.reason,
            "environment_blocked": self.environment_blocked,
            "expected": self.environment_blocked,
            "requires_follow_up": self.requires_follow_up,
        }


def _skip_reason(report: Any) -> str:
    longrepr = getattr(report, "longrepr", None)
    if isinstance(longrepr, tuple) and longrepr:
        # pytest's skipped-setup location tuple: (path, lineno, message)
        return str(longrepr[-1])
    if isinstance(longrepr, str):
        return longrepr
    message = getattr(getattr(longrepr, "reprcrash", None), "message", None)
    if isinstance(message, str):
        # ExceptionRepr (skipped/failed exceptions): reprcrash carries the reason.
        return message
    return f"<no skip reason available ({type(longrepr).__name__})>"


@dataclass
class _Counter:
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    deselected: int = 0
    skip_items: list[SkipItem] = field(default_factory=list)
    failed_items: list[str] = field(default_factory=list)
    exceptions: list[str] = field(default_factory=list)


class SkipGatePlugin:
    """pytest plugin: buckets outcomes and records skip reasons.

    Usage from the runner::

        plugin = SkipGatePlugin()
        code = pytest.main(argv, plugins=[plugin])
        print(plugin.format_report(exit_code=code))
    """

    def __init__(self, report_path: Optional[Path] = None) -> None:
        self.counters = _Counter()
        self.report_path = report_path

    # ── pytest hooks ──────────────────────────────────────────────────────────
    def pytest_runtest_logreport(self, report: Any) -> None:
        # wasxfail is set (as an attribute) on BOTH xfail roads: skip.Exception
        # rewrites (msg may be "[NOTRUN] ...") and call-phase xfail bucketing
        # (_pytest.skipping sets rep.wasxfail = xfailed.reason, "" when the
        # mark is unconditional). Presence, not truthiness, must be tested.
        if hasattr(report, "wasxfail"):
            return
        outcome = report.outcome
        if outcome == "skipped":
            # A skip is reported exactly once per item, in whichever phase
            # skipped it (setup-level skipif, or pytest.skip inside the test).
            self.counters.skipped += 1
            self.counters.skip_items.append(
                SkipItem(report.nodeid, _skip_reason(report))
            )
            return
        if report.when != "call":
            if outcome in ("failed", "error"):
                # pytest terminology: setup/teardown problems are ERRORS.
                self.counters.exceptions.append(report.nodeid)
            return
        if outcome == "passed":
            self.counters.passed += 1
        elif outcome == "failed":
            self.counters.failed += 1
            self.counters.failed_items.append(report.nodeid)

    def pytest_deselected(self, items: Iterable[Any]) -> None:
        for _ in items:
            self.counters.deselected += 1

    def pytest_sessionfinish(self, session: Any, exitstatus: Any) -> None:
        if self.report_path is None:
            return
        payload = self.build_report_data()
        try:
            self.report_path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        except OSError as exc:  # never let reporting break the test run
            print(f"unit-report: could not write {self.report_path}: {exc}")

    # ── reporting ─────────────────────────────────────────────────────────────
    def build_report_data(self) -> dict[str, Any]:
        c = self.counters
        env_blocked = [s for s in c.skip_items if s.environment_blocked]
        follow_up = [s for s in c.skip_items if not s.environment_blocked]
        return {
            "passed": c.passed,
            "failed": c.failed,
            "failed_nodes": list(c.failed_items),
            "skipped": c.skipped,
            "deselected": c.deselected,
            "environment_blocked_count": len(env_blocked),
            "requires_follow_up_count": len(follow_up),
            "teardown_errors": list(c.exceptions),
            "skips": [s.as_dict() for s in c.skip_items],
        }

    def format_report(self, exit_code: int) -> str:
        data = self.build_report_data()
        names = {
            0: "all tests passed",
            1: "tests failed",
            2: "run interrupted by the user",
            3: "internal error",
            4: "pytest usage error",
            5: "no tests were collected",
        }
        exit_name = names.get(exit_code, "unknown exit code")
        lines = [
            "== unit-gate skip/exclusion report ==",
            f"pytest exit {exit_code} ({exit_name}): "
            f"passed {data['passed']} | failed {data['failed']} | "
            f"skipped {data['skipped']} | deselected {data['deselected']}",
        ]
        env_blocked = [s for s in data["skips"] if s["environment_blocked"]]
        follow_up = [s for s in data["skips"] if not s["environment_blocked"]]
        lines.append(
            f"skipped — environment-blocked and EXPECTED for an offline unit gate: {len(env_blocked)}"
        )
        for s in env_blocked:
            lines.append(f"  - {s['nodeid']}")
            lines.append(f"      reason: {s['reason']!r}")
        lines.append(
            f"skipped — requires follow-up (not explained by environment): {len(follow_up)}"
        )
        for s in follow_up:
            lines.append(f"  - {s['nodeid']}")
            lines.append(f"      reason: {s['reason']!r}")
        if data["failed_nodes"]:
            lines.append(f"failed tests: {len(data['failed_nodes'])}")
            for nodeid in data["failed_nodes"]:
                lines.append(f"  - {nodeid}")
        if data["teardown_errors"]:
            lines.append(
                f"tests reporting setup/teardown failures (error bucket, not skips): "
                f"{len(data['teardown_errors'])}"
            )
        return "\n".join(lines)


def write_json_report(payload: dict[str, Any], path: Optional[Path] = None) -> Path:
    destination = path or Path(
        os.path.join(tempfile.gettempdir(), "rise_unit_report.json")
    )
    destination.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    return destination


if __name__ == "__main__":  # pragma: no cover - manual inspection helper
    if len(sys.argv) != 2:
        print("usage: python scripts/unit_report.py <payload.json>")
        raise SystemExit(4)
    payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(json.dumps(payload, indent=1))
