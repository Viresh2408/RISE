"""Validate RCA golden dataset against the release gate in docs/evaluation-methodology.md.

This validator never claims release eligibility. It reports objective gaps.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DATASET = Path(__file__).resolve().parent / "golden_dataset" / "rca_scenarios.json"
REQUIRED_TOP = {
    "id",
    "title",
    "service",
    "raw_evidence",
    "answer_key",
    "mechanism_rubric",
    "peer_reviewed",
}
REQUIRED_ANSWER = {"ground_truth_root_cause", "provenance", "verified_by"}
REQUIRED_RUBRIC = {
    "primary_components",
    "causal_mechanisms",
    "causal_trigger",
    "hallucination_check",
}


def validate(path: Path = DATASET) -> dict[str, Any]:
    scenarios = json.loads(path.read_text(encoding="utf-8"))
    issues: list[str] = []
    if not isinstance(scenarios, list):
        return {"status": "FAIL", "issues": ["dataset must be a JSON list"], "count": 0}
    ids = [s.get("id") for s in scenarios if isinstance(s, dict)]
    if len(ids) != len(set(ids)):
        issues.append("duplicate scenario ids")
    peer_reviewed = 0
    for idx, scenario in enumerate(scenarios):
        if not isinstance(scenario, dict):
            issues.append(f"scenario[{idx}] is not an object")
            continue
        missing = sorted(REQUIRED_TOP - set(scenario.keys()))
        if missing:
            issues.append(
                f"scenario {scenario.get('id', idx)} missing fields: {missing}"
            )
        answer_key = scenario.get("answer_key") or {}
        rubric = scenario.get("mechanism_rubric") or {}
        if not REQUIRED_ANSWER.issubset(answer_key):
            issues.append(
                f"scenario {scenario.get('id', idx)} answer_key missing {sorted(REQUIRED_ANSWER - set(answer_key.keys()))}"
            )
        if not REQUIRED_RUBRIC.issubset(rubric):
            issues.append(
                f"scenario {scenario.get('id', idx)} mechanism_rubric missing {sorted(REQUIRED_RUBRIC - set(rubric.keys()))}"
            )
        if scenario.get("peer_reviewed") is True:
            peer_reviewed += 1
    count = len(scenarios)
    release_blockers = []
    if count < 50:
        release_blockers.append(f"count {count} < 50")
    if peer_reviewed != count:
        release_blockers.append(f"peer_reviewed {peer_reviewed}/{count}")
    return {
        "status": "PASS" if not issues else "FAIL",
        "dataset": str(path),
        "count": count,
        "peer_reviewed": peer_reviewed,
        "release_eligible": len(release_blockers) == 0 and not issues,
        "release_blockers": release_blockers,
        "issues": issues,
    }


def main() -> int:
    report = validate()
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
