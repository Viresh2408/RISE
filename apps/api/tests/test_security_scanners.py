"""Unit + integration tests for the external security scanner integration.

Unit coverage is binary-free: adapters' pure parsers run against canned JSON
reports (apps/api/tests/fixtures/security/canned), merge/dedupe and selection
logic run in-process, subprocess/runner behaviour is exercised with cheap
commands. The integration-marked tests drive the real binaries against the
synthetic fixture repositories (vuln-repo / clean-repo) and need network
access for OSV advisory data; they are deselected by default via addopts.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

os.environ.setdefault("SUPABASE_JWT_SECRET", "test-supabase-secret-rise-unit-tests")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from db.base import Base
from db.models import Project, RepoFinding, RepoScan, Tenant
from apps.api.src.services.repo_scanner import (
    RawFinding,
    fetch_repo_files,
    fingerprint_for,
    scan_local_files,
)
from apps.api.src.services.repo_scan_runner import execute_scan
from apps.api.src.services.security_scanners.adapters import (
    parse_gitleaks_report,
    parse_osv_report,
    parse_semgrep_report,
    parse_trivy_report,
    run_gitleaks,
)
from apps.api.src.services.security_scanners.runner import run_command
from apps.api.src.services.security_scanners.collect import (
    merge_dependency_vulns,
    scan_is_incomplete,
    scanner_selection,
)
from apps.api.src.services.security_scanners import collect as collect_mod
from apps.api.src.services.security_scanners import runner as runner_mod

FIXTURES = Path(__file__).parent / "fixtures" / "security"
CANNED = FIXTURES / "canned"

# Both tokens below are the SAME synthetic values used by the canned reports
# and vuln-repo fixture, assembled in source-safe parts so no complete
# token literal appears in this file (the repo-root gitleaks gate must not
# fire on its own regression tests). All values are synthetic and never valid.
_TOKEN = "ghp_" + "Qj6Kx2mB" + "v8PtY3Rw9Ls4Zn7Hf1Dc5Gh0AeUa"
_TOKEN_B = "ghp_" + "zYxwVutS1234567890" + "987654321abc"


def _load(name: str):
    return json.loads((CANNED / name).read_text(encoding="utf-8"))


def _raw(**kw) -> RawFinding:
    base = dict(
        rule_id="x:test-rule",
        category="sast",
        severity="SEV3",
        title="Test finding",
        description="desc",
        file_path="src/a.py",
        evidence={"scanner": "test", "rule_id": "test-rule"},
        confidence=0.7,
        remediation="fix it",
    )
    base.update(kw)
    return RawFinding(**base)


def _no_secret_in(finding: RawFinding) -> str:
    """Rendered form of every persistable string field of a RawFinding."""
    return json.dumps(
        {
            "rule_id": finding.rule_id,
            "title": finding.title,
            "description": finding.description,
            "evidence": finding.evidence,
            "remediation": finding.remediation,
        }
    )


# ── Gitleaks parser ────────────────────────────────────────────────────────


def test_gitleaks_parse_fields_namespaced_and_redacted():
    findings = parse_gitleaks_report(_load("gitleaks-report.json"))
    assert len(findings) == 1
    f = findings[0]
    assert f.rule_id == "gitleaks:github-pat"
    assert f.category == "secrets"
    assert f.severity == "SEV1"
    assert f.file_path == "src/app.py"
    assert f.line_start == 12 and f.line_end == 12
    rendered = _no_secret_in(f)
    assert _TOKEN not in rendered
    assert "[REDACTED]" in rendered
    assert f.evidence["scanner"] == "gitleaks"


def test_gitleaks_parse_tolerates_garbage_input():
    assert parse_gitleaks_report(None) == []
    assert parse_gitleaks_report({"nope": True}) == []


# ── Semgrep parser ────────────────────────────────────────────────────────


def test_semgrep_parse_maps_severity_and_lines():
    findings = parse_semgrep_report(_load("semgrep-report.json"))
    assert len(findings) == 2
    eval_f = next(f for f in findings if "eval-detected" in f.rule_id)
    shell_f = next(f for f in findings if "subprocess-shell-true" in f.rule_id)
    assert eval_f.rule_id.startswith("semgrep:python.lang.security.audit")
    assert eval_f.severity == "SEV2"  # WARNING -> SEV2
    assert eval_f.category == "sast"
    assert eval_f.file_path == "src/app.py"
    assert eval_f.line_start == 18
    assert shell_f.line_start == 24
    assert _TOKEN not in _no_secret_in(eval_f)


def test_semgrep_parse_tolerates_garbage_input():
    assert parse_semgrep_report({}) == []
    assert parse_semgrep_report({"results": ["broken", {"no": "vals"}]}) == []


# ── Trivy parser ──────────────────────────────────────────────────────────


def test_trivy_parse_dependency_and_misconfig():
    findings = parse_trivy_report(_load("trivy-report.json"))
    dep = [f for f in findings if f.category == "dependency_vulnerability"]
    iac = [f for f in findings if f.category == "iac"]
    assert len(dep) == 2 and len(iac) == 1
    r1 = dep[0]
    assert r1.rule_id == "dep-vuln:pypi:requests:CVE-2018-18074"
    assert r1.severity == "SEV2"  # HIGH
    assert r1.evidence["fixed"] == "2.20.0"
    assert r1.evidence["ecosystem"] == "pypi"  # inferred from manifest name
    iac_f = iac[0]
    assert iac_f.rule_id == "trivy:KSV104"
    assert iac_f.severity == "SEV2"
    assert iac_f.file_path == "k8s/deploy.yaml"
    assert iac_f.line_start == 16 and iac_f.line_end == 20
    assert "NET_ADMIN" in iac_f.title


def test_trivy_parse_tolerates_garbage_input():
    assert parse_trivy_report({}) == []
    assert parse_trivy_report({"Results": [3, "no", {"Target": "x"}]}) == []


# ── OSV parser ────────────────────────────────────────────────────────────


def test_osv_parse_extracts_aliases_fixed_and_severity():
    report = _load("osv-report.json")
    findings = parse_osv_report(report, workdir=str(FIXTURES))
    ids = {f.rule_id for f in findings}
    assert "dep-vuln:pypi:requests:CVE-2018-18074" in ids
    assert "dep-vuln:pypi:flask:CVE-2018-1000656" in ids
    req = next(f for f in findings if "requests" in f.rule_id)
    assert req.evidence["aliases"] == ["PYSEC-2018-41"]
    assert req.evidence["fixed"] == "2.20.0"
    assert req.severity == "SEV2"  # CVSS 8.1 band


def test_osv_parse_relativizes_absolute_paths():
    report = _load("osv-report.json")
    report["results"][0]["source"]["path"] = r"C:\temp\rise-scan-xyz\requirements.txt"
    findings = parse_osv_report(report, workdir=r"C:\temp\rise-scan-xyz")
    assert all(f.file_path.startswith("requirements.txt") for f in findings)


def test_osv_parse_source_variants():
    base = _load("osv-report.json")
    pkg_block = base["results"][0]["packages"][0]
    out = parse_osv_report(
        {"results": [{"source": [{"path": "a.txt"}], "packages": [pkg_block]}]}, "w"
    )
    assert out[0].file_path == "a.txt"
    out = parse_osv_report(
        {"results": [{"source": "b.txt", "packages": [pkg_block]}]}, "w"
    )
    assert out[0].file_path == "b.txt"
    out = parse_osv_report({"results": [{"packages": [pkg_block]}]}, "w")
    assert out[0].file_path == "unknown-manifest"


# ── Cross-scanner merge ───────────────────────────────────────────────────


def _trivy_dep(
    pkg="requests", vid="CVE-2018-18074", eco="pypi", sev="SEV2", fixed="2.20.0"
):
    return _raw(
        rule_id=f"dep-vuln:{eco}:{pkg}:{vid}",
        category="dependency_vulnerability",
        severity=sev,
        title=f"{vid}: {pkg} 2.19.0",
        file_path="requirements.txt",
        evidence={
            "scanner": "trivy",
            "vuln_id": vid,
            "pkg": pkg,
            "ecosystem": eco,
            "installed": "2.19.0",
            "fixed": fixed,
        },
    )


def _osv_dep(
    pkg="requests",
    vid="CVE-2018-18074",
    aliases=("PYSEC-2018-41",),
    eco="pypi",
    sev="SEV3",
    fixed="2.20.0",
):
    return _raw(
        rule_id=f"dep-vuln:{eco}:{pkg}:{vid}",
        category="dependency_vulnerability",
        severity=sev,
        title=f"{vid}: {pkg} 2.19.0",
        file_path="requirements.txt",
        evidence={
            "scanner": "osv-scanner",
            "vuln_id": vid,
            "pkg": pkg,
            "ecosystem": eco,
            "installed": "2.19.0",
            "fixed": fixed,
            "aliases": list(aliases),
        },
    )


def test_merge_joins_trivy_and_osv_by_alias_intersection():
    merged = merge_dependency_vulns([_trivy_dep(), _osv_dep()])
    assert len(merged) == 1
    m = merged[0]
    assert m.rule_id == "dep-vuln:pypi:requests:CVE-2018-18074"
    assert m.evidence["scanners"] == ["trivy", "osv-scanner"]
    assert set(m.evidence["aliases"]) == {"PYSEC-2018-41"}
    assert m.evidence["fixed"] == "2.20.0"


def test_merge_goes_through_alias_not_raw_id():
    # Trivy reports the CVE id; OSV reports only the GHSA alias for the same flaw.
    merged = merge_dependency_vulns(
        [
            _trivy_dep(vid="CVE-2018-18074"),
            _osv_dep(vid="GHSA-hkmf-w2z5-cpwx", aliases=("CVE-2018-18074",)),
        ]
    )
    assert len(merged) == 1


def test_merge_keeps_distinct_packages_separate():
    merged = merge_dependency_vulns(
        [_trivy_dep(pkg="requests"), _trivy_dep(pkg="flask", vid="CVE-2018-1000656")]
    )
    assert len(merged) == 2


def test_merge_normalizes_lone_ecosystem_spelling():
    # A single OSV finding uses "PyPI"; the canonical rule_id must spell "pypi".
    merged = merge_dependency_vulns([_osv_dep(eco="PyPI")])
    assert merged[0].rule_id == "dep-vuln:pypi:requests:CVE-2018-18074"


def test_merge_prefers_highest_fixed_version():
    merged = merge_dependency_vulns(
        [_trivy_dep(fixed="2.20.0"), _osv_dep(fixed="2.31.0")]
    )
    assert merged[0].evidence["fixed"] == "2.31.0"


def test_merge_leaves_non_dependency_findings_untouched():
    sast = _raw(rule_id="semgrep:x", category="sast")
    assert merge_dependency_vulns([sast]) == [sast]


# ── Selection / incompleteness semantics ──────────────────────────────────


def test_scanner_selection_off_and_auto(monkeypatch):
    monkeypatch.delenv("RISE_SECURITY_SCANNERS", raising=False)
    assert set(scanner_selection()) == {"gitleaks", "semgrep", "trivy", "osv-scanner"}
    for off in ("off", "none", "", "disabled"):
        monkeypatch.setenv("RISE_SECURITY_SCANNERS", off)
        assert scanner_selection() == {}
    monkeypatch.setenv("RISE_SECURITY_SCANNERS", "gitleaks,trivy")
    assert scanner_selection() == {"gitleaks": True, "trivy": True}
    monkeypatch.setenv("RISE_SECURITY_SCANNERS", "gitleaks, bogus ,")
    assert scanner_selection() == {"gitleaks": True}


def _status(**states):
    return {
        "scanners": {
            name: {"state": state, "findings": 0} for name, state in states.items()
        }
    }


def test_scan_is_incomplete_matrix(monkeypatch):
    monkeypatch.setenv("RISE_SECURITY_SCANNERS", "auto")
    # auto + unavailable = tolerated
    assert scan_is_incomplete(_status(gitleaks="unavailable")) is False
    # auto + error/timeout = incomplete
    assert scan_is_incomplete(_status(semgrep="error")) is True
    assert scan_is_incomplete(_status(trivy="timeout")) is True
    # explicitly requested + unavailable = incomplete
    monkeypatch.setenv("RISE_SECURITY_SCANNERS", "gitleaks,trivy")
    assert scan_is_incomplete(_status(gitleaks="unavailable", trivy="ok")) is True
    assert scan_is_incomplete(_status(gitleaks="ok", trivy="ok")) is False
    assert scan_is_incomplete({"collection_error": "boom"}) is True
    assert scan_is_incomplete({}) is False


# ── Runner / subprocess handling ──────────────────────────────────────────


def test_resolve_binary_env_override_first(monkeypatch):
    monkeypatch.setenv("RISE_TEST_TOOL", str(Path.home()))
    assert runner_mod.resolve_binary("RISE_TEST_TOOL", "nonexistent-xyz.exe") == str(
        Path.home()
    )
    monkeypatch.delenv("RISE_TEST_TOOL", raising=False)
    v = runner_mod.resolve_binary("RISE_TEST_TOOL", "python.exe")
    assert v
    assert (
        runner_mod.resolve_binary("RISE_TEST_TOOL", "definitely-not-a-real-binary.exe")
        == ""
    )


def test_resolve_binary_finds_bare_name_on_linux(monkeypatch, tmp_path):
    """collect.py passes "gitleaks.exe" etc.; on Linux the installed binary is
    named "gitleaks", so resolution must also try the bare name — otherwise a
    correctly installed scanner (e.g. in the Docker image) reads unavailable."""
    monkeypatch.delenv("RISE_TEST_TOOL", raising=False)
    fake = tmp_path / "gitleaks"
    fake.write_text("")
    monkeypatch.setattr(
        runner_mod.shutil,
        "which",
        lambda name: str(fake) if name == "gitleaks" else None,
    )
    assert runner_mod.resolve_binary("RISE_TEST_TOOL", "gitleaks.exe") == str(fake)


def test_run_command_times_out_and_reports_unavailable():
    res = run_command(
        [sys.executable, "-c", "import time; time.sleep(5)"], timeout_s=0.5
    )
    assert res.timed_out and not res.ok
    res = run_command(["definitely-missing-scanner-file.exe", "--x"])
    assert res.unavailable and not res.timed_out


def test_run_command_exit_codes_are_not_failures():
    res = run_command([sys.executable, "-c", "import sys; sys.exit(3)"])
    assert res.ok and res.exit_code == 3


def test_materialize_files_stops_traversal_and_writes_rest(tmp_path):
    files = {
        "src/ok.py": "x",
        "../evil.py": "x",
        "C:\\abs.py": "x",
        "..\\win_evil.py": "x",
        "nested/dir/a.yaml": "y",
        "": "empty-name",
    }
    count = runner_mod.materialize_files(files, str(tmp_path))
    assert count == 2
    assert (tmp_path / "src" / "ok.py").read_text(encoding="utf-8") == "x"
    assert (tmp_path / "nested" / "dir" / "a.yaml").read_text(encoding="utf-8") == "y"
    assert not list(tmp_path.glob("*evil*"))


def test_temp_workdir_and_cleanup(tmp_path):
    wd, n = runner_mod.temp_workdir({"a.txt": "one"})
    try:
        assert n == 1 and Path(wd).is_dir()
    finally:
        runner_mod.cleanup_workdir(wd)
    assert not Path(wd).exists()
    runner_mod.cleanup_workdir("nonexistent-dir-xyz")  # never raises


# ── Builtin secret redaction (defense-in-depth across the fabric) ─────────


def test_synthetic_token_constant_matches_canned_report():
    assert _TOKEN == _load("gitleaks-report.json")[0]["Secret"]
    assert _TOKEN.startswith("ghp_") and len(_TOKEN) == 40


def test_builtin_secrets_snippet_redacted():
    token = _TOKEN_B
    findings = scan_local_files({"src/leak.py": f'token = "{token}"\n'})
    secret_findings = [f for f in findings if f.category == "secrets"]
    assert secret_findings, [f.rule_id for f in findings]
    rendered = " ".join(_no_secret_in(f) for f in secret_findings)
    assert token not in rendered
    assert "[REDACTED]" in rendered


# ── Full pipeline: execute_scan with mocked external collection ───────────

_engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
Base.metadata.create_all(bind=_engine)
_Session = sessionmaker(autocommit=False, autoflush=False, bind=_engine)

_TENANT = uuid.UUID("cccccccc-cccc-cccc-cccc-cccccccccccc")


@pytest.fixture()
def _db(monkeypatch):
    import db.session as _sess

    real = _sess.SessionLocal
    _sess.SessionLocal = _Session
    with _Session() as db:
        if db.get(Tenant, _TENANT) is None:
            db.add(Tenant(id=_TENANT, name="S"))
            db.commit()
    yield _Session
    _sess.SessionLocal = real


def _seed_scan():
    with _Session() as db:
        project = Project(
            id=uuid.uuid4(),
            tenant_id=_TENANT,
            name=f"sec-{uuid.uuid4().hex[:6]}",
            environment="production",
            repo_url="https://github.com/acme/shop",
            default_branch="main",
            status="monitoring",
        )
        db.add(project)
        db.flush()
        scan = RepoScan(
            id=uuid.uuid4(),
            tenant_id=_TENANT,
            project_id=project.id,
            trigger="manual",
            status="queued",
            branch="main",
        )
        db.add(scan)
        db.commit()
        return project.id, scan.id


def test_execute_scan_persists_external_findings_and_status(_db, monkeypatch):
    p_id, s_id = _seed_scan()

    ext_finding = _osv_dep()  # dep-vuln finding with canonical rule id
    status = {
        "scanners": {
            "gitleaks": {"state": "ok", "findings": 0},
            "semgrep": {"state": "ok", "findings": 0},
            "trivy": {"state": "ok", "findings": 0},
            "osv-scanner": {"state": "ok", "findings": 1},
        },
        "workdir_files": 1,
    }

    def _fake_collect(files):
        return [ext_finding], status

    import apps.api.src.services.repo_scan_runner as _runner

    monkeypatch.setattr(_runner, "_collect_external", _fake_collect)
    files = {"requirements.txt": "requests==2.19.0\n", "src/a.py": "x = 1\n"}
    result = asyncio.run(
        execute_scan(s_id, files_override=files, commit_override="d" * 40)
    )
    assert result["ok"] is True
    assert result["status"] == "completed"

    with _Session() as db:
        scan = db.get(RepoScan, s_id)
        assert scan.status == "completed"
        # scanner_status stores the full status bundle ({scanners, workdir_files})
        assert scan.stats["scanner_status"]["scanners"]["osv-scanner"]["state"] == "ok"
        rows = (
            db.execute(
                select(RepoFinding).where(
                    RepoFinding.project_id == p_id,
                    RepoFinding.rule_id == "dep-vuln:pypi:requests:CVE-2018-18074",
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].incident_id is not None
        assert rows[0].fingerprint == fingerprint_for(
            str(p_id), rows[0].rule_id, "requirements.txt"
        )


def test_execute_scan_runs_scanners_off_event_loop_thread(_db, monkeypatch):
    """Builtin + external scanner work must not run on the event-loop thread:
    external subprocesses can block for minutes (per-scanner timeouts), which
    would freeze the whole API. Both passes go through asyncio.to_thread."""
    import threading

    import apps.api.src.services.repo_scan_runner as _runner
    import apps.api.src.services.repo_scanner as _scanner_mod

    p_id, s_id = _seed_scan()
    main_ident = threading.main_thread().ident
    seen: dict[str, int] = {}

    def _fake_collect(files):
        seen["external"] = threading.get_ident()
        return [], {"scanners": {}}

    real_scan_local = _scanner_mod.scan_local_files

    def _spy_scan_local(files):
        seen["builtin"] = threading.get_ident()
        return real_scan_local(files)

    monkeypatch.setattr(_runner, "_collect_external", _fake_collect)
    monkeypatch.setattr(_scanner_mod, "scan_local_files", _spy_scan_local)
    result = asyncio.run(
        execute_scan(s_id, files_override={"src/a.py": "x = 1\n"}, commit_override="a" * 40)
    )
    assert result["ok"] is True, result
    assert seen["external"] != main_ident
    assert seen["builtin"] != main_ident


def test_fetch_rate_limit_classified_before_access_denied():
    """403 + rate-limit evidence must classify as rate_limited, not
    access_denied (the access-denied branch previously shadowed it)."""
    import httpx as _httpx

    def _handler(request):
        return _httpx.Response(
            403,
            json={"message": "API rate limit exceeded"},
            headers={"x-ratelimit-remaining": "0"},
        )

    client = _httpx.AsyncClient(transport=_httpx.MockTransport(_handler))
    files, _sha, stats = asyncio.run(
        fetch_repo_files("acme", "shop", "main", client=client)
    )
    assert files == {}
    assert stats["error"] == "rate_limited"


def test_fetch_blob_http_failure_counted_in_stats():
    """A blob fetch HTTP failure means that file was NOT scanned — it is
    counted separately from benign skips (oversize/non-UTF8/skip-dirs)."""
    import httpx as _httpx

    def _handler(request):
        if "/git/blobs/" in str(request.url):
            return _httpx.Response(500, json={"message": "boom"})
        if "/git/ref/" in str(request.url):
            return _httpx.Response(200, json={"object": {"sha": "a" * 40}})
        return _httpx.Response(200, json={
            "sha": "b" * 40,
            "truncated": False,
            "tree": [{"type": "blob", "path": "src/a.py", "sha": "c" * 40, "size": 10}],
        })

    client = _httpx.AsyncClient(transport=_httpx.MockTransport(_handler))
    files, _sha, stats = asyncio.run(
        fetch_repo_files("acme", "shop", "main", client=client)
    )
    assert files == {}
    assert stats.get("blob_fetch_failures") == 1


def test_finish_scan_truncated_fetch_marks_incomplete(_db, monkeypatch):
    """A scan whose fetch was truncated (tree or caps) or lost blobs to HTTP
    failures must finish 'incomplete', never a clean 'completed'."""
    import apps.api.src.services.repo_scan_runner as _runner

    p_id, s_id = _seed_scan()
    monkeypatch.setattr(_runner, "_collect_external", lambda files: ([], {"scanners": {}}))
    with _Session() as db:
        scan = db.get(RepoScan, s_id)
        project = db.get(Project, p_id)
        scan_q = db.query(RepoScan).filter_by(id=s_id).first()
        assert scan_q is not None and scan is not None and project is not None
        result = _runner._finish_scan(
            db, scan, project, "main", "d" * 40, {"src/a.py": "x = 1\n"}, [],
            {"files_fetched": 1, "tree_truncated": True},
            scanner_status={"scanners": {}},
        )
    assert result["ok"] is True
    with _Session() as db:
        assert db.get(RepoScan, s_id).status == "incomplete"


def test_execute_scan_marks_status_incomplete_when_scanner_errors(_db, monkeypatch):
    _, s_id = _seed_scan()
    status = {"scanners": {"semgrep": {"state": "error", "findings": 0}}}
    import apps.api.src.services.repo_scan_runner as _runner

    monkeypatch.setattr(_runner, "_collect_external", lambda files: ([], status))
    files = {"requirements.txt": "requests==2.19.0\n"}
    result = asyncio.run(
        execute_scan(s_id, files_override=files, commit_override="e" * 40)
    )
    assert result["ok"] is True
    # The runner's return value must not claim "completed" when a scanner failed.
    assert result["status"] == "incomplete"
    with _Session() as db:
        scan = db.get(RepoScan, s_id)
        # Honest incompleteness: builtin findings landed, but a scanner failed.
        assert scan.status == "incomplete"
        assert scan.stats["scanner_status"]["scanners"]["semgrep"]["state"] == "error"


def test_execute_scan_dedups_internal_findings_across_scans(_db, monkeypatch):
    p_id, s_id = _seed_scan()
    import apps.api.src.services.repo_scan_runner as _runner

    monkeypatch.setattr(
        _runner, "_collect_external", lambda files: ([], {"scanners": {}})
    )
    files = {"src/same.py": 'AWS_KEY = "AKIAIOSFODNN7EXAMPLE"\n'}
    r1 = asyncio.run(execute_scan(s_id, files_override=files, commit_override="f" * 40))
    assert r1["ok"] and r1["new_findings"] >= 1
    with _Session() as db:
        scan2 = RepoScan(
            id=uuid.uuid4(),
            tenant_id=_TENANT,
            project_id=p_id,
            trigger="manual",
            status="queued",
            branch="main",
        )
        db.add(scan2)
        db.commit()
        s2_id = scan2.id
    r2 = asyncio.run(
        execute_scan(s2_id, files_override=files, commit_override="f" * 40)
    )
    assert r2["ok"] and r2["new_findings"] == 0


# ── LIVE: real binaries against the synthetic fixture repos ───────────────


def _fixture_files(root: Path) -> dict[str, str]:
    files = {}
    for p in root.rglob("*"):
        if p.is_file():
            files[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
    return files


@pytest.mark.integration
def test_live_gitleaks_adapter_redacts(tmp_path):
    binary = runner_mod.resolve_binary("RISE_GITLEAKS_BIN", "gitleaks.exe")
    if not binary:
        pytest.skip("gitleaks binary not installed")
    (tmp_path / "leak.py").write_text(f'GITHUB_TOKEN = "{_TOKEN}"\n', encoding="utf-8")
    result = run_gitleaks(str(tmp_path), binary, timeout_s=60.0)
    assert result.state == "ok"
    assert len(result.findings) == 1
    assert "[REDACTED]" in _no_secret_in(result.findings[0])


@pytest.mark.integration
def test_live_collection_finds_all_categories_and_redacts():
    files = _fixture_files(FIXTURES / "vuln-repo")
    if len(files) < 3:
        pytest.skip("fixture tree incomplete")
    findings, status = collect_mod.collect_external_findings(files)
    states = {name: v["state"] for name, v in status["scanners"].items()}
    for scanner in ("gitleaks", "semgrep", "trivy", "osv-scanner"):
        assert states.get(scanner) == "ok", status
    rule_ids = {f.rule_id for f in findings}
    assert any(r.startswith("gitleaks:") for r in rule_ids)
    assert any(r.startswith("semgrep:") for r in rule_ids)
    assert any(r.startswith("trivy:") for r in rule_ids)
    assert any(r.startswith("dep-vuln:pypi:flask:") for r in rule_ids)
    # cross-scanner dedup: requests CVE-2018-18074 reported by Trivy + OSV merges
    req = [f for f in findings if f.rule_id == "dep-vuln:pypi:requests:CVE-2018-18074"]
    if len(req) == 1:
        assert set(req[0].evidence.get("scanners") or []) >= {"trivy", "osv-scanner"}
    # the synthetic token never escapes redaction
    blob = json.dumps([_no_secret_in(f) for f in findings])
    assert _TOKEN not in blob


@pytest.mark.integration
def test_live_collection_clean_repo_negative():
    files = _fixture_files(FIXTURES / "clean-repo")
    if len(files) < 2:
        pytest.skip("fixture tree incomplete")
    findings, _status = collect_mod.collect_external_findings(files)
    secrets = [f for f in findings if f.category == "secrets"]
    sast = [f for f in findings if f.category == "sast"]
    assert not secrets and not sast
