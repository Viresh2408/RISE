"""Subprocess runner for security scanner binaries.

Guarantees:
- bounded runtime (per-scanner timeout) and bounded output capture
- binaries resolved from an explicit override env var first, then PATH
- scanner subprocesses are treated as untrusted external processes: their
  JSON output is parsed defensively and never executed
- no secrets ever appear in logs: the caller must redact before persisting
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

MAX_OUTPUT_BYTES = 2_000_000  # 2 MB of captured stdout is plenty for one scan
KNOWN_TOOL_DIR = Path(
    os.environ.get(
        "RISE_SECURITY_TOOLS_DIR",
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "security-tools"),
    )
)


@dataclass
class CommandResult:
    ok: bool  # process ran and exited (any exit code) without timeouts/startup failure
    timed_out: bool
    unavailable: bool  # binary not present
    exit_code: Optional[int]
    stdout: str
    stderr: str
    error: Optional[str] = None


def resolve_binary(env_var: str, exe_name: str) -> str:
    """Resolve a scanner binary: env override → PATH → known local install dir.

    Callers pass Windows-style names ("gitleaks.exe"); on Linux the installed
    binary carries no suffix, so the bare name is tried as well — PATH first,
    then the known install dir. Returns "" when nothing is located (honest
    unavailability).
    """
    override = (os.environ.get(env_var, "") or "").strip()
    if override:
        return override
    names = [exe_name]
    bare = exe_name[:-4] if exe_name.lower().endswith(".exe") else ""
    if bare and bare != exe_name:
        names.append(bare)
    for name in names:
        which = shutil.which(name)
        if which:
            return which
    for name in names:
        candidate = KNOWN_TOOL_DIR / name
        if candidate.is_file():
            return str(candidate)
    return ""


def truncate_output(text: str) -> str:
    if len(text) <= MAX_OUTPUT_BYTES:
        return text
    return text[:MAX_OUTPUT_BYTES] + "\n[OUTPUT TRUNCATED]"


def run_command(
    cmd: list[str],
    *,
    cwd: Optional[str] = None,
    timeout_s: float = 120.0,
    extra_env: Optional[dict[str, str]] = None,
) -> CommandResult:
    """Run one scanner subprocess with a hard timeout and bounded capture.

    A nonzero exit code is NOT a CommandResult failure (exit codes carry
    findings semantics per scanner); only timeouts and spawn failures are.
    """
    env = {**os.environ, **(extra_env or {})}
    try:
        proc = subprocess.run(  # noqa: S603 (cmd is assembled internally, never from request data)
            cmd,
            cwd=cwd,
            timeout=timeout_s,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except subprocess.TimeoutExpired:
        return CommandResult(
            ok=False,
            timed_out=True,
            unavailable=False,
            exit_code=None,
            stdout="",
            stderr="",
            error=f"timeout after {timeout_s:g}s",
        )
    except FileNotFoundError:
        return CommandResult(
            ok=False,
            timed_out=False,
            unavailable=True,
            exit_code=None,
            stdout="",
            stderr="",
            error="binary not found at invocation",
        )
    except OSError as exc:
        return CommandResult(
            ok=False,
            timed_out=False,
            unavailable=True,
            exit_code=None,
            stdout="",
            stderr="",
            error=f"spawn failed: {exc}",
        )
    return CommandResult(
        ok=True,
        timed_out=False,
        unavailable=False,
        exit_code=proc.returncode,
        stdout=truncate_output(proc.stdout or ""),
        stderr=truncate_output(proc.stderr or ""),
        error=None,
    )


def materialize_files(files: dict[str, str], workdir: str) -> int:
    """Write {relpath: content} into workdir (creating subdirectories as needed).

    Paths are repo-relative. Absolute paths, drive letters, UNC paths, and
    ``..`` traversal are refused (scanner ran on content we fetched via
    GitHub API, so nothing legitimate carries those).
    """
    written = 0
    for rel, content in files.items():
        if not isinstance(content, str) or not rel:
            continue
        normalized = Path(rel.replace("\\", "/"))
        posix = normalized.as_posix()
        if (
            normalized.is_absolute()
            or normalized.drive
            or ".." in normalized.parts
            or re.match(r"^[A-Za-z]:", posix)
            or posix.startswith("//")
        ):
            continue
        target = Path(workdir) / normalized
        if not str(target.resolve()).startswith(str(Path(workdir).resolve())):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_text(content, encoding="utf-8")
            written += 1
        except OSError:
            logger.exception("security_scanners: failed to materialize %s", rel)
    return written


def temp_workdir(files: dict[str, str]) -> tuple[str, int]:
    path = tempfile.mkdtemp(prefix="rise-scan-")
    count = materialize_files(files, path)
    return path, count


def cleanup_workdir(path: str) -> None:
    """Best-effort removal of a scan workdir (never raises)."""
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:  # noqa: BLE001
        logger.exception("security_scanners: workdir cleanup failed for %s", path)
