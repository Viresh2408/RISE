from pathlib import Path

from eval.validate_rca_dataset import validate


def test_scenario_template_is_schema_valid_but_unreviewed():
    template = Path("eval/golden_dataset/rca_scenario_template.json")
    report = validate(template)
    assert report["status"] == "PASS"
    assert report["issues"] == []
    assert report["peer_reviewed"] == 0
    assert report["release_eligible"] is False


def test_rca_dataset_schema_valid_and_peer_reviewed():
    report = validate()
    assert report["status"] == "PASS"
    assert report["issues"] == []
    assert report["count"] >= 50
    assert report["peer_reviewed"] == report["count"]
    assert report["release_eligible"] is True
    assert report["release_blockers"] == []
