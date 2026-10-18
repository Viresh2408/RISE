"""Scanner adapters: external scanner JSON -> builtin RawFinding.

Each adapter:
- resolves its binary ("" => unavailable)
- runs with a hard timeout and bounded output
- parses JSON defensively (bad JSON / schema drift => error, never crash)
- returns RawFinding objects with rule_ids namespaced as ``<scanner>:...`` so
  fingerprints can never collide across scanners (repo_scanner.fingerprint_for
  uses ``project|rule_id|file_path``)

Secrets category findings are ALWAYS redacted before returning: matched
values become ``[REDACTED]`` and never reach the DB, API, or logs.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Optional

from apps.api.src.services.repo_scanner import RawFinding
from apps.api.src.services.security_scanners.redaction import redact_findings

# _REMEDIATION texts live in repo_scanner; adapters ship their own where the
# external scanner provides better, rule-specific guidance.
_SEV_MAP_EXT = {
    "CRITICAL": "SEV1",
    "HIGH": "SEV2",
    "MODERATE": "SEV3",
    "MEDIUM": "SEV3",
    "LOW": "SEV4",
    "UNKNOWN": "SEV4",
    "ERROR": "SEV1",
    "WARNING": "SEV2",
    "INFO": "SEV4",
}


def _map_severity(value: str, default: str = "SEV3") -> str:
    return _SEV_MAP_EXT.get((value or "").strip().upper(), default)


def _relativize(workdir: str, path: str) -> str:
    """Make paths repo-relative so fingerprints are stable across scans
    (temp workdir prefixes must never leak into stored file paths)."""
    p = (path or "").replace("\\", "/")
    if not p:
        return p
    prefix = workdir.replace("\\", "/").rstrip("/") + "/"
    if p.startswith(prefix):
        p = p[len(prefix) :]
    return p.lstrip("/")


# Trivy reports the lockfile/manifest path in ``Target`` but does not always
# fill ``PkgPath``; infer the OSV-style ecosystem from the manifest name so
# dependency findings can merge across Trivy and OSV-Scanner.
_ECO_BY_MANIFEST: list[tuple[str, str]] = [
    ("requirements.txt", "pypi"),
    ("requirements-", "pypi"),
    ("pyproject.toml", "pypi"),
    ("poetry.lock", "pypi"),
    ("pipfile.lock", "pypi"),
    ("package.json", "npm"),
    ("package-lock.json", "npm"),
    ("yarn.lock", "npm"),
    ("pnpm-lock.yaml", "npm"),
    ("go.mod", "golang"),
    ("go.sum", "golang"),
    ("cargo.toml", "cargo"),
    ("cargo.lock", "cargo"),
    ("pom.xml", "maven"),
    ("build.gradle", "gradle"),
    ("gradle.lockfile", "gradle"),
    ("gemfile.lock", "rubygems"),
    ("composer.lock", "packagist"),
    ("packages.lock.json", "nuget"),
    (".csproj", "nuget"),
]


def _ecosystem_for_manifest(target: str, pkg_path: str) -> str:
    for name in (pkg_path, target):
        lowered = (name or "").replace("\\", "/").lower()
        base = lowered.rsplit("/", 1)[-1]
        for token, eco in _ECO_BY_MANIFEST:
            if (
                base == token
                or base.endswith(token)
                or ("/" + token.replace("...", "")) in lowered
            ):
                return eco
    return "unknown"


def _normalize_ecosystem(value: str) -> str:
    v = (value or "").strip().lower()
    return {
        "go": "golang",
        "gobinary": "golang",
        "python": "pypi",
        "pypi:": "pypi",
        "rubygems": "rubygems",
    }.get(v, v.rstrip(":"))


def _manifest_severity(scan_names: list[str]) -> str:
    """Map any scanner severity names attached by a manifest scanner."""
    rank = {"SEV1": 0, "SEV2": 1, "SEV3": 2, "SEV4": 3}
    best = "SEV4"
    for name in scan_names:
        mapped = _map_severity(name)
        if rank.get(mapped, 4) < rank.get(best, 4):
            best = mapped
    return best


@dataclass
class AdapterResult:
    scanner: str
    state: str  # ok | unavailable | error | timeout | skipped
    findings: list[RawFinding] = field(default_factory=list)
    detail: str = ""


def _parse_json(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"unparseable JSON output ({exc})") from exc


# ── Gitleaks ────────────────────────────────────────────────────────────────

_GITLEAKS_REMEDIATION = (
    "Rotate the exposed credential immediately (it must be treated as "
    "compromised), remove it from the repository and its Git history, then "
    "reference it from a secret manager or environment variable."
)


def run_gitleaks(
    workdir: str,
    binary: str,
    *,
    timeout_s: float = 120.0,
) -> AdapterResult:
    if not binary:
        return AdapterResult("gitleaks", "unavailable", detail="binary not found")
    # Use a repo-provided .gitleaks.toml when the scanned content ships one;
    # otherwise fall back to gitleaks default rules.
    local_config = os.path.join(workdir, ".gitleaks.toml")
    cmd = [binary, "detect", "--no-git", "--source", ".", "--report-format", "json"]
    if os.path.isfile(local_config):
        cmd += ["--config", ".gitleaks.toml"]
    cmd += [
        "--report-path",
        "gitleaks-report.json",
        "--redact",  # belt-and-braces: gitleaks redacts Secret/Match in the report
        "--exit-code",
        "0",
    ]
    from apps.api.src.services.security_scanners.runner import run_command

    result = run_command(
        cmd, cwd=workdir, timeout_s=timeout_s, extra_env={"GITLEAKS_LOG_LEVEL": "warn"}
    )
    if result.timed_out:
        return AdapterResult("gitleaks", "timeout", detail=result.error or "timeout")
    if result.unavailable:
        return AdapterResult("gitleaks", "unavailable", detail=result.error or "")
    if not result.ok:
        return AdapterResult("gitleaks", "error", detail=result.error or "spawn failed")
    report_file = os.path.join(workdir, "gitleaks-report.json")
    try:
        if not os.path.isfile(report_file):
            return AdapterResult(
                "gitleaks", "ok", detail="no report produced (likely skipped files)"
            )
        leaks = _parse_json(
            open(report_file, encoding="utf-8", errors="replace").read() or "[]"
        )
    except ValueError as exc:
        return AdapterResult("gitleaks", "error", detail=str(exc))
    findings = parse_gitleaks_report(leaks)
    return AdapterResult(
        "gitleaks",
        "ok",
        findings=findings,
        detail=f"{len(findings)} finding(s); exit={result.exit_code}",
    )


def parse_gitleaks_report(leaks: Any) -> list[RawFinding]:
    """Parse gitleaks JSON report (list of leak dicts) -> RawFinding list."""
    findings: list[RawFinding] = []
    for leak in leaks if isinstance(leaks, list) else []:
        if not isinstance(leak, dict):
            continue
        rule = str(leak.get("RuleID") or "gitleaks-unknown")
        path = str(leak.get("File") or "").replace("\\", "/")
        line_start = leak.get("StartLine")
        findings.append(
            RawFinding(
                rule_id=f"gitleaks:{rule}",
                category="secrets",
                severity="SEV1",
                title=f"Committed secret detected ({rule})",
                description=(
                    f"Gitleaks rule {rule} matched in {path}"
                    f"{f' at line {line_start}' if line_start is not None else ''}. "
                    "The credential value has been redacted from storage."
                ),
                file_path=path,
                line_start=_to_int(line_start),
                line_end=_to_int(leak.get("EndLine")) or _to_int(line_start),
                evidence={
                    "scanner": "gitleaks",
                    "rule_id": str(rule),
                    "fingerprint": str(leak.get("Fingerprint") or ""),
                    "snippet": redact_snippet_safe(str(leak.get("Match") or ""), leak),
                    "description_snippet": redact_snippet_safe(
                        str(leak.get("Description") or ""), leak
                    ),
                },
                confidence=0.9,
                remediation=_GITLEAKS_REMEDIATION,
            )
        )
    return redact_findings(findings, extra_secrets=collect_leak_values(leaks))


def collect_leak_values(leaks: Any) -> list[str]:
    vals: list[str] = []
    if isinstance(leaks, list):
        for leak in leaks:
            if isinstance(leak, dict) and leak.get("Secret"):
                vals.append(str(leak.get("Secret")))
    return vals


def redact_snippet_safe(snippet: str, leak: dict[str, Any]) -> str:
    secret = str(leak.get("Secret") or "")
    match = str(leak.get("Match") or "")
    for value in (secret, match):
        if value and value in snippet:
            return snippet.replace(value, "[REDACTED]")
    return "[REDACTED]" if snippet else snippet


# ── Semgrep ─────────────────────────────────────────────────────────────────

_SEMGREP_REMEDIATION = (
    "Follow the rule's remediation guidance: replace the flagged construct, "
    "validate inputs, and add a regression test for the fixed behaviour."
)


def run_semgrep(
    workdir: str,
    binary: str,
    *,
    timeout_s: float = 180.0,
    ruleset: Optional[str] = None,
) -> AdapterResult:
    if not binary:
        return AdapterResult("semgrep", "unavailable", detail="binary not found")
    config = ruleset or os.environ.get("RISE_SEMGREP_RULESET", "p/security-audit")
    cmd = [
        binary,
        "scan",
        "--config",
        config,
        "--json",
        "--metrics=off",
    ]
    from apps.api.src.services.security_scanners.runner import run_command

    result = run_command(
        cmd,
        cwd=workdir,
        timeout_s=timeout_s,
        extra_env={"SEMGREP_SEND_METRICS": "off", "PYTHONUTF8": "1"},
    )
    if result.timed_out:
        return AdapterResult("semgrep", "timeout", detail=result.error or "timeout")
    if result.unavailable:
        return AdapterResult("semgrep", "unavailable", detail=result.error or "")
    if not result.ok:
        return AdapterResult("semgrep", "error", detail=result.error or "spawn failed")
    try:
        report = _parse_json(result.stdout or "{}")
    except ValueError as exc:
        return AdapterResult("semgrep", "error", detail=str(exc))
    findings = parse_semgrep_report(report or {})
    errors = (report or {}).get("errors") or []
    detail = f"{len(findings)} finding(s); exit={result.exit_code}"
    if errors:
        detail += f"; engine errors={len(errors)}"
    return AdapterResult("semgrep", "ok", findings=findings, detail=detail)


def parse_semgrep_report(report: dict[str, Any]) -> list[RawFinding]:
    """Parse a semgrep --json report -> RawFinding list."""
    findings: list[RawFinding] = []
    for item in (report or {}).get("results") or []:
        if not isinstance(item, dict):
            continue
        check_id = str(item.get("check_id") or "semgrep-unknown")
        path = str(item.get("path") or "").replace("\\", "/")
        if check_id == "semgrep-unknown" and not path:
            continue  # no identifying data — unparseable entry, skipped honestly
        start = (item.get("start") or {}).get("line")
        end = (item.get("end") or {}).get("line")
        extra = item.get("extra") or {}
        severity = _map_severity(str(extra.get("severity") or ""), default="SEV2")
        message = str(extra.get("message") or "")
        # extra.lines can contain raw matched code — redact defensively.
        lines = str(extra.get("lines") or "")
        findings.append(
            RawFinding(
                rule_id=f"semgrep:{check_id}",
                category="sast",
                severity=severity,
                title=f"{check_id} in {path}"[:200],
                description=message[:500]
                or f"Semgrep rule {check_id} matched in {path}.",
                file_path=path,
                line_start=_to_int(start),
                line_end=_to_int(end),
                evidence={
                    "scanner": "semgrep",
                    "rule_id": check_id,
                    "snippet": lines[:1500],
                    "fix": str((extra.get("fix") or ""))[:500],
                },
                confidence=0.75,
                remediation=_SEMGREP_REMEDIATION,
            )
        )
    return redact_findings(findings)


# ── Trivy (fs: vuln + misconfig; secret scanning delegated to gitleaks) ─────

_TRIVY_VULN_REMEDIATION = (
    "Upgrade the package to the fixed version (see evidence); verify no "
    "breaking API change, then re-run the scan."
)
_TRIVY_MISCONFIG_REMEDIATION = (
    "Apply the configuration fix indicated by the rule; keep only the "
    "minimum privileges/features the workload really needs."
)


def _canonical_dep_rule_id(ecosystem: str, pkg: str, vuln_id: str) -> str:
    eco = _normalize_ecosystem(ecosystem)
    pkg_norm = (pkg or "").strip().lower()
    return f"dep-vuln:{eco}:{pkg_norm}:{vuln_id}"


def run_trivy(
    workdir: str,
    binary: str,
    *,
    timeout_s: float = 180.0,
) -> AdapterResult:
    if not binary:
        return AdapterResult("trivy", "unavailable", detail="binary not found")
    cmd = [
        binary,
        "fs",
        "--format",
        "json",
        "--scanners",
        "vuln,misconfig",
        "--skip-dirs",
        "node_modules,vendor",
        ".",
    ]
    from apps.api.src.services.security_scanners.runner import run_command

    result = run_command(cmd, cwd=workdir, timeout_s=timeout_s)
    if result.timed_out:
        return AdapterResult("trivy", "timeout", detail=result.error or "timeout")
    if result.unavailable:
        return AdapterResult("trivy", "unavailable", detail=result.error or "")
    if not result.ok:
        return AdapterResult("trivy", "error", detail=result.error or "spawn failed")
    try:
        report = _parse_json(result.stdout or "{}")
    except ValueError as exc:
        # Trivy may also write a downloaded-DB failure to stderr — surface it.
        err = ""
        try_err = result.stderr
        if try_err and ("DB" in try_err or "failed" in try_err.lower()):
            err = try_err[:300]
        return AdapterResult(
            "trivy", "error", detail=str(exc) + (f" ({err})" if err else "")
        )
    findings = parse_trivy_report(report or {})
    return AdapterResult(
        "trivy",
        "ok",
        findings=findings,
        detail=f"{len(findings)} finding(s); exit={result.exit_code}",
    )


def parse_trivy_report(report: dict[str, Any]) -> list[RawFinding]:
    """Parse a trivy fs --format json report -> RawFinding list."""
    findings: list[RawFinding] = []
    for res in (report or {}).get("Results") or []:
        if not isinstance(res, dict):
            continue
        manifest = str(res.get("Target") or "unknown-manifest").replace("\\", "/")
        eco_from_manifest = _ecosystem_for_manifest(
            str(res.get("Target") or ""), str(res.get("PkgPath") or "")
        )
        for vuln in res.get("Vulnerabilities") or []:
            if not isinstance(vuln, dict):
                continue
            vuln_id = str(vuln.get("VulnerabilityID") or "")
            pkg = str(vuln.get("PkgName") or "")
            eco = _normalize_ecosystem(eco_from_manifest)
            findings.append(
                RawFinding(
                    rule_id=_canonical_dep_rule_id(eco, pkg, vuln_id),
                    category="dependency_vulnerability",
                    severity=_map_severity(str(vuln.get("Severity") or "")),
                    title=f"{vuln_id}: {pkg} {vuln.get('InstalledVersion') or ''}".strip(),
                    description=str(
                        vuln.get("Description") or vuln.get("Title") or vuln_id
                    )[:600],
                    file_path=manifest,
                    evidence={
                        "scanner": "trivy",
                        "vuln_id": vuln_id,
                        "pkg": pkg,
                        "ecosystem": eco,
                        "installed": str(vuln.get("InstalledVersion") or ""),
                        "fixed": str(vuln.get("FixedVersion") or ""),
                        "primary_url": str(vuln.get("PrimaryURL") or ""),
                        "references": [
                            str(r) for r in (vuln.get("References") or [])[:4]
                        ],
                    },
                    confidence=0.95,
                    remediation=_TRIVY_VULN_REMEDIATION,
                )
            )
        for mis in res.get("Misconfigurations") or []:
            if not isinstance(mis, dict):
                continue
            cause = mis.get("CauseMetadata") or {}
            findings.append(
                RawFinding(
                    rule_id=f"trivy:{mis.get('ID')}",
                    category="iac",
                    severity=_map_severity(str(mis.get("Severity") or "")),
                    title=str(
                        mis.get("Title") or (mis.get("ID") or "misconfiguration")
                    ),
                    description=(
                        str(mis.get("Description") or "")[:600]
                        + (
                            " Resolution: " + str(mis.get("Resolution"))
                            if mis.get("Resolution")
                            else ""
                        )
                    ),
                    file_path=manifest,
                    line_start=_to_int(cause.get("StartLine")),
                    line_end=_to_int(cause.get("EndLine")),
                    evidence={
                        "scanner": "trivy",
                        "rule_id": str(mis.get("ID") or ""),
                        "message": str(mis.get("Message") or "")[:300],
                        "primary_url": str(mis.get("PrimaryURL") or ""),
                        "snippet": redact_text_safe(str(cause.get("Code") or "")),
                    },
                    confidence=0.85,
                    remediation=_TRIVY_MISCONFIG_REMEDIATION,
                )
            )
    findings = redact_findings(findings)
    return findings


def redact_text_safe(text: str) -> str:
    from apps.api.src.services.security_scanners.redaction import redact_text

    return redact_text(text)


# ── OSV-Scanner ─────────────────────────────────────────────────────────────

_OSV_REMEDIATION = (
    "Upgrade the package to the fixed version recorded in the OSV entry, "
    "then re-run the scan to confirm the vulnerability is resolved."
)


def run_osv_scanner(
    workdir: str,
    binary: str,
    *,
    timeout_s: float = 120.0,
) -> AdapterResult:
    if not binary:
        return AdapterResult("osv-scanner", "unavailable", detail="binary not found")
    cmd = [
        binary,
        "scan",
        "--format",
        "json",
        "--output",
        "osv-report.json",
        "--all-packages",
        ".",
    ]
    from apps.api.src.services.security_scanners.runner import run_command

    result = run_command(cmd, cwd=workdir, timeout_s=timeout_s)
    if result.timed_out:
        return AdapterResult("osv-scanner", "timeout", detail=result.error or "timeout")
    if result.unavailable:
        return AdapterResult("osv-scanner", "unavailable", detail=result.error or "")
    if not result.ok:
        return AdapterResult(
            "osv-scanner", "error", detail=result.error or "spawn failed"
        )
    report_file = os.path.join(workdir, "osv-report.json")
    try:
        report = _parse_json(
            open(report_file, encoding="utf-8", errors="replace").read() or "{}"
        )
    except (ValueError, OSError) as exc:
        return AdapterResult("osv-scanner", "error", detail=str(exc))
    findings = parse_osv_report(report or {}, workdir)
    return AdapterResult(
        "osv-scanner",
        "ok",
        findings=findings,
        detail=f"{len(findings)} finding(s); exit={result.exit_code}",
    )


def parse_osv_report(report: dict[str, Any], workdir: str) -> list[RawFinding]:
    """Parse an osv-scanner --format json report -> RawFinding list.

    ``workdir`` is required because OSV reports absolute scan-root paths in
    ``source.path``; they are relativized so stored fingerprints never leak
    the temporary workdir prefix.
    """
    findings: list[RawFinding] = []
    for res in (report or {}).get("results") or []:
        if not isinstance(res, dict):
            continue
        source = res.get("source")
        if isinstance(source, dict):
            manifest = _relativize(workdir, str(source.get("path") or ""))
        elif isinstance(source, list) and source:
            first = source[0]
            manifest = _relativize(
                workdir, str(first.get("path") if isinstance(first, dict) else first)
            )
        elif isinstance(source, str):
            manifest = _relativize(workdir, source)
        else:
            manifest = "unknown-manifest"
        for pkg_block in (
            res.get("packages")
            or (source.get("packages") if isinstance(source, dict) else None)
        ) or []:
            if not isinstance(pkg_block, dict):
                continue
            pkg = pkg_block.get("package") or {}
            pkg_name = str(pkg.get("name") or "")
            ecosystem = str(pkg.get("ecosystem") or "")
            seen_for_pkg = set()
            for vuln in pkg_block.get("vulnerabilities") or []:
                if not isinstance(vuln, dict):
                    continue
                vuln_id = str(vuln.get("id") or "")
                if vuln_id in seen_for_pkg:
                    # Alias duplicates inside one package block: record once.
                    continue
                seen_for_pkg.add(vuln_id)
                fixed = _fixed_version(vuln, pkg_name)
                sev_name = ""
                for sev in vuln.get("severity") or []:
                    if (
                        isinstance(sev, dict)
                        and sev.get("type") == "CVSS_V3"
                        and sev.get("score")
                    ):
                        sev_name = _cvss_to_name(str(sev.get("score")))
                        break
                findings.append(
                    RawFinding(
                        rule_id=_canonical_dep_rule_id(ecosystem, pkg_name, vuln_id),
                        category="dependency_vulnerability",
                        severity=_manifest_severity([sev_name] if sev_name else []),
                        title=f"{vuln_id}: {pkg_name} {pkg.get('version') or ''}".strip(),
                        description=redact_text_safe(
                            str(vuln.get("summary") or vuln.get("details") or vuln_id)[
                                :600
                            ]
                        ),
                        file_path=manifest,
                        evidence={
                            "scanner": "osv-scanner",
                            "vuln_id": vuln_id,
                            "pkg": pkg_name,
                            "ecosystem": ecosystem,
                            "installed": str(pkg.get("version") or ""),
                            "fixed": str(fixed or ""),
                            "aliases": [
                                str(a)
                                for a in (vuln.get("aliases") or [])[:6]
                                if str(a) != vuln_id
                            ],
                        },
                        confidence=0.95,
                        remediation=_OSV_REMEDIATION,
                    )
                )
    return redact_findings(findings)


def _cvss_to_name(cvss: str) -> str:
    """Coarse CVSS band -> scanner severity name (NOT a claim of precision)."""
    try:
        base = float(str(cvss).strip().split("(")[0])
    except ValueError:
        return ""
    if base >= 9.0:
        return "CRITICAL"
    if base >= 7.0:
        return "HIGH"
    if base >= 4.0:
        return "MEDIUM"
    return "LOW"


def _fixed_version(vuln: dict[str, Any], pkg_name: str) -> str:
    fixed = ""
    for affected in vuln.get("affected") or []:
        if (
            pkg_name
            and str(affected.get("package", {}).get("name") or "").lower()
            != pkg_name.lower()
        ):
            continue
        for rng in affected.get("ranges") or []:
            for event in rng.get("events") or []:
                if isinstance(event, dict) and event.get("fixed"):
                    fixed = str(event["fixed"])  # last fixed event wins
    return fixed


def _to_int(value: Any) -> Optional[int]:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None
