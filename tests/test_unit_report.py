"""Regression tests for the unit-gate skip/exclusion report (scripts/unit_report.py).

The report must name every skipped check with its ACTUAL reason string and
classify it (environment-blocked vs requires-follow-up) from that reason -
classification anchors are verified against the skip conditions in this repo,
never fabricated. These tests also pin that xfail outcomes are neither skips
nor failures, and that an end-to-end pytest session reports honest buckets.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

# scripts/ is outside mypy's package roots; the sys.path insert above is the
# documented mechanism for reaching the runner's helper module.
from unit_report import SkipGatePlugin, SkipItem  # type: ignore[import-not-found]


class _StubReport:
    def __init__(self, nodeid, when, outcome, longrepr=None, wasxfail=None):
        self.nodeid = nodeid
        self.when = when
        self.outcome = outcome
        self.longrepr = longrepr
        # Mirror real reports: the wasxfail attribute only exists on xfail/
        # xpass call reports (its value may even be the empty string).
        if wasxfail is not None:
            self.wasxfail = wasxfail


@pytest.mark.parametrize(
    "reason",
    [
        "PG_TEST_URL is not set",  # apps/api/tests/test_incidents_real.py:375
        "Live PostgreSQL is not accessible; skipping test requiring PostgreSQL "
        "RLS / concurrent locking",  # tests/test_database.py:64
        "E2E harness (browser + live API/DB/Redis/Qdrant) not provisioned; "
        "reference scaffolding — see tests/e2e/README.md.",  # tests/e2e/test_e2e_placeholder.py
        "PostgreSQL at PG_TEST_URL is not accessible",  # apps/api/tests/test_incidents_real.py:384
        "Set RISE_INTEGRATION_REDIS_URL to an isolated test Redis",  # tests/integration/test_redis_execution_locks.py
        "Live PostgreSQL required for composite-FK enforcement",  # tests/test_project_tenant_fk_integrity.py
        "Live PostgreSQL required for migration round-trip",  # tests/test_migration_0009_backfill_integration.py
        "Live PostgreSQL + rise_app role required for RLS",  # tests/test_rls_project_scope.py
        "Set RISE_INTEGRATION_DATABASE_URL to an isolated migrated PostgreSQL test database",
    ],
)
def test_real_repo_skip_reasons_are_environment_blocked(reason):
    item = SkipItem("node", reason)
    assert item.environment_blocked is True
    assert item.expected is True
    assert item.requires_follow_up is False
    assert item.classification == "environment-blocked"


def test_non_environment_skip_requires_follow_up():
    item = SkipItem("node", "feature deliberately unplugged — pending redesign")
    assert item.environment_blocked is False
    assert item.expected is False
    assert item.requires_follow_up is True
    assert item.classification == "requires-follow-up"


def test_skip_reason_extraction_prefers_last_tuple_element():
    assert SkipGatePlugin().build_report_data()["skipped"] == 0  # no reports yet
    plugin = SkipGatePlugin()
    plugin.pytest_runtest_logreport(
        _StubReport(
            "a::test",
            "setup",
            "skipped",
            longrepr=("fake/path.py", 12, "PG_TEST_URL is not set"),
        )
    )
    item = plugin.counters.skip_items[0]
    assert item.reason == "PG_TEST_URL is not set"
    assert item.environment_blocked is True


def test_plugin_buckets_and_xfail_exclusion():
    plugin = SkipGatePlugin()
    plugin.pytest_runtest_logreport(
        _StubReport(
            "t1", "setup", "skipped", longrepr=("x", 1, "PG_TEST_URL is not set")
        )
    )
    plugin.pytest_runtest_logreport(
        _StubReport(
            "t2", "setup", "skipped", longrepr=(None, None, "unimplemented path")
        )
    )
    plugin.pytest_runtest_logreport(_StubReport("t3", "call", "passed"))
    plugin.pytest_runtest_logreport(_StubReport("t4", "call", "failed"))
    plugin.pytest_runtest_logreport(_StubReport("t5", "call", "failed", wasxfail=True))
    plugin.pytest_runtest_logreport(_StubReport("t6", "teardown", "error"))
    plugin.pytest_deselected([object(), object()])

    data = plugin.build_report_data()
    assert data["passed"] == 1
    assert data["failed"] == 1 and data["failed_nodes"] == ["t4"]
    assert "t5" not in data["failed_nodes"]  # xfail excluded from failures
    assert data["skipped"] == 2
    env_blocked = [s for s in data["skips"] if s["environment_blocked"]]
    follow_up = [s for s in data["skips"] if s["requires_follow_up"]]
    assert len(env_blocked) == 1 and len(follow_up) == 1
    assert follow_up[0]["expected"] is False
    assert data["deselected"] == 2
    assert data["teardown_errors"] == ["t6"]

    text = plugin.format_report(exit_code=1)
    assert "pytest exit 1 (tests failed)" in text
    assert "environment-blocked and EXPECTED for an offline unit gate: 1" in text
    assert "requires follow-up (not explained by environment): 1" in text
    assert "PG_TEST_URL is not set" in text


def test_end_to_end_session_reports_honest_buckets(tmp_path):
    """Full runner subprocess: real plugin hooks -> real JSON sidecar.

    A nested in-process pytest.main is deliberately NOT used: nested pytest
    sessions are unsupported and deadlocked under plugin autoload. The
    subprocess keeps the outer session untouched and exercises the exact
    CI entrypoint (scripts/run_unit_tests.py).
    """
    mini = tmp_path / "mini"
    mini.mkdir()
    (mini / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (mini / "test_sample.py").write_text(
        "import os\nimport pytest\n\n"
        "@pytest.mark.skipif(os.environ.get('PG_TEST_URL') is None,\n"
        "                    reason='PG_TEST_URL is not set')\n"
        "def test_env_blocked_skip():\n    assert True\n\n"
        "def test_deliberate_skip():\n"
        "    pytest.skip('feature deliberately unplugged - pending redesign')\n\n"
        "def test_pass():\n    assert 1 + 1 == 2\n\n"
        "@pytest.mark.xfail\n"
        "def test_xfail():\n    assert False\n\n"
        "def test_fail():\n    assert 1 == 2\n",
        encoding="utf-8",
    )

    report = tmp_path / "report.json"
    env = os.environ.copy()
    env["RISE_UNIT_REPORT_PATH"] = str(report)
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "run_unit_tests.py"),
            "-q",
            "--no-header",
            "-p",
            "no:cacheprovider",
            "-c",
            str(mini / "pytest.ini"),
            "--rootdir",
            str(mini),
            str(mini),
        ],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=180,
        env=env,
    )

    data = json.loads(report.read_text(encoding="utf-8"))
    assert result.returncode == 1, result.stdout + result.stderr
    assert data["passed"] == 1
    assert data["failed"] == 1
    # xfail outcomes are excluded from both skip and failure buckets.
    assert data["skipped"] == 2, json.dumps(data["skips"], indent=1)
    assert [s["environment_blocked"] for s in data["skips"]].count(True) == 1
    assert [s["requires_follow_up"] for s in data["skips"]].count(True) == 1
    assert data["deselected"] == 0

    report_text = result.stdout
    assert "pytest exit 1 (tests failed)" in report_text
    assert "environment-blocked and EXPECTED for an offline unit gate: 1" in report_text
    assert "requires follow-up (not explained by environment): 1" in report_text
    assert "PG_TEST_URL is not set" in report_text
    assert "feature deliberately unplugged - pending redesign" in report_text


def test_runner_subprocess_additive_report_and_exit_code(tmp_path):
    mini = tmp_path / "mini"
    mini.mkdir()
    (mini / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (mini / "test_sample.py").write_text(
        "def test_ok():\n    assert True\n\n" "def test_bad():\n    assert False\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "run_unit_tests.py"),
            "-q",
            "--no-header",
            "-p",
            "no:cacheprovider",
            "-c",
            str(mini / "pytest.ini"),
            "--rootdir",
            str(mini),
            str(mini),
        ],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=300,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "pytest exit 1 (tests failed)" in result.stdout
    assert "passed 1 | failed 1 | skipped 0" in result.stdout
    assert (
        "environment-blocked and EXPECTED for an offline unit gate: 0" in result.stdout
    )
