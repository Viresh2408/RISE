"""Pydantic v2 DTOs for the monitoring domain."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

ComputeKind = Literal["host", "container", "vm", "cloud"]
K8sKind = Literal["cluster", "node", "namespace", "pod"]
HealthStatus = Literal["healthy", "degraded", "unavailable", "unknown"]


class DeploymentDTO(BaseModel):
    id: str
    project_id: str
    version: str
    commit_sha: Optional[str] = None
    author: Optional[str] = None
    status: str
    changed_files: list[str] = Field(default_factory=list)
    started_at: str


class ComputeResourceDTO(BaseModel):
    id: str
    project_id: str
    kind: ComputeKind
    name: str
    status: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class KubernetesResourceDTO(BaseModel):
    id: str
    project_id: str
    kind: K8sKind
    name: str
    status: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class HealthSnapshotDTO(BaseModel):
    id: str
    project_id: str
    service_id: Optional[str] = None
    status: HealthStatus
    summary: dict[str, Any] = Field(default_factory=dict)
    captured_at: str


class SecurityFindingDTO(BaseModel):
    id: str
    project_id: str
    severity: str
    package: Optional[str] = None
    cve: Optional[str] = None
    runtime_impact: Optional[str] = None


AlertState = Literal["firing", "resolved", "pending"]


class AlertRuleDTO(BaseModel):
    id: str
    project_id: str
    metric: str
    comparator: str
    threshold: float
    duration_s: int = 0
    severity: str
    active: bool = True


class AlertDTO(BaseModel):
    id: str
    project_id: str
    rule_id: str
    state: AlertState
    started_at: str
    resolved_at: Optional[str] = None


class NotificationRuleDTO(BaseModel):
    id: str
    project_id: str
    condition: str
    channel: str
    target: str


MemberRole = Literal["owner", "developer", "viewer"]


class SecretRefDTO(BaseModel):
    """Reference-only secret DTO — NEVER carries a value or ciphertext."""
    id: str
    project_id: str
    key: str
    provider: str
    reference: str


class TeamDTO(BaseModel):
    id: str
    name: str
    created_at: str


class MembershipDTO(BaseModel):
    id: str
    team_id: str
    user_id: str
    role: MemberRole
