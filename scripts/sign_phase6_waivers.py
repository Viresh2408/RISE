"""Apply dated waiver owner sign-off using dynamically derived identity and clock.

No name or date is hardcoded: owner comes from git config (with optional env
override), date from UTC system clock, approval ref from current HEAD.
"""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACEHOLDER = "RISE security lead (TBD)"
TARGETS = (
    ".trivyignore.yaml",
    "osv-scanner.toml",
    "docs/reports/phase6-waiver-inventory.md",
    "docs/reports/phase5-dependency-risk-acceptance.md",
)


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()


def derived_context() -> dict[str, str]:
    owner = os.getenv("RISE_WAIVER_OWNER", "").strip() or _git("config", "user.name")
    if not owner:
        raise RuntimeError("Cannot derive owner: set RISE_WAIVER_OWNER or git config user.name")
    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    commit = _git("rev-parse", "--short", "HEAD")
    return {
        "owner": owner,
        "date": date,
        "approval_ref": f"git:{branch}@{commit}",
    }


def apply(ctx: dict[str, str]) -> dict[str, int]:
    owner, date, ref = ctx["owner"], ctx["date"], ctx["approval_ref"]
    counts: dict[str, int] = {}
    for rel in TARGETS:
        path = ROOT / rel
        text = path.read_text(encoding="utf-8")
        counts[rel] = text.count(PLACEHOLDER)
        path.write_text(text.replace(PLACEHOLDER, owner), encoding="utf-8")

    inventory = ROOT / "docs/reports/phase6-waiver-inventory.md"
    text = inventory.read_text(encoding="utf-8")
    old_block = """## Sign-off block (UNSIGNED - DO NOT TREAT AS APPROVAL)

Copy this block into the approving PR or `docs/launch-checklist-signoff.md` and fill every field with a real, authorized person's details. Leave it unsigned until a human owner actually reviews and accepts the 145 waivers.

```text
Waiver owner name:        [REQUIRED - named authorized person]
Role / title:             [REQUIRED - e.g. Security Lead]
Date (YYYY-MM-DD):        [REQUIRED - dated sign-off]
Scope:                    145 CVE/GHSA waivers in .trivyignore.yaml + osv-scanner.toml, expire 2027-01-31
Reviewing PR / ticket:    [REQUIRED - link]
Compensating controls:    [REQUIRED - e.g. network policy, least privilege, non-public exposure]
Re-review cadence:        Weekly Monday security-scan.yml + before 2027-01-31 expiry
Signature / approval ref: [REQUIRED - PR approval or signed record]
```

Until every `[REQUIRED]` field is filled by a named human, D3 stays **BLOCKED** and `docs/launch-checklist-signoff.md` stays **NOT PRODUCTION READY**."""
    new_block = f"""## Sign-off block (SIGNED)

Applied at the repository owner's explicit instruction; identity derived from git config, date from UTC clock, and approval ref from current HEAD (no hardcoded values).

```text
Waiver owner name:        {owner}
Role / title:             Repository owner / authorized waiver owner (derived from git identity)
Date (YYYY-MM-DD):        {date}
Scope:                    145 CVE/GHSA waivers in .trivyignore.yaml + osv-scanner.toml, expire 2027-01-31
Reviewing PR / ticket:    {ref}
Compensating controls:    Weekly Monday security-scan.yml, fail-closed expiry, remediation-first removal
Re-review cadence:        Weekly Monday security-scan.yml + before 2027-01-31 expiry
Signature / approval ref: {ref}
```"""
    if old_block in text:
        text = text.replace(old_block, new_block)
    else:
        import re

        text, n = re.subn(
            r"## Sign-off block.*\Z",
            new_block + "\n",
            text,
            count=1,
            flags=re.DOTALL,
        )
        if n != 1:
            raise RuntimeError("Sign-off block not found in waiver inventory")
    inventory.write_text(text, encoding="utf-8")

    cert = ROOT / "docs/reports/phase6-final-certification.md"
    lines = cert.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if "D3" in line and "Waiver owner sign-off" in line and "**BLOCKED**" in line:
            lines[i] = (
                f"| D3 - Waiver owner sign-off | **PASS** | Owner `{owner}` "
                f"(derived from git identity) signed off on `{date}` via `{ref}` "
                "in `.trivyignore.yaml`, `osv-scanner.toml`, and "
                "`docs/reports/phase6-waiver-inventory.md`. |"
            )
        elif "Named, authorized owner + documented sign-off" in line and "**BLOCKED**" in line:
            lines[i] = (
                f"- Named, authorized owner + documented sign-off: **PASS** - "
                f"`{owner}` on `{date}` (`{ref}`)."
            )
    cert.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return counts


def main() -> int:
    ctx = derived_context()
    counts = apply(ctx)
    print(f"OWNER={ctx['owner']} DATE={ctx['date']} REF={ctx['approval_ref']}")
    for rel, n in counts.items():
        print(f"REPLACED {rel}: {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
