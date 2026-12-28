import json
import os

from eval.run_phase6_live_certification import REQUIRED_ENV, run


def test_live_certification_fails_closed_without_env(monkeypatch):
    for key in REQUIRED_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("RISE_LIVE_API_TOKEN", "do-not-print-this-secret")
    report = run(dict(os.environ))
    assert report["verdict"] == "BLOCKED"
    assert set(report["missing_env"]) == set(REQUIRED_ENV) - {"RISE_LIVE_API_TOKEN"}
    assert all(v["STATUS"] == "BLOCKED" for v in report["checks"].values())
    assert "do-not-print-this-secret" not in json.dumps(report)
