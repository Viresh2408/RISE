"""Deploy workflows must perform a real build + Helm rollout, not placeholders."""

from __future__ import annotations

from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[1]
_WORKFLOWS = _ROOT / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((_WORKFLOWS / name).read_text(encoding="utf-8"))


def _steps(workflow: dict) -> str:
    return yaml.safe_dump(workflow)


def test_staging_workflow_builds_and_deploys_helm():
    text = (_WORKFLOWS / "deploy-staging.yml").read_text(encoding="utf-8")
    workflow = _load("deploy-staging.yml")

    assert "docker/build-push-action" in text
    assert "helm upgrade --install" in text
    assert "--atomic" in text
    assert "STAGING_KUBE_CONFIG" in text
    assert "exit 1" in text  # fail closed when the kubeconfig secret is absent
    assert "Placeholder deploy step" not in text
    assert "jobs" in workflow


def test_staging_workflow_builds_dashboard_image():
    """Dashboard image must be built and pushed alongside the API image."""
    text = (_WORKFLOWS / "deploy-staging.yml").read_text(encoding="utf-8")
    assert "apps/dashboard/Dockerfile" in text
    assert "rise-dashboard" in text
    assert "dashboard.image.repository" in text
    assert "dashboard.image.tag" in text
    assert "rise-dashboard rollout" in text.lower() or "rise-dashboard --timeout" in text


def test_prod_workflow_builds_and_deploys_helm_atomically():
    text = (_WORKFLOWS / "deploy-prod.yml").read_text(encoding="utf-8")
    workflow = _load("deploy-prod.yml")

    assert "docker/build-push-action" in text
    assert "helm upgrade --install" in text
    assert "--atomic" in text
    assert "PROD_KUBE_CONFIG" in text
    assert "PROD_DATABASE_URL" in text
    assert "Canary Health Check Gate" not in text
    assert "Canary 10%" not in text
    assert "jobs" in workflow


def test_prod_workflow_builds_dashboard_image():
    """Dashboard image must be built and pushed alongside the API image."""
    text = (_WORKFLOWS / "deploy-prod.yml").read_text(encoding="utf-8")
    assert "apps/dashboard/Dockerfile" in text
    assert "rise-dashboard" in text
    assert "dashboard.image.repository" in text
    assert "dashboard.image.tag" in text


def test_canary_is_disabled_without_a_canary_workload():
    for values in ("values.yaml", "values-staging.yaml", "values-prod.yaml"):
        data = yaml.safe_load(
            (_ROOT / "infra" / "k8s" / "helm" / values).read_text(encoding="utf-8")
        )
        assert data["canary"]["enabled"] is False

    prod_overlay = yaml.safe_load(
        (_ROOT / "infra" / "k8s" / "overlays" / "prod" / "kustomization.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert "canary-ingress.yaml" not in prod_overlay["resources"]


def test_helm_values_include_dashboard_config():
    """values.yaml, values-staging.yaml and values-prod.yaml must define a dashboard section."""
    for values_file in ("values.yaml", "values-staging.yaml", "values-prod.yaml"):
        data = yaml.safe_load(
            (_ROOT / "infra" / "k8s" / "helm" / values_file).read_text(encoding="utf-8")
        )
        assert "dashboard" in data, f"{values_file} is missing the dashboard key"
        assert "enabled" in data["dashboard"], f"{values_file} dashboard section missing 'enabled'"
        assert "image" in data["dashboard"], f"{values_file} dashboard section missing 'image'"


def test_dashboard_dockerfile_exists():
    """The dashboard Dockerfile must exist so the deploy workflows can build it."""
    dockerfile = _ROOT / "apps" / "dashboard" / "Dockerfile"
    assert dockerfile.exists(), "apps/dashboard/Dockerfile is missing"
    content = dockerfile.read_text(encoding="utf-8")
    assert "rise-dashboard" in content.lower() or "next" in content.lower()
    assert "FROM node" in content
