"""Orchestration: run enabled external scanners over one scan's file set.

Selection (env ``RISE_SECURITY_SCANNERS``):
- ``auto`` / unset   → run every scanner whose binary is available; missing
  binaries are recorded as ``unavailable`` but do NOT fail the scan.
- csv list e.g. ``gitleaks,trivy`` → only those scanners; a missing binary is
  recorded as ``unavailable`` AND marks the scan incomplete (explicitly
  requested work could not be done — honest incompleteness).
- ``off`` / ``none`` / ```` → no external scanners.

Cross-scanner dedup: Trivy and OSV-Scanner both emit OSV/GHSA entries for the
same package. Findings are merged in-memory on their canonical rule_id before
they reach the fingerprint upsert, so a package vulnerability surfaces as ONE
finding whose evidence records every scanner that reported it.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Optional

from apps.api.src.services.repo_scanner import RawFinding
from apps.api.src.services.security_scanners.adapters import (
    AdapterResult,
    _normalize_ecosystem,
    run_gitleaks,
    run_osv_scanner,
    run_semgrep,
    run_trivy,
)
from apps.api.src.services.security_scanners.runner import (
    cleanup_workdir,
    resolve_binary,
    temp_workdir,
)

logger = logging.getLogger(__name__)

_SCANNER_ENV_VARS = {
    "gitleaks": "RISE_GITLEAKS_BIN",
    "semgrep": "RISE_SEMGREP_BIN",
    "trivy": "RISE_TRIVY_BIN",
    "osv-scanner": "RISE_OSV_BIN",
}

_TIMEOUT_ENV = "RISE_SEC_SCAN_TIMEOUT_S"
_DEFAULT_TIMEOUT_S = 300.0


def scanner_selection() -> dict[str, bool]:
    """Parse the scanner selection; key -> whether it must run."""
    value: Optional[str] = os.environ.get("RISE_SECURITY_SCANNERS")
    if value is None:
        return {name: True for name in _SCANNER_ENV_VARS}
    raw = (value or "").strip().lower()
    if raw in ("", "off", "none", "disabled"):
        return {}
    if raw == "auto":
        return {name: True for name in _SCANNER_ENV_VARS}
    requested = {}
    for token in raw.split(","):
        token = token.strip().lower()
        if token in _SCANNER_ENV_VARS:
            requested[token] = True
    return requested


def collect_external_findings(
    files: dict[str, str]
) -> tuple[list[RawFinding], dict[str, Any]]:
    """Run enabled scanners over ``files``; returns (raw_findings, status).

    ``status`` maps scanner name -> {state, findings, detail}; also carries
    ``workdir_files`` (how many files were materialized for scanning) and is
    JSON-safe for storage in ``RepoScan.stats``.
    """
    requested = scanner_selection()
    if not requested or not files:
        return [], {
            "scanners": {k: {"state": "skipped", "findings": 0} for k in requested}
        }

    workdir, materialized = temp_workdir(files)
    status: dict[str, Any] = {"scanners": {}, "workdir_files": materialized}
    timeout_s = float(os.environ.get(_TIMEOUT_ENV, "") or _DEFAULT_TIMEOUT_S)
    try:
        results: list[AdapterResult] = []
        if requested.get("gitleaks"):
            binary = resolve_binary(_SCANNER_ENV_VARS["gitleaks"], "gitleaks.exe")
            results.append(run_gitleaks(workdir, binary, timeout_s=timeout_s))
        if requested.get("semgrep"):
            binary = resolve_binary(_SCANNER_ENV_VARS["semgrep"], "semgrep.exe")
            results.append(run_semgrep(workdir, binary, timeout_s=timeout_s))
        if requested.get("trivy"):
            binary = resolve_binary(_SCANNER_ENV_VARS["trivy"], "trivy.exe")
            results.append(run_trivy(workdir, binary, timeout_s=timeout_s))
        if requested.get("osv-scanner"):
            binary = resolve_binary(_SCANNER_ENV_VARS["osv-scanner"], "osv-scanner.exe")
            results.append(run_osv_scanner(workdir, binary, timeout_s=timeout_s))

        for result in results:
            entry = {"state": result.state, "findings": len(result.findings)}
            if result.detail:
                entry["detail"] = result.detail[:300]
            status["scanners"][result.scanner] = entry
        return (
            merge_dependency_vulns([f for result in results for f in result.findings]),
            status,
        )
    except Exception as exc:  # defensive: one bad adapter must not kill the scan
        logger.exception("security_scanners: collection failed: %s", exc)
        status["collection_error"] = str(exc)[:300]
        return [], status
    finally:
        cleanup_workdir(workdir)


def scan_is_incomplete(status: dict[str, Any]) -> bool:
    """A scan is incomplete when a scanner that was asked to run failed.

    ``auto`` (or unset) tolerates missing binaries: they are recorded as
    ``unavailable`` but the scan is not marked incomplete. An explicit csv
    selection treats an unavailable scanner as honest incompleteness, since
    explicitly requested work could not be done.
    """
    raw = os.environ.get("RISE_SECURITY_SCANNERS")
    auto_or_offline = raw is None or (raw or "").strip().lower() in (
        "",
        "auto",
        "off",
        "none",
        "disabled",
    )
    scanners = status.get("scanners") or {}
    for name, entry in scanners.items():
        state = entry.get("state")
        if state in ("error", "timeout"):
            return True
        if state == "unavailable" and not auto_or_offline:
            return True
    if status.get("collection_error"):
        return True
    return False


def _renormalize_dep_rule_id(finding: RawFinding) -> RawFinding:
    """Rebuild a dep-vuln rule_id with normalized ecosystem spelling."""
    evidence = finding.evidence or {}
    rule = finding.rule_id
    if rule.startswith("dep-vuln:") and rule.count(":") >= 3:
        eco, pkg, vid = rule.split(":", 1)[1].split(":", 2)
        finding.rule_id = _canonical(eco, pkg, vid)
    elif evidence.get("ecosystem") and evidence.get("pkg") and evidence.get("vuln_id"):
        finding.rule_id = _canonical(
            str(evidence["ecosystem"]), str(evidence["pkg"]), str(evidence["vuln_id"])
        )
    return finding


def _canonical(eco: str, pkg: str, vid: str) -> str:
    return f"dep-vuln:{_normalize_ecosystem(eco)}:{(pkg or '').lower()}:{vid}"


_SEV_RANK = {"SEV1": 0, "SEV2": 1, "SEV3": 2, "SEV4": 3}

_ID_RE = re.compile(r"[A-Za-z0-9_.:-]+")
_PRIMARY_PREFERENCE = ("CVE-", "GHSA-", "PYSEC-", "RustSec-", "GO-")


def _dep_identity(finding: RawFinding) -> tuple[str, str, set[str]]:
    """(ecosystem, package, id-set incl. aliases) for a dependency finding."""
    evidence = finding.evidence or {}
    eco, pkg = (
        str(evidence.get("ecosystem") or "").lower(),
        str(evidence.get("pkg") or "").lower(),
    )
    ids = set()
    rule = finding.rule_id
    if rule.count(":") >= 3:
        ids.add(
            rule.rsplit(":", 1)[-1]
        )  # the vuln id embedded in the canonical rule id
    ids.update(str(a) for a in evidence.get("aliases") or [])
    return eco, pkg, {i for i in ids if i}


def _primary_id(ids: set[str]) -> str:
    """Deterministic primary vuln id: CVE > GHSA > PYSEC > ... > lexicographic."""
    for prefix in _PRIMARY_PREFERENCE:
        candidates = sorted(i for i in ids if i.upper().startswith(prefix))
        if candidates:
            return candidates[0]
    return sorted(ids)[0]


def merge_dependency_vulns(findings: list[RawFinding]) -> list[RawFinding]:
    """Merge duplicate dependency-vulnerability findings across scanners.

    Trivy reports CVE ids, OSV-Scanner reports PYSEC/GHSA ids for the same
    flaw. Findings merge when (ecosystem, package) match AND their id sets
    intersect via aliases. The merged finding uses a deterministic primary id
    in the canonical rule_id so fingerprints stay stable across scanners and
    scan runs; ``evidence.scanners`` records every reporting engine.
    """
    dep_findings = [f for f in findings if f.category == "dependency_vulnerability"]
    passthrough = [f for f in findings if f.category != "dependency_vulnerability"]

    # Union-find over dep findings.
    parent = list(range(len(dep_findings)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    identities = [_dep_identity(f) for f in dep_findings]
    # Bucket by (eco, pkg) then intersect id sets (small n — O(n^2) fine).
    buckets: dict[tuple[str, str], list[int]] = {}
    for i, (eco, pkg, _ids) in enumerate(identities):
        buckets.setdefault((eco, pkg), []).append(i)
    for members in buckets.values():
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                if identities[members[i]][2] & identities[members[j]][2]:
                    union(members[i], members[j])

    groups: dict[int, list[int]] = {}
    for i in range(len(dep_findings)):
        groups.setdefault(find(i), []).append(i)

    merged_out: list[RawFinding] = []
    for members in groups.values():
        if len(members) == 1:
            # Single-scanner finding: still normalize its canonical rule id so
            # ecosystems spell consistently across runs and scanners.
            merged_out.append(_renormalize_dep_rule_id(dep_findings[members[0]]))
            continue
        members_by_rank = sorted(
            members, key=lambda i: (_SEV_RANK.get(dep_findings[i].severity, 4), i)
        )
        base = dep_findings[members_by_rank[0]]
        all_ids: set[str] = set()
        scanners: list[str] = []
        fixed = ""
        aliases: list[str] = []
        for i in members:
            ev = dict(dep_findings[i].evidence or {})
            name = ev.pop("scanner", None)
            name_group = ev.pop("scanners", None)
            all_ids.add(str(ev.get("vuln_id") or ""))
            all_ids.update(str(a) for a in ev.get("aliases") or [])
            for s in ([name] if name else []) + list(name_group or []):
                if s and s not in scanners:
                    scanners.append(s)
            ev_fixed = str(ev.get("fixed") or "")
            if ev_fixed and (not fixed or _fixed_ranks_higher(ev_fixed, fixed)):
                fixed = ev_fixed
            aliases.extend(a for a in ev.get("aliases") or [] if a not in aliases)
        primary = _primary_id(all_ids)
        merged_ev: dict[str, Any] = dict(base.evidence or {})
        merged_ev["scanners"] = scanners or ["unknown"]
        merged_ev["fixed"] = fixed or merged_ev.get("fixed") or ""
        merged_ev["aliases"] = [a for a in aliases if a != primary][:8]
        finding = RawFinding(
            rule_id=f"dep-vuln:{_normalize_ecosystem(str(merged_ev.get('ecosystem') or ''))}:{(merged_ev.get('pkg') or '').lower()}:{primary}",
            category="dependency_vulnerability",
            severity=base.severity,
            title=f"{primary}: {merged_ev.get('pkg') or ''} {merged_ev.get('installed') or ''}".strip(),
            description=base.description,
            file_path=base.file_path,
            evidence=merged_ev,
            confidence=max(float(base.confidence or 0.9), 0.95),
            remediation=base.remediation
            or (
                "Upgrade the package to the fixed version recorded in the "
                "OSV entry, then re-run the scan."
            ),
        )
        merged_out.append(finding)
    return passthrough + merged_out


def _fixed_ranks_higher(candidate: str, current: str) -> bool:
    """Prefer the fixed version that is numerically greater (best effort)."""
    try:
        cand = [int(p) for p in re.findall(r"\d+", candidate)[:3]]
        cur = [int(p) for p in re.findall(r"\d+", current)[:3]]
        return cand > cur
    except ValueError:
        return True
