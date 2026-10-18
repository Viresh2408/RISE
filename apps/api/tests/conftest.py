"""API test-suite defaults for the external security scanner integration.

Unit tests must be deterministic, offline and fast: external scanner
subprocesses (gitleaks/semgrep/trivy/osv-scanner) are therefore INERT in the
API test suite unless the environment explicitly opts in with
RISE_SECURITY_SCANNERS (a non-empty value other than ``off``/``none``);
``-m integration`` tests that exercise the real binaries call
``collect_external_findings`` directly and set the env themselves.
"""

import os

import pytest


@pytest.fixture(autouse=True)
def _inert_external_scanners(monkeypatch):
    raw = (os.environ.get("RISE_SECURITY_SCANNERS") or "").strip().lower()
    opt_out = raw in ("", "off", "none", "disabled")
    if opt_out:
        import apps.api.src.services.repo_scan_runner as _runner

        monkeypatch.setattr(
            _runner, "_collect_external", lambda files: ([], {"scanners": {}})
        )
    yield
