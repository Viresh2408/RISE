from __future__ import annotations

import tomllib
from pathlib import Path

import yaml

from scripts import sign_phase6_waivers


ROOT = Path(__file__).resolve().parents[1]
EXPIRY = "2027-01-31"


def test_waiver_files_match_inventory_and_have_no_approval():
    trivy = yaml.safe_load((ROOT / ".trivyignore.yaml").read_text(encoding="utf-8"))
    osv = tomllib.loads((ROOT / "osv-scanner.toml").read_text(encoding="utf-8"))
    inventory = (ROOT / "docs/reports/phase6-waiver-inventory.md").read_text(
        encoding="utf-8"
    )

    rows = {}
    for line in inventory.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        advisory_id = cells[0].strip("`")
        rows[advisory_id] = {"source": cells[1], "expiry": cells[4], "owner": cells[5]}

    trivy_entries = trivy["vulnerabilities"]
    osv_entries = osv["IgnoredVulns"]
    assert len(trivy_entries) == 81
    assert len(osv_entries) == 66
    assert len(rows) == 145

    for entry in trivy_entries:
        row = rows[entry["id"]]
        assert "Trivy" in row["source"]
        assert entry["expired_at"].isoformat() == row["expiry"] == EXPIRY

    for entry in osv_entries:
        row = rows[entry["id"]]
        assert "OSV" in row["source"]
        assert entry["ignoreUntil"].isoformat() == row["expiry"] == EXPIRY

    assert all(not row["owner"] for row in rows.values())
    assert "UNSIGNED" in inventory
    for field in (
        "Waiver owner name:",
        "Role / title:",
        "Date (YYYY-MM-DD):",
        "Reviewing PR / ticket:",
        "Signature / approval ref:",
    ):
        value = next(
            line.split(":", 1)[1]
            for line in inventory.splitlines()
            if line.startswith(field)
        )
        assert value.strip() == "[blank]"


def test_waiver_signoff_script_cannot_synthesize_approval(capsys):
    assert sign_phase6_waivers.main() == 2
    assert "authorized human" in capsys.readouterr().err
