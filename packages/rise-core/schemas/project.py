"""Pydantic v2 DTOs for the Project aggregate."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

ProjectStatus = Literal["onboarding", "monitoring", "paused", "archived"]


class ProjectCreateDTO(BaseModel):
    name: str = Field(..., max_length=255)
    description: Optional[str] = None
    environment: str = Field(..., description="e.g. production, staging, development")
    tags: list[str] = Field(default_factory=list)
    repo_url: Optional[str] = None
    default_branch: Optional[str] = None
    deploy_config: dict[str, Any] = Field(default_factory=dict)
    runtime_config: dict[str, Any] = Field(default_factory=dict)
    health_config: dict[str, Any] = Field(default_factory=dict)


class ProjectSummaryDTO(BaseModel):
    """List-row shape for GET /projects (consumed by WS-5)."""
    id: str
    name: str
    environment: str
    status: ProjectStatus
    created_at: str


class ProjectDTO(ProjectSummaryDTO):
    """Detail shape for GET /projects/{id} (consumed by WS-1/WS-5)."""
    description: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    repo_url: Optional[str] = None
    default_branch: Optional[str] = None
    deploy_config: dict[str, Any] = Field(default_factory=dict)
    runtime_config: dict[str, Any] = Field(default_factory=dict)
    health_config: dict[str, Any] = Field(default_factory=dict)
    created_by: Optional[str] = None
