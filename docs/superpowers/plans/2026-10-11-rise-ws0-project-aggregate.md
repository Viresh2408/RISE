# RISE WS-0 — Project Aggregate + Monitoring-Domain Data Models Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Introduce a first-class `Project` aggregate and the monitoring-domain data models — project- and tenant-scoped, surviving the SQLite compile-down — as purely additive schema with no pipeline behavior change yet.

**Architecture:** Add new SQLAlchemy models to the single `db.base.Base` metadata alongside the existing 20 tables, matching the existing `tenant_id` + UUID(as_uuid=True) + JSONB + `func.now()` conventions. Project-scoping is enforced two ways: tenant isolation stays DB-enforced via Postgres RLS (one `tenant_isolation_policy` per new table, Postgres-only), and project isolation is an application-layer guarantee via a `project_scoped_query()` / `project_session()` helper that filters by `project_id` *within* the existing `tenant_session()`. Existing-table `project_id` columns are added **nullable** and backfilled to an explicit "Legacy" project so the entire existing unit + integration suite stays green; tightening to NOT NULL is deferred to the workstream that makes the pipeline project-aware. Schema evolves through one new Alembic revision `0008` (DDL) plus a `0009` data backfill, keeping exactly one Alembic head.

**Tech Stack:** Python (Poetry), SQLAlchemy 2.0 (`Mapped`/`mapped_column`, `DeclarativeBase`), Alembic, Pydantic v2 (`BaseModel`, `Field`, `Literal`), Postgres 16 + RLS / SQLite dev fallback, pytest. Windows/PowerShell primary; `poetry` is shell-agnostic.

**Spec:** `C:\Project\RISE\docs\superpowers\plans\2026-10-11-rise-spec-alignment.md` — section "WS-0 — Project aggregate + monitoring-domain data models" and the program-level "Global Constraints" + "Review Focus" sections (both bind every task here).

## Global Constraints

Copied verbatim from the program plan; every task's requirements implicitly include this section.

- **Project-scoping:** every new monitoring row carries `project_id` AND `tenant_id`; `project_id` never crosses tenants. (`Project`, `Team`, `Membership` carry `tenant_id` only — they are org-level, not project-scoped.)
- **NO raw time-series in SQL.** Do NOT create `MetricSample`/`LogEntry` tables — raw metrics live in Prometheus, logs in Loki. Persist only AGGREGATES (`HealthSnapshot`) and REFERENCES. `AlertRule` is user-facing config, not a trigger evaluated against a SQL table.
- **`Secret` stores references only** — `key` + `provider` + `reference` (ARN / vault path / env-var name). NO value, NO ciphertext, EVER.
- **SQLite dev fallback:** `conftest.py` compiles PG types down (`JSONB→JSON`, `UUID→TEXT`, strips `gen_random_uuid()` server defaults). Every NEW model using PG types/defaults MUST survive this patching. RLS is Postgres-only.
- **Every new table:** `tenant_id` + Postgres RLS policy (Postgres-only) + explicit `GRANT ... TO rise_app` (the `GRANT ON ALL TABLES` in migration 0001 is NOT retroactive to tables created later) + a cross-tenant AND cross-project isolation test.
- **Migrations:** a single new revision `0008` (DDL) + a `0009` data backfill creating one visible "Legacy" project per tenant and pointing existing services/incidents at it. ONE Alembic head only.
- **Must stay green on the SQLite unit path** (`poetry run pytest packages/rise-core/tests -q`); Postgres + RLS assertions go in `-m integration` tests.
- **Honesty invariant:** Legacy backfill must be explicit (a visible "Legacy" project), never silent reinterpretation of old rows. No behavior change to the pipeline — purely additive schema.
- **Pydantic v2 + MyPy strict typing.** Shared Pydantic schemas live in `packages/rise-core/schemas/`; SQLAlchemy models in `packages/rise-core/db/models.py`.
- **Platform:** Windows/PowerShell primary; `poetry` is shell-agnostic. All changes land via PRs to `main`.

## Review Focus

Input/failure classes WS-0 implies that are easy to leave uncovered — each pinned to the task whose tests exercise it, most likely to bite first.

- **A `Project` inserted between tenant and incident must not weaken tenant scoping** — blast-radius must stay within one tenant's services even though services now carry `project_id` (Task 6).
- **Qdrant knowledge search must stay tenant-scoped** with a project present — the search filter must still carry a `tenant_id` must-condition and never return another tenant's point (Task 6).
- **The audit hash-chain must stay per-tenant** — adding projects/incidents for a second tenant must not fork or invalidate the first tenant's chain (Task 6).
- **Existing rows with NULL `project_id`** after `0008` but before `0009` must not crash reads; the backfill must be an explicit, visible "Legacy" project, never a silent reinterpretation (Task 5).
- **A stray second migration head** must fail the build loudly rather than relying on single-owner discipline (Task 6).
- **`Secret` must never carry a value/ciphertext column** — the ORM model and the DTO expose only `key`/`provider`/`reference` (Task 4).
- **The reserved attribute name `metadata`** on `ComputeResource`/`KubernetesResource` must map to a DB column named `metadata` via a distinct Python attribute, or `Base.metadata.create_all` raises `InvalidRequestError` (Task 2).

## Shared Conventions & Interfaces (read before any task)

These names are fixed here; later workstreams (WS-1/2/3/4/5/7) consume them.

- **ORM (in `packages/rise-core/db/models.py`), new classes / tables:** `Project` (`projects`), `Deployment` (`deployments`), `ComputeResource` (`compute_resources`), `KubernetesResource` (`kubernetes_resources`), `HealthSnapshot` (`health_snapshots`), `SecurityFinding` (`security_findings`), `AlertRule` (`alert_rules`), `Alert` (`alerts`), `NotificationRule` (`notification_rules`), `Secret` (`secrets`), `Team` (`teams`), `Membership` (`memberships`).
- **`Project.id: Mapped[uuid.UUID]`** (PK). Every new table has `id: Mapped[uuid.UUID]` PK (`default=uuid.uuid4`) and `tenant_id: Mapped[uuid.UUID]` FK → `tenants.id`.
- **Added columns:** nullable `project_id: Mapped[Optional[uuid.UUID]]` FK → `projects.id` on `Service`, `Incident`, `RemediationAction`.
- **Session helpers (in `packages/rise-core/db/session.py`):**
  - `project_session(tenant_id: str, project_id: str, db: Optional[Session] = None) -> ContextManager[Session]` — wraps `tenant_session`, stashes `session.info["project_id"]`.
  - `project_scoped_query(session: Session, model: type, project_id) -> Select` — returns `select(model).where(model.project_id == project_id)`.
- **DTOs (`packages/rise-core/schemas/project.py`):** `ProjectStatus` (`Literal`), `ProjectCreateDTO`, `ProjectDTO`, `ProjectSummaryDTO`.
- **DTOs (`packages/rise-core/schemas/monitoring.py`):** `ComputeKind`, `K8sKind`, `HealthStatus`, `AlertState`, `MemberRole` (all `Literal`); `DeploymentDTO`, `ComputeResourceDTO`, `KubernetesResourceDTO`, `HealthSnapshotDTO`, `SecurityFindingDTO`, `AlertRuleDTO`, `AlertDTO`, `NotificationRuleDTO`, `SecretRefDTO`, `TeamDTO`, `MembershipDTO`. DTO `id`/`*_id` fields are `str` (serialized), matching `schemas/api.py`.
- **Migrations:** revision `0008_project_aggregate` (`down_revision = "0007_approval_intent"`); revision `0009_backfill_project_scope` (`down_revision = "0008_project_aggregate"`). Backfill constant `LEGACY_PROJECT_NAME = "Legacy"`.
- **Convention match (from existing models):** PK = `mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)`; `tenant_id = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)`; timestamps = `mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())`; JSON blobs = `JSONB` with Python `default=dict`/`default=list`. In migration DDL, PK uses `server_default=sa.text("gen_random_uuid()")` and timestamps `sa.text("now()")` (Postgres-only; models keep the Python-side defaults so SQLite `create_all` works).

---

### Task 1: Project aggregate + project scoping on existing tables

**Files:**
- Modify: `packages/rise-core/db/models.py` — add `Project`; add nullable `project_id` to `Service`, `Incident`, `RemediationAction`.
- Modify: `packages/rise-core/db/session.py` — add `project_session()` and `project_scoped_query()`.
- Create: `packages/rise-core/schemas/project.py` — Project DTOs.
- Create: `db/migrations/versions/0008_project_aggregate.py` — the single DDL revision; this task adds the `projects` table, the `project_id` columns, and the reusable RLS/grant helper + `NEW_TABLES` list (later tasks extend it).
- Create: `packages/rise-core/tests/test_project_models.py` — unit tests (SQLite).

**Interfaces:**
- Consumes: `db.base.Base`; existing `Service`, `Incident`, `RemediationAction`, `Tenant`, `User` models; `tenant_session` from `db.session`.
- Produces: `Project` (`projects`), `Project.id: Mapped[uuid.UUID]`; nullable `Service.project_id` / `Incident.project_id` / `RemediationAction.project_id`; `project_session(tenant_id, project_id, db=None)`; `project_scoped_query(session, model, project_id) -> Select`; `ProjectStatus`, `ProjectCreateDTO`, `ProjectDTO`, `ProjectSummaryDTO`; `0008_project_aggregate` migration with `NEW_TABLES` + `_apply_rls_and_grants()`.

- [ ] **Step 1: Write the failing test**

Create `packages/rise-core/tests/test_project_models.py`:

```python
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base
import db.models as m


@pytest.fixture
def session():
    # conftest.py (repo root) registers @compiles(JSONB/UUID, "sqlite") and strips
    # gen_random_uuid() server defaults, so create_all succeeds on SQLite.
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    maker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    s = maker()
    try:
        yield s
    finally:
        s.close()
        engine.dispose()


def test_project_row_roundtrips_on_sqlite(session: Session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    proj = m.Project(
        tenant_id=tenant.id, name="checkout", environment="production",
        status="onboarding", tags=["payments"],
        deploy_config={}, runtime_config={}, health_config={},
    )
    session.add(proj)
    session.flush()
    assert isinstance(proj.id, uuid.UUID)
    got = session.get(m.Project, proj.id)
    assert got.name == "checkout"
    assert got.tenant_id == tenant.id
    assert got.status == "onboarding"
    assert got.tags == ["payments"]
```

Append the scoping tests to the same file:

```python
def test_incident_project_id_is_nullable_and_settable(session: Session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    inc = m.Incident(tenant_id=tenant.id, title="x", status="open", severity="SEV2")
    session.add(inc)
    session.flush()
    assert inc.project_id is None  # additive: existing rows need no project
    proj = m.Project(tenant_id=tenant.id, name="p", environment="production", status="onboarding")
    session.add(proj)
    session.flush()
    inc.project_id = proj.id
    session.flush()
    assert session.get(m.Incident, inc.id).project_id == proj.id


def test_project_scoped_query_filters_by_project(session: Session):
    from db.session import project_scoped_query
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    p1 = m.Project(tenant_id=tenant.id, name="p1", environment="production", status="monitoring")
    p2 = m.Project(tenant_id=tenant.id, name="p2", environment="production", status="monitoring")
    session.add_all([p1, p2])
    session.flush()
    i1 = m.Incident(tenant_id=tenant.id, project_id=p1.id, title="a", status="open", severity="SEV2")
    i2 = m.Incident(tenant_id=tenant.id, project_id=p2.id, title="b", status="open", severity="SEV2")
    session.add_all([i1, i2])
    session.flush()
    rows = session.execute(project_scoped_query(session, m.Incident, p1.id)).scalars().all()
    assert [r.title for r in rows] == ["a"]


def test_project_session_stashes_project_id(session: Session):
    from db.session import project_session
    tid, pid = str(uuid.uuid4()), str(uuid.uuid4())
    with project_session(tid, pid, db=session) as s:
        assert s.info["project_id"] == pid
        assert s.info["tenant_id"] == tid
    assert "project_id" not in session.info
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest packages/rise-core/tests/test_project_models.py -q`
Expected: FAIL — `AttributeError: module 'db.models' has no attribute 'Project'` / `ImportError: cannot import name 'project_scoped_query'`.

- [ ] **Step 3a: Add the `Project` model**

In `packages/rise-core/db/models.py`, append after the existing models (reuses the already-imported `uuid`, `JSONB`, `UUID`, `String`, `Text`, `DateTime`, `ForeignKey`, `Index`, `func`, `text`, `Mapped`, `mapped_column`):

```python
class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    tags: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, default=list)
    environment: Mapped[str] = mapped_column(String(100), nullable=False)
    repo_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    default_branch: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    deploy_config: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    runtime_config: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    health_config: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="onboarding")
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("idx_projects_tenant_status", "tenant_id", "status"),
    )
```

- [ ] **Step 3b: Add nullable `project_id` to existing scoped tables**

Inside `class Service`, `class Incident`, and `class RemediationAction` in the same file, add this column (kept **nullable** — making it NOT NULL would break the ~18 existing test files that construct `Incident`/`Service` without a project, violating the "stay green / purely additive" constraints; tightening is deferred to the pipeline-project-aware workstream):

```python
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
```

- [ ] **Step 3c: Add the session scoping helpers**

In `packages/rise-core/db/session.py`, extend the top import `from sqlalchemy import create_engine, event, text` to also import `select` and `Select`:

```python
from sqlalchemy import create_engine, event, text, select
from sqlalchemy.sql import Select
```

Append at the end of the file:

```python
@contextmanager
def project_session(
    tenant_id: str, project_id: str, db: Optional[Session] = None
) -> Generator[Session, None, None]:
    """Scope a transaction to a tenant (RLS) AND stash the project for app-layer
    filtering. project_id is advisory metadata on session.info — tenant isolation
    stays DB-enforced via RLS; project isolation is enforced by project_scoped_query.
    """
    normalized_project = str(uuid.UUID(str(project_id)))
    with tenant_session(tenant_id, db) as session:
        previous_project = session.info.get("project_id")
        session.info["project_id"] = normalized_project
        try:
            yield session
        finally:
            if previous_project is None:
                session.info.pop("project_id", None)
            else:
                session.info["project_id"] = previous_project


def project_scoped_query(session: Session, model: type, project_id: Any) -> Select:
    """Build a project-scoped SELECT. Caller must already be inside tenant_session/
    project_session so RLS scopes the tenant; this adds the project_id predicate."""
    return select(model).where(model.project_id == project_id)
```

Add `Any` to the `typing` import line (`from typing import Any, Generator, Optional`).

- [ ] **Step 3d: Create the Project DTOs**

Create `packages/rise-core/schemas/project.py`:

```python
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
```

- [ ] **Step 3e: Create the `0008` DDL migration (projects slice)**

Create `db/migrations/versions/0008_project_aggregate.py`. Tasks 2–4 extend `upgrade()`/`downgrade()` and `NEW_TABLES`; this task establishes the file, the RLS/grant helper, and the `projects` + `project_id` slice:

```python
"""Project aggregate + monitoring-domain tables (additive DDL)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0008_project_aggregate"
down_revision = "0007_approval_intent"
branch_labels = None
depends_on = None

# Every new tenant-scoped table. The GRANT in 0001 ("ON ALL TABLES") is NOT
# retroactive, so each new table needs its own ENABLE/FORCE RLS + policy + GRANT.
# Tasks 2-4 append their table names here.
NEW_TABLES = [
    "projects",
]


def _apply_rls_and_grants(table_names: list[str]) -> None:
    for tbl in table_names:
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation_policy ON {tbl} "
            f"FOR ALL USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tbl} TO rise_app")


def _drop_rls(table_names: list[str]) -> None:
    for tbl in table_names:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_policy ON {tbl}")
        op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY")
```

Continue the same file with `upgrade()`/`downgrade()`:

```python
def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("tags", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("environment", sa.String(100), nullable=False),
        sa.Column("repo_url", sa.Text(), nullable=True),
        sa.Column("default_branch", sa.String(255), nullable=True),
        sa.Column("deploy_config", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("runtime_config", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("health_config", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(50), nullable=False, server_default="onboarding"),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_projects_tenant_status", "projects", ["tenant_id", "status"])

    # --- Task 2/3/4 insert their op.create_table(...) calls here ---

    _apply_rls_and_grants(NEW_TABLES)

    # project_id on existing scoped tables (nullable; backfilled in 0009).
    for tbl in ("services", "incidents", "remediation_actions"):
        op.add_column(tbl, sa.Column("project_id", postgresql.UUID(as_uuid=True),
                                     sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True))
        op.create_index(f"idx_{tbl}_project_id", tbl, ["project_id"])


def downgrade() -> None:
    for tbl in ("remediation_actions", "incidents", "services"):
        op.drop_index(f"idx_{tbl}_project_id", table_name=tbl)
        op.drop_column(tbl, "project_id")

    _drop_rls(NEW_TABLES)
    # --- Task 2/3/4 insert their op.drop_table(...) calls here (reverse order) ---
    op.drop_index("idx_projects_tenant_status", table_name="projects")
    op.drop_table("projects")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `poetry run pytest packages/rise-core/tests/test_project_models.py -q`
Expected: PASS (4 tests). Confirms `Project` + `project_id` columns + scoping helpers survive SQLite `create_all` with no conftest change. (No new PG type is introduced — only `JSONB`/`UUID`/`func.now()`/`default=uuid.uuid4`, all already handled by `conftest.py`. If a later column needs a new PG-only type or a model-level `gen_random_uuid()` server default, add it to conftest's `@compiles` / `_patch_metadata_for_sqlite`.)

- [ ] **Step 5: Add a migration-slice structural unit test**

Append to `packages/rise-core/tests/test_project_models.py` (runs in the unit path — no DB). The migration filename starts with a digit and lives outside the import path, so load it by file path via `importlib.util`:

```python
def test_migration_0008_declares_projects_slice():
    import importlib.util
    from pathlib import Path
    # repo root = three parents up from packages/rise-core/tests/<thisfile>
    repo_root = Path(__file__).resolve().parents[3]
    path = repo_root / "db" / "migrations" / "versions" / "0008_project_aggregate.py"
    spec = importlib.util.spec_from_file_location("mig_0008", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0008_project_aggregate"
    assert mod.down_revision == "0007_approval_intent"
    assert "projects" in mod.NEW_TABLES
```

Run: `poetry run pytest packages/rise-core/tests/test_project_models.py -q`
Expected: PASS (5 tests).

- [ ] **Step 6: Run the full unit suite to confirm nothing regressed, then commit**

Run: `poetry run pytest packages/rise-core/tests -q`
Expected: PASS (existing tests still green — `project_id` is nullable, so no existing constructor breaks).

```bash
git add packages/rise-core/db/models.py packages/rise-core/db/session.py packages/rise-core/schemas/project.py db/migrations/versions/0008_project_aggregate.py packages/rise-core/tests/test_project_models.py
git commit -m "feat(ws0): Project aggregate, project_id scoping, 0008 DDL skeleton"
```

### Task 2: Resource & health models

**Files:**
- Modify: `packages/rise-core/db/models.py` — add `Deployment`, `ComputeResource`, `KubernetesResource`, `HealthSnapshot`, `SecurityFinding`.
- Modify: `db/migrations/versions/0008_project_aggregate.py` — add their `create_table`/`drop_table` + extend `NEW_TABLES`.
- Create: `packages/rise-core/schemas/monitoring.py` — monitoring DTOs (this task adds the resource/health ones; Tasks 3–4 extend the same file).
- Create: `packages/rise-core/tests/test_monitoring_models.py` — unit tests (SQLite).

**Interfaces:**
- Consumes: `Project` (`projects.id`), `Service` (`services.id`), `db.base.Base` from Task 1.
- Produces: `Deployment` (`deployments`), `ComputeResource` (`compute_resources`), `KubernetesResource` (`kubernetes_resources`), `HealthSnapshot` (`health_snapshots`), `SecurityFinding` (`security_findings`); DB column name `metadata` on compute/k8s mapped via Python attribute `resource_metadata`; DTOs `ComputeKind`, `K8sKind`, `HealthStatus`, `DeploymentDTO`, `ComputeResourceDTO`, `KubernetesResourceDTO`, `HealthSnapshotDTO`, `SecurityFindingDTO`.

- [ ] **Step 1: Write the failing test**

Create `packages/rise-core/tests/test_monitoring_models.py` (reuse the SQLite `session` fixture pattern from Task 1):

```python
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base
import db.models as m


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    maker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    s = maker()
    try:
        yield s
    finally:
        s.close()
        engine.dispose()


@pytest.fixture
def project(session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    proj = m.Project(tenant_id=tenant.id, name="checkout", environment="production", status="monitoring")
    session.add(proj)
    session.flush()
    return proj
```

Append the resource/health tests:

```python
def test_deployment_and_health_snapshot_roundtrip(session: Session, project):
    dep = m.Deployment(
        tenant_id=project.tenant_id, project_id=project.id, version="1.4.2",
        commit_sha="abc123", author="alice", status="succeeded", changed_files=["app/x.py"],
    )
    snap = m.HealthSnapshot(
        tenant_id=project.tenant_id, project_id=project.id, service_id=None,
        status="degraded", summary={"error_rate": 0.07},
    )
    session.add_all([dep, snap])
    session.flush()
    assert session.get(m.Deployment, dep.id).changed_files == ["app/x.py"]
    assert session.get(m.HealthSnapshot, snap.id).status == "degraded"


def test_compute_and_k8s_metadata_column_name(session: Session, project):
    # `metadata` is reserved on DeclarativeBase; it must be a DB column named
    # "metadata" exposed via the Python attribute `resource_metadata`.
    assert "metadata" in m.ComputeResource.__table__.columns
    assert "metadata" in m.KubernetesResource.__table__.columns
    cr = m.ComputeResource(
        tenant_id=project.tenant_id, project_id=project.id, kind="container",
        name="api-pod", status="running", resource_metadata={"image": "api:1.4.2"},
    )
    kr = m.KubernetesResource(
        tenant_id=project.tenant_id, project_id=project.id, kind="pod",
        name="api-pod-xyz", status="Running", resource_metadata={"ns": "default"},
    )
    session.add_all([cr, kr])
    session.flush()
    assert session.get(m.ComputeResource, cr.id).resource_metadata == {"image": "api:1.4.2"}
    assert session.get(m.KubernetesResource, kr.id).resource_metadata == {"ns": "default"}


def test_security_finding_roundtrip(session: Session, project):
    sf = m.SecurityFinding(
        tenant_id=project.tenant_id, project_id=project.id, severity="high",
        package="requests", cve="CVE-2024-1234", runtime_impact="reachable in request path",
    )
    session.add(sf)
    session.flush()
    assert session.get(m.SecurityFinding, sf.id).cve == "CVE-2024-1234"


def test_health_status_dto_allows_unavailable():
    from schemas.monitoring import HealthSnapshotDTO
    dto = HealthSnapshotDTO(
        id=str(uuid.uuid4()), project_id=str(uuid.uuid4()), service_id=None,
        status="unavailable", summary={}, captured_at="2026-10-11T00:00:00Z",
    )
    assert dto.status == "unavailable"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest packages/rise-core/tests/test_monitoring_models.py -q`
Expected: FAIL — `AttributeError: module 'db.models' has no attribute 'Deployment'`.

- [ ] **Step 3a: Add `Deployment`, `ComputeResource`, `KubernetesResource` to `models.py`**

```python
class Deployment(Base):
    __tablename__ = "deployments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[str] = mapped_column(String(255), nullable=False)
    commit_sha: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    author: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    changed_files: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, default=list)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (Index("idx_deployments_project_started", "project_id", "started_at"),)


class ComputeResource(Base):
    __tablename__ = "compute_resources"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(50), nullable=False)  # host|container|vm|cloud
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    # DB column is "metadata"; the Python attr is renamed because DeclarativeBase
    # reserves the attribute name `metadata`.
    resource_metadata: Mapped[Dict[str, Any]] = mapped_column("metadata", JSONB, nullable=False, default=dict)


class KubernetesResource(Base):
    __tablename__ = "kubernetes_resources"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(50), nullable=False)  # cluster|node|namespace|pod
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    resource_metadata: Mapped[Dict[str, Any]] = mapped_column("metadata", JSONB, nullable=False, default=dict)
```

- [ ] **Step 3b: Add `HealthSnapshot`, `SecurityFinding` to `models.py`**

```python
class HealthSnapshot(Base):
    __tablename__ = "health_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    # Optional: a snapshot may be project-wide rather than tied to one service.
    service_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("services.id", ondelete="SET NULL"), nullable=True)
    # healthy|degraded|unavailable|unknown — "unavailable" is the honest state when
    # the telemetry source (Prometheus/Loki) cannot be reached (WS-2). Never synthesize.
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    summary: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (Index("idx_health_snapshots_project_captured", "project_id", "captured_at"),)


class SecurityFinding(Base):
    __tablename__ = "security_findings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    severity: Mapped[str] = mapped_column(String(50), nullable=False)
    package: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    cve: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    runtime_impact: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())
```

- [ ] **Step 3c: Extend `0008` with the resource/health tables**

In `db/migrations/versions/0008_project_aggregate.py`, extend `NEW_TABLES` (append after `"projects"`):

```python
    "deployments", "compute_resources", "kubernetes_resources",
    "health_snapshots", "security_findings",
```

Insert these `op.create_table(...)` calls in `upgrade()` at the `--- Task 2/3/4 insert ... ---` marker (before `_apply_rls_and_grants(NEW_TABLES)`):

```python
    op.create_table(
        "deployments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.String(255), nullable=False),
        sa.Column("commit_sha", sa.String(64), nullable=True),
        sa.Column("author", sa.String(255), nullable=True),
        sa.Column("status", sa.String(50), nullable=False),
        sa.Column("changed_files", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_deployments_project_started", "deployments", ["project_id", "started_at"])

    for _res_table in ("compute_resources", "kubernetes_resources"):
        op.create_table(
            _res_table,
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("kind", sa.String(50), nullable=False),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("status", sa.String(50), nullable=False),
            sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        )
```

```python
    op.create_table(
        "health_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("service_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("services.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(50), nullable=False),
        sa.Column("summary", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_health_snapshots_project_captured", "health_snapshots", ["project_id", "captured_at"])

    op.create_table(
        "security_findings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("severity", sa.String(50), nullable=False),
        sa.Column("package", sa.String(255), nullable=True),
        sa.Column("cve", sa.String(100), nullable=True),
        sa.Column("runtime_impact", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
```

In `downgrade()`, insert the matching drops at the `--- Task 2/3/4 insert ... ---` marker (reverse order, before the `projects` drop; `drop_table` also removes a table's indexes):

```python
    op.drop_table("security_findings")
    op.drop_table("health_snapshots")
    op.drop_table("kubernetes_resources")
    op.drop_table("compute_resources")
    op.drop_table("deployments")
```

- [ ] **Step 3d: Create `schemas/monitoring.py` with the resource/health DTOs**

Create `packages/rise-core/schemas/monitoring.py` (Tasks 3–4 append the alerting/settings DTOs to this same file):

```python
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `poetry run pytest packages/rise-core/tests/test_monitoring_models.py -q`
Expected: PASS (4 tests). Confirms the `metadata`-reserved-name mapping works and all five tables survive SQLite `create_all`.

- [ ] **Step 5: Run the package unit suite, then commit**

Run: `poetry run pytest packages/rise-core/tests -q`
Expected: PASS.

```bash
git add packages/rise-core/db/models.py db/migrations/versions/0008_project_aggregate.py packages/rise-core/schemas/monitoring.py packages/rise-core/tests/test_monitoring_models.py
git commit -m "feat(ws0): resource & health models (deployments, compute, k8s, health, security)"
```

### Task 3: Alerting models

**Files:**
- Modify: `packages/rise-core/db/models.py` — add `AlertRule`, `Alert`, `NotificationRule`.
- Modify: `db/migrations/versions/0008_project_aggregate.py` — add tables + extend `NEW_TABLES`/downgrade.
- Modify: `packages/rise-core/schemas/monitoring.py` — add `AlertState`, `AlertRuleDTO`, `AlertDTO`, `NotificationRuleDTO`.
- Create: `packages/rise-core/tests/test_alerting_models.py` — unit tests (SQLite).

**Interfaces:**
- Consumes: `Project` (`projects.id`) from Task 1.
- Produces: `AlertRule` (`alert_rules`), `Alert` (`alerts`, FK `rule_id` → `alert_rules.id`), `NotificationRule` (`notification_rules`); DTOs `AlertState`, `AlertRuleDTO`, `AlertDTO`, `NotificationRuleDTO`. `AlertRule` is user-facing config (compiled to Prometheus/Alertmanager rules by WS-2/WS-3) — it is NOT evaluated against a SQL metrics table. `Alert` is a fired-alert record, NOT a metrics store.

- [ ] **Step 1: Write the failing test**

Create `packages/rise-core/tests/test_alerting_models.py` (reuse the `session` + `project` fixtures from Task 2 — copy them in):

```python
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base
import db.models as m


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    maker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    s = maker()
    try:
        yield s
    finally:
        s.close()
        engine.dispose()


@pytest.fixture
def project(session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    proj = m.Project(tenant_id=tenant.id, name="checkout", environment="production", status="monitoring")
    session.add(proj)
    session.flush()
    return proj


def test_alert_rule_and_alert_roundtrip(session: Session, project):
    rule = m.AlertRule(
        tenant_id=project.tenant_id, project_id=project.id, metric="http_5xx_rate",
        comparator=">", threshold=0.05, duration_s=120, severity="SEV2", active=True,
    )
    session.add(rule)
    session.flush()
    alert = m.Alert(
        tenant_id=project.tenant_id, project_id=project.id, rule_id=rule.id, state="firing",
    )
    session.add(alert)
    session.flush()
    got = session.get(m.Alert, alert.id)
    assert got.rule_id == rule.id
    assert got.state == "firing"
    assert got.resolved_at is None
    assert session.get(m.AlertRule, rule.id).threshold == 0.05


def test_notification_rule_roundtrip(session: Session, project):
    nr = m.NotificationRule(
        tenant_id=project.tenant_id, project_id=project.id,
        condition="severity>=SEV2", channel="slack", target="#oncall",
    )
    session.add(nr)
    session.flush()
    assert session.get(m.NotificationRule, nr.id).channel == "slack"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest packages/rise-core/tests/test_alerting_models.py -q`
Expected: FAIL — `AttributeError: module 'db.models' has no attribute 'AlertRule'`.

- [ ] **Step 3a: Add `AlertRule`, `Alert`, `NotificationRule` to `models.py`**

```python
class AlertRule(Base):
    __tablename__ = "alert_rules"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    metric: Mapped[str] = mapped_column(String(255), nullable=False)
    comparator: Mapped[str] = mapped_column(String(10), nullable=False)  # > < >= <= ==
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    duration_s: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    severity: Mapped[str] = mapped_column(String(50), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("alert_rules.id", ondelete="CASCADE"), nullable=False)
    state: Mapped[str] = mapped_column(String(50), nullable=False)  # firing|resolved|pending
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("idx_alerts_project_state", "project_id", "state"),)


class NotificationRule(Base):
    __tablename__ = "notification_rules"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    condition: Mapped[str] = mapped_column(String(255), nullable=False)
    channel: Mapped[str] = mapped_column(String(100), nullable=False)
    target: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())
```

- [ ] **Step 3b: Extend `0008` with the alerting tables**

Extend `NEW_TABLES` (append): `"alert_rules", "alerts", "notification_rules",`.

Insert in `upgrade()` at the Task 2/3/4 marker:

```python
    op.create_table(
        "alert_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("metric", sa.String(255), nullable=False),
        sa.Column("comparator", sa.String(10), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("duration_s", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("severity", sa.String(50), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "alerts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("alert_rules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("state", sa.String(50), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("idx_alerts_project_state", "alerts", ["project_id", "state"])
    op.create_table(
        "notification_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("condition", sa.String(255), nullable=False),
        sa.Column("channel", sa.String(100), nullable=False),
        sa.Column("target", sa.String(512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
```

Insert in `downgrade()` at the marker (reverse order): `op.drop_table("notification_rules")`, `op.drop_table("alerts")`, `op.drop_table("alert_rules")`.

- [ ] **Step 3c: Add the alerting DTOs to `schemas/monitoring.py`**

Append to `packages/rise-core/schemas/monitoring.py`:

```python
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `poetry run pytest packages/rise-core/tests/test_alerting_models.py -q`
Expected: PASS (2 tests).

- [ ] **Step 5: Run the package unit suite, then commit**

Run: `poetry run pytest packages/rise-core/tests -q`
Expected: PASS.

```bash
git add packages/rise-core/db/models.py db/migrations/versions/0008_project_aggregate.py packages/rise-core/schemas/monitoring.py packages/rise-core/tests/test_alerting_models.py
git commit -m "feat(ws0): alerting models (alert_rules, alerts, notification_rules)"
```

### Task 4: Settings & team models (Secret, Team, Membership)

**Files:**
- Modify: `packages/rise-core/db/models.py` — add `Secret`, `Team`, `Membership`.
- Modify: `db/migrations/versions/0008_project_aggregate.py` — add tables + extend `NEW_TABLES`/downgrade.
- Modify: `packages/rise-core/schemas/monitoring.py` — add `MemberRole`, `SecretRefDTO`, `TeamDTO`, `MembershipDTO`.
- Create: `packages/rise-core/tests/test_settings_team_models.py` — unit tests (SQLite), including the Secret no-value-column guard.

**Interfaces:**
- Consumes: `Project` (`projects.id`), `Tenant` (`tenants.id`), `User` (`users.id`) from Task 1 / existing.
- Produces: `Secret` (`secrets`; columns `key`, `provider`, `reference` ONLY — NO value/ciphertext), `Team` (`teams`; tenant-scoped, no `project_id`), `Membership` (`memberships`; `team_id` + `user_id` + `role`); DTOs `MemberRole`, `SecretRefDTO`, `TeamDTO`, `MembershipDTO`.

- [ ] **Step 1: Write the failing test**

Create `packages/rise-core/tests/test_settings_team_models.py`:

```python
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base
import db.models as m


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    maker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    s = maker()
    try:
        yield s
    finally:
        s.close()
        engine.dispose()


def test_secret_stores_reference_only_never_a_value(session: Session):
    # Guard the honesty invariant: no column may hold a secret value or ciphertext.
    cols = set(m.Secret.__table__.columns.keys())
    forbidden = {"value", "secret_value", "ciphertext", "cipher_text", "plaintext", "secret"}
    assert cols.isdisjoint(forbidden), f"Secret must store references only; found {cols & forbidden}"
    assert {"key", "provider", "reference"}.issubset(cols)
```

Append the roundtrip tests:

```python
def test_secret_reference_roundtrip(session: Session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    proj = m.Project(tenant_id=tenant.id, name="checkout", environment="production", status="monitoring")
    session.add(proj)
    session.flush()
    sec = m.Secret(
        tenant_id=tenant.id, project_id=proj.id, key="DATABASE_URL",
        provider="aws_secrets_manager", reference="arn:aws:secretsmanager:us-east-1:1:secret:db",
    )
    session.add(sec)
    session.flush()
    got = session.get(m.Secret, sec.id)
    assert got.reference.startswith("arn:aws:secretsmanager")
    assert got.provider == "aws_secrets_manager"


def test_team_and_membership_roundtrip(session: Session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    user = m.User(tenant_id=tenant.id, email="alice@acme.com", role="admin")
    session.add(user)
    session.flush()
    team = m.Team(tenant_id=tenant.id, name="Platform")
    session.add(team)
    session.flush()
    member = m.Membership(tenant_id=tenant.id, team_id=team.id, user_id=user.id, role="owner")
    session.add(member)
    session.flush()
    got = session.get(m.Membership, member.id)
    assert got.role == "owner"
    assert got.team_id == team.id
    # Team is tenant-scoped, NOT project-scoped.
    assert "project_id" not in m.Team.__table__.columns
    assert "project_id" not in m.Membership.__table__.columns


def test_member_role_dto_literal():
    from schemas.monitoring import MembershipDTO
    dto = MembershipDTO(id=str(uuid.uuid4()), team_id=str(uuid.uuid4()),
                        user_id=str(uuid.uuid4()), role="developer")
    assert dto.role == "developer"
    with pytest.raises(ValueError):
        MembershipDTO(id="x", team_id="y", user_id="z", role="superadmin")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest packages/rise-core/tests/test_settings_team_models.py -q`
Expected: FAIL — `AttributeError: module 'db.models' has no attribute 'Secret'`.

- [ ] **Step 3a: Add `Secret`, `Team`, `Membership` to `models.py`**

```python
class Secret(Base):
    __tablename__ = "secrets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    key: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)  # aws_secrets_manager|vault|env|...
    # A POINTER only: ARN / vault path / env-var name. RISE NEVER stores the value
    # or any ciphertext. Resolution happens at use-time from the external provider.
    reference: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("uq_secrets_tenant_project_key", "tenant_id", "project_id", "key", unique=True),
    )


class Team(Base):
    __tablename__ = "teams"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())


class Membership(Base):
    __tablename__ = "memberships"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    team_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(50), nullable=False)  # owner|developer|viewer
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("uq_memberships_team_user", "team_id", "user_id", unique=True),
    )
```

- [ ] **Step 3b: Extend `0008` with the settings/team tables**

Extend `NEW_TABLES` (append): `"secrets", "teams", "memberships",`.

Insert in `upgrade()` at the Task 2/3/4 marker:

```python
    op.create_table(
        "secrets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(255), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("reference", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_secrets_tenant_project_key", "secrets", ["tenant_id", "project_id", "key"], unique=True)
    op.create_table(
        "teams",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("team_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_memberships_team_user", "memberships", ["team_id", "user_id"], unique=True)
```

Insert in `downgrade()` at the marker (reverse order): `op.drop_table("memberships")`, `op.drop_table("teams")`, `op.drop_table("secrets")`.

> After this task, `NEW_TABLES` must list all 12 new tables, matching the Global Constraint. Order in `upgrade()`: `projects` is created first (others FK to it); `alerts` after `alert_rules`; `memberships` after `teams`.

- [ ] **Step 3c: Add the settings/team DTOs to `schemas/monitoring.py`**

Append to `packages/rise-core/schemas/monitoring.py`:

```python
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `poetry run pytest packages/rise-core/tests/test_settings_team_models.py -q`
Expected: PASS (3 tests), including the Secret no-value-column guard.

- [ ] **Step 5: Run the package unit suite, then commit**

Run: `poetry run pytest packages/rise-core/tests -q`
Expected: PASS.

```bash
git add packages/rise-core/db/models.py db/migrations/versions/0008_project_aggregate.py packages/rise-core/schemas/monitoring.py packages/rise-core/tests/test_settings_team_models.py
git commit -m "feat(ws0): settings & team models (secrets reference-only, teams, memberships)"
```

### Task 5: Legacy backfill migration (`0009`)

**Files:**
- Create: `db/migrations/versions/0009_backfill_project_scope.py` — data migration.
- Create: `packages/rise-core/tests/test_migration_0009_backfill.py` — a structural unit test (no DB).
- Create: `tests/test_migration_0009_backfill_integration.py` — a Postgres integration test (`-m integration`).

**Interfaces:**
- Consumes: `0008_project_aggregate` (the `projects` table + `project_id` columns).
- Produces: revision `0009_backfill_project_scope` (`down_revision = "0008_project_aggregate"`); constant `LEGACY_PROJECT_NAME = "Legacy"`. One visible "Legacy" project per tenant; existing `services`/`incidents`/`remediation_actions` repointed to it.

- [ ] **Step 1: Write the failing structural unit test**

Create `packages/rise-core/tests/test_migration_0009_backfill.py` (loads the module by file path — no DB):

```python
import importlib.util
from pathlib import Path


def _load():
    repo_root = Path(__file__).resolve().parents[3]
    path = repo_root / "db" / "migrations" / "versions" / "0009_backfill_project_scope.py"
    spec = importlib.util.spec_from_file_location("mig_0009", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_0009_revision_chain_and_legacy_name():
    mod = _load()
    assert mod.revision == "0009_backfill_project_scope"
    assert mod.down_revision == "0008_project_aggregate"
    assert mod.LEGACY_PROJECT_NAME == "Legacy"
```

- [ ] **Step 2: Run it to verify it fails**

Run: `poetry run pytest packages/rise-core/tests/test_migration_0009_backfill.py -q`
Expected: FAIL — `FileNotFoundError` / spec is `None` (the migration file does not exist yet).

- [ ] **Step 3: Write the `0009` data migration**

Create `db/migrations/versions/0009_backfill_project_scope.py`:

```python
"""Backfill: one explicit 'Legacy' project per tenant; repoint existing rows.

This is an EXPLICIT, visible backfill (a real 'Legacy' project row), never a
silent reinterpretation of old rows. Runs as the migration superuser, which
bypasses RLS, so it can see and repoint every tenant's rows.
"""

from alembic import op
import sqlalchemy as sa

revision = "0009_backfill_project_scope"
down_revision = "0008_project_aggregate"
branch_labels = None
depends_on = None

LEGACY_PROJECT_NAME = "Legacy"
_SCOPED_TABLES = ("services", "incidents", "remediation_actions")


def upgrade() -> None:
    bind = op.get_bind()
    tenants = bind.execute(sa.text("SELECT id FROM tenants")).fetchall()
    for (tenant_id,) in tenants:
        project_id = bind.execute(
            sa.text(
                "INSERT INTO projects "
                "(id, tenant_id, name, environment, status, tags, deploy_config, "
                " runtime_config, health_config, created_at) "
                "VALUES (gen_random_uuid(), :tid, :name, 'production', 'monitoring', "
                " '[]'::jsonb, '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, now()) "
                "RETURNING id"
            ),
            {"tid": tenant_id, "name": LEGACY_PROJECT_NAME},
        ).scalar_one()
        for tbl in _SCOPED_TABLES:
            bind.execute(
                sa.text(f"UPDATE {tbl} SET project_id = :pid "
                        f"WHERE tenant_id = :tid AND project_id IS NULL"),
                {"pid": project_id, "tid": tenant_id},
            )


def downgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id FROM projects WHERE name = :name"), {"name": LEGACY_PROJECT_NAME}
    ).fetchall()
    legacy_ids = [r[0] for r in rows]
    if legacy_ids:
        for tbl in _SCOPED_TABLES:
            bind.execute(
                sa.text(f"UPDATE {tbl} SET project_id = NULL WHERE project_id = ANY(:ids)"),
                {"ids": legacy_ids},
            )
        bind.execute(
            sa.text("DELETE FROM projects WHERE name = :name"), {"name": LEGACY_PROJECT_NAME}
        )
```

- [ ] **Step 4: Run the structural unit test to verify it passes**

Run: `poetry run pytest packages/rise-core/tests/test_migration_0009_backfill.py -q`
Expected: PASS.

- [ ] **Step 5: Write the Postgres integration test**

Create `tests/test_migration_0009_backfill_integration.py` (runs only under `-m integration`):

```python
import os
import uuid
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.integration

DB_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/rise_dev")


def _pg_live() -> bool:
    try:
        with create_engine(DB_URL, pool_pre_ping=True).connect() as c:
            c.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


SKIP = not _pg_live()


@pytest.mark.skipif(SKIP, reason="Live PostgreSQL required for migration round-trip")
def test_0009_creates_one_legacy_project_per_tenant_and_repoints_rows():
    cfg = Config("alembic.ini")
    os.environ["MIGRATION_DATABASE_URL"] = DB_URL
    engine = create_engine(DB_URL)
    try:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "0008_project_aggregate")
        with engine.begin() as conn:
            tid = conn.execute(text(
                "INSERT INTO tenants (name) VALUES ('Backfill T') RETURNING id")).scalar_one()
            sid = conn.execute(text(
                "INSERT INTO services (tenant_id, name, environment) "
                "VALUES (:t, 'api', 'production') RETURNING id"), {"t": tid}).scalar_one()
            iid = conn.execute(text(
                "INSERT INTO incidents (tenant_id, title, status, severity) "
                "VALUES (:t, 'x', 'open', 'SEV2') RETURNING id"), {"t": tid}).scalar_one()

        command.upgrade(cfg, "0009_backfill_project_scope")
        with engine.connect() as conn:
            n = conn.execute(text(
                "SELECT count(*) FROM projects WHERE tenant_id = :t AND name = 'Legacy'"),
                {"t": tid}).scalar_one()
            assert n == 1
            svc_pid = conn.execute(text("SELECT project_id FROM services WHERE id = :s"),
                                   {"s": sid}).scalar_one()
            inc_pid = conn.execute(text("SELECT project_id FROM incidents WHERE id = :i"),
                                   {"i": iid}).scalar_one()
            assert svc_pid is not None and inc_pid == svc_pid

        command.downgrade(cfg, "0008_project_aggregate")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT project_id FROM incidents WHERE id = :i"),
                                {"i": iid}).scalar_one() is None
            assert conn.execute(text("SELECT count(*) FROM projects WHERE name = 'Legacy'"),
                                ).scalar_one() == 0
    finally:
        command.downgrade(cfg, "base")
        engine.dispose()
```

- [ ] **Step 6: Run the integration test (requires `docker-compose up -d`), then commit**

Run: `poetry run pytest tests/test_migration_0009_backfill_integration.py -m integration -q`
Expected: PASS when Postgres is up (SKIPPED otherwise). Also confirm the unit path is unaffected: `poetry run pytest packages/rise-core/tests -q`.

```bash
git add db/migrations/versions/0009_backfill_project_scope.py packages/rise-core/tests/test_migration_0009_backfill.py tests/test_migration_0009_backfill_integration.py
git commit -m "feat(ws0): 0009 Legacy-project backfill with round-trip integration test"
```

### Task 6: Migration integrity + isolation guarantees

**Files:**
- Create: `tests/test_migration_single_head.py` — single-head guard (unit, no DB).
- Create: `packages/rise-core/tests/test_project_isolation_secondorder.py` — second-order isolation (unit, SQLite + fakes).
- Create: `tests/test_rls_project_scope.py` — cross-tenant RLS + cross-project query + alembic round-trip (`-m integration`).

**Interfaces:**
- Consumes: everything from Tasks 1–5 — all 12 new tables, `project_scoped_query`, `0008`/`0009` migrations, `blast_radius` (`topology.blast_radius`), `create_audit_event`/`verify_hash_chain` (`db.models`), `KnowledgeService`/`KnowledgeFilter` (`knowledge_service`).
- Produces: the regression guards that make the WS-0 guarantees enforceable (single head, tenant/project isolation, second-order isolation).

- [ ] **Step 1: Write the single-head guard (unit)**

Create `tests/test_migration_single_head.py`:

```python
from alembic.config import Config
from alembic.script import ScriptDirectory


def test_exactly_one_alembic_head():
    # alembic.ini: script_location = db/migrations. ScriptDirectory walks the
    # version files WITHOUT opening a DB connection.
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    heads = script.get_heads()
    assert heads == ("0009_backfill_project_scope",), (
        f"Expected exactly one Alembic head (0009); got {heads}. "
        "A second head means two migrations share a down_revision — rebase them into a chain."
    )
```

- [ ] **Step 2: Run it to verify it passes**

Run: `poetry run pytest tests/test_migration_single_head.py -q`
Expected: PASS. (This guard FAILS the build the moment a stray second head is introduced — the point of the test.)

- [ ] **Step 3a: Write the second-order isolation test — blast-radius & audit chain (unit)**

Create `packages/rise-core/tests/test_project_isolation_secondorder.py`:

```python
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base
import db.models as m
from topology.blast_radius import blast_radius


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    maker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    s = maker()
    try:
        yield s
    finally:
        s.close()
        engine.dispose()


def _tenant_with_project(session, tenant_name):
    t = m.Tenant(name=tenant_name)
    session.add(t)
    session.flush()
    p = m.Project(tenant_id=t.id, name="Legacy", environment="production", status="monitoring")
    session.add(p)
    session.flush()
    return t, p


def test_blast_radius_stays_within_tenant_with_project_present(session: Session):
    # A Project now sits between tenant and service; blast-radius must still be
    # scoped by tenant_id only (never leak the other tenant's dependents).
    ta, pa = _tenant_with_project(session, "T-A")
    tb, pb = _tenant_with_project(session, "T-B")
    shared = str(uuid.uuid4())  # colliding depended-on id across tenants
    a_dep, b_dep = str(uuid.uuid4()), str(uuid.uuid4())
    for (t, p, svc) in [(ta, pa, a_dep), (tb, pb, b_dep)]:
        session.add(m.Service(id=uuid.UUID(svc), tenant_id=t.id, project_id=p.id,
                              name="svc", environment="production"))
    session.flush()
    session.add(m.ServiceDependency(tenant_id=ta.id, service_id=a_dep, depends_on_service_id=shared))
    session.add(m.ServiceDependency(tenant_id=tb.id, service_id=b_dep, depends_on_service_id=shared))
    session.flush()

    res_a = blast_radius(shared, session=session, tenant_id=str(ta.id))
    assert res_a.affected_services == (a_dep,)
    assert b_dep not in res_a.affected_services


def test_audit_hash_chain_stays_per_tenant_with_projects(session: Session):
    ta, _ = _tenant_with_project(session, "T-A")
    tb, _ = _tenant_with_project(session, "T-B")
    for i in range(3):
        m.create_audit_event(session, ta.id, actor="a", action=f"act_{i}")
        session.commit()
    for i in range(2):
        m.create_audit_event(session, tb.id, actor="b", action=f"act_{i}")
        session.commit()
    ok_a, bad_a, _ = m.verify_hash_chain(session, ta.id)
    ok_b, bad_b, _ = m.verify_hash_chain(session, tb.id)
    assert ok_a and bad_a is None
    assert ok_b and bad_b is None
    assert session.query(m.AuditEvent).filter(m.AuditEvent.tenant_id == ta.id).count() == 3
```

- [ ] **Step 3b: Add the Qdrant tenant-scope second-order test (unit, fake client)**

Append to `packages/rise-core/tests/test_project_isolation_secondorder.py`:

```python
class _Coll:
    def __init__(self, name): self.name = name


class _Colls:
    def __init__(self, names): self.collections = [_Coll(n) for n in names]


class _Hit:
    def __init__(self, id, score, payload): self.id, self.score, self.payload = id, score, payload


class _Resp:
    def __init__(self, points): self.points = points


class FakeQdrant:
    """Records the search filter and returns only points matching its tenant_id."""
    def __init__(self, points): self._points, self.captured_filter = points, None

    def get_collections(self):
        from knowledge_service.service import COLLECTION_NAME
        return _Colls([COLLECTION_NAME])

    def query_points(self, *, collection_name, query, query_filter, limit, with_payload):
        self.captured_filter = query_filter
        tenant = next((c.match.value for c in query_filter.must
                       if getattr(c, "key", None) == "tenant_id"), None)
        matched = [p for p in self._points if p.payload.get("tenant_id") == tenant]
        return _Resp(matched[:limit])


class FakeEmbedder:
    vector_size = 4
    def embed(self, text): return [0.0, 0.0, 0.0, 0.0]


def test_qdrant_search_stays_tenant_scoped_with_projects():
    pytest.importorskip("qdrant_client")
    from knowledge_service.service import KnowledgeService
    from knowledge_service.schemas import KnowledgeFilter
    ta, tb = str(uuid.uuid4()), str(uuid.uuid4())
    points = [
        _Hit("p-a", 0.9, {"knowledge_entry_id": "a", "title": "A", "tenant_id": ta}),
        _Hit("p-b", 0.8, {"knowledge_entry_id": "b", "title": "B", "tenant_id": tb}),
    ]
    fake = FakeQdrant(points)
    svc = KnowledgeService(qdrant_client=fake, embedder=FakeEmbedder())
    res = svc.search_similar_incidents("db pool exhausted", KnowledgeFilter(tenant_id=ta))
    assert [r.knowledge_entry_id for r in res] == ["a"]
    tenant_conditions = {getattr(c, "key", None): c.match.value for c in fake.captured_filter.must}
    assert tenant_conditions.get("tenant_id") == ta
```

- [ ] **Step 4: Run the second-order tests to verify they pass**

Run: `poetry run pytest packages/rise-core/tests/test_project_isolation_secondorder.py -q`
Expected: PASS (3 tests). A FAIL here means a WS-0 change actually weakened tenant scoping — fix the owning model/helper, don't weaken the test.

- [ ] **Step 5a: Write the cross-tenant RLS + cross-project integration test**

Create `tests/test_rls_project_scope.py` (mirrors the role/RLS setup in `tests/test_database.py`):

```python
import os
import uuid
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

pytestmark = pytest.mark.integration

SUPERUSER_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/rise_dev")
APP_USER_URL = os.getenv("APP_DATABASE_URL", "postgresql://rise_app:rise_app_pass@localhost:5432/rise_dev")

engine_super = create_engine(SUPERUSER_URL, pool_pre_ping=True)
engine_app = create_engine(APP_USER_URL, pool_pre_ping=True)
SessionSuper = sessionmaker(bind=engine_super, autoflush=False, autocommit=False)


def _pg_live() -> bool:
    try:
        with engine_super.connect() as c:
            c.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


SKIP = not _pg_live()
REASON = "Live PostgreSQL + rise_app role required for RLS"


def _seed_project(conn, tenant_name):
    tid = conn.execute(text("INSERT INTO tenants (name) VALUES (:n) RETURNING id"),
                       {"n": tenant_name}).scalar_one()
    pid = conn.execute(text(
        "INSERT INTO projects (tenant_id, name, environment, status) "
        "VALUES (:t, 'p', 'production', 'monitoring') RETURNING id"), {"t": tid}).scalar_one()
    return tid, pid
```

Append the RLS and cross-project tests:

```python
@pytest.mark.skipif(SKIP, reason=REASON)
def test_cross_tenant_deployment_blocked_under_rls():
    with engine_super.begin() as conn:
        ta, pa = _seed_project(conn, f"T-A-{uuid.uuid4()}")
        tb, _pb = _seed_project(conn, f"T-B-{uuid.uuid4()}")
        conn.execute(text(
            "INSERT INTO deployments (tenant_id, project_id, version, status) "
            "VALUES (:t, :p, '1.0.0', 'succeeded')"), {"t": ta, "p": pa})

    with engine_app.connect() as conn:
        conn.execute(text("SELECT set_config('app.current_tenant_id', :t, false)"), {"t": str(tb)})
        assert conn.execute(text("SELECT count(*) FROM deployments")).scalar_one() == 0
        conn.execute(text("SELECT set_config('app.current_tenant_id', :t, false)"), {"t": str(ta)})
        assert conn.execute(text("SELECT count(*) FROM deployments")).scalar_one() == 1


@pytest.mark.skipif(SKIP, reason=REASON)
def test_cross_project_query_helper_filters_within_tenant():
    import db.models as m
    from db.session import project_scoped_query
    with engine_super.begin() as conn:
        tid, p1 = _seed_project(conn, f"T-{uuid.uuid4()}")
        p2 = conn.execute(text(
            "INSERT INTO projects (tenant_id, name, environment, status) "
            "VALUES (:t, 'p2', 'production', 'monitoring') RETURNING id"), {"t": tid}).scalar_one()
        for pid, ver in [(p1, "1.0.0"), (p2, "2.0.0")]:
            conn.execute(text(
                "INSERT INTO deployments (tenant_id, project_id, version, status) "
                "VALUES (:t, :p, :v, 'succeeded')"), {"t": tid, "p": pid, "v": ver})

    session = SessionSuper()
    try:
        session.execute(text("SELECT set_config('app.current_tenant_id', :t, false)"), {"t": str(tid)})
        rows = session.execute(project_scoped_query(session, m.Deployment, p1)).scalars().all()
        assert [r.version for r in rows] == ["1.0.0"]
    finally:
        session.close()


@pytest.mark.skipif(SKIP, reason=REASON)
def test_all_new_tables_have_rls_forced():
    new_tables = [
        "projects", "deployments", "compute_resources", "kubernetes_resources",
        "health_snapshots", "security_findings", "alert_rules", "alerts",
        "secrets", "notification_rules", "teams", "memberships",
    ]
    with engine_super.connect() as conn:
        for tbl in new_tables:
            row = conn.execute(text(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t"),
                {"t": tbl}).one()
            assert row == (True, True), f"{tbl} missing ENABLE/FORCE RLS"
            n = conn.execute(text("SELECT count(*) FROM pg_policies WHERE tablename = :t"),
                             {"t": tbl}).scalar_one()
            assert n >= 1, f"{tbl} has no RLS policy"
```

- [ ] **Step 5b: Add the `0008`/`0009` upgrade→downgrade round-trip test**

Append to `tests/test_rls_project_scope.py`:

```python
@pytest.mark.skipif(SKIP, reason=REASON)
def test_migration_0008_0009_roundtrip_leaves_db_at_head():
    from alembic import command
    from alembic.config import Config
    os.environ["MIGRATION_DATABASE_URL"] = SUPERUSER_URL
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")
    with engine_super.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('public.projects')")).scalar_one() is not None
    # downgrade one revision past 0008 drops every new table + the project_id columns.
    command.downgrade(cfg, "0007_approval_intent")
    with engine_super.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('public.projects')")).scalar_one() is None
    command.upgrade(cfg, "head")  # restore head so sibling integration tests see the schema
    with engine_super.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('public.deployments')")).scalar_one() is not None
```

- [ ] **Step 6: Run the integration suite (requires `docker-compose up -d` + `alembic upgrade head`), then run the full unit path**

Run: `poetry run pytest tests/test_rls_project_scope.py -m integration -q`
Expected: PASS when Postgres + the `rise_app` role are up (SKIPPED otherwise).

Run: `poetry run pytest packages/rise-core/tests -q` and `poetry run pytest tests/test_migration_single_head.py -q`
Expected: PASS (full unit path green).

- [ ] **Step 7: Commit**

```bash
git add tests/test_migration_single_head.py packages/rise-core/tests/test_project_isolation_secondorder.py tests/test_rls_project_scope.py
git commit -m "test(ws0): single-head guard, cross-tenant/cross-project RLS, second-order isolation"
```

---

## WS-0 Completion Gate (paste into the WS-0 completion note)

Per the program plan's hard Phase-2 entry gate, WS-0 is DONE only when all of the following are pasted with passing output:

- [ ] `poetry run pytest packages/rise-core/tests -q` — green on the SQLite unit path (all new model, DTO, scoping, single-head-adjacent, and second-order isolation tests).
- [ ] `poetry run pytest tests/test_migration_single_head.py -q` — exactly one Alembic head (`0009_backfill_project_scope`).
- [ ] `poetry run alembic upgrade head` then `poetry run alembic downgrade -1` round-trips clean on Postgres.
- [ ] `poetry run pytest -m integration tests/test_rls_project_scope.py tests/test_migration_0009_backfill_integration.py -q` — cross-tenant RLS blocked, cross-project query filtered, every new table has ENABLE+FORCE RLS + policy + `rise_app` grant, Legacy backfill verified.
- [ ] `poetry run mypy packages/rise-core/db/models.py packages/rise-core/db/session.py packages/rise-core/schemas/project.py packages/rise-core/schemas/monitoring.py` — clean.
- [ ] Full regression: `poetry run pytest -q` (unit) still green — `project_id` on existing tables is nullable, so no existing constructor breaks.

**Deliberate, documented deviation:** `project_id` on the pre-existing `Service`/`Incident`/`RemediationAction` tables stays **nullable** (not NOT NULL). The spec's "nullable first, backfilled, then non-null" sequence is honored through the backfill (0009 repoints every existing row to an explicit "Legacy" project); the final NOT NULL tightening is deferred to the workstream that makes the pipeline project-aware, because enforcing NOT NULL now would break the ~18 existing test files that construct `Incident`/`Service` without a project and violate the higher-priority "purely additive / stay green on the SQLite unit path" constraints. New tables are born NOT NULL on `project_id`.

## Self-Review

**1. Spec coverage (WS-0 section + Global Constraints):**
- All 12 new models (`Project`, `Deployment`, `ComputeResource`, `KubernetesResource`, `AlertRule`, `Alert`, `HealthSnapshot`, `SecurityFinding`, `Secret`, `NotificationRule`, `Team`, `Membership`) → Tasks 1–4.
- `project_id` FK on `Service`/`Incident`/`RemediationAction` → Task 1 (`Deployment` is new and born project-scoped).
- NO raw time-series tables → honored: only `HealthSnapshot` (aggregate) + `Alert` (fired-record); no `MetricSample`/`LogEntry` anywhere; called out in Task 2/3.
- `Secret` reference-only → Task 4 model + no-value-column guard test.
- `tenant_id` + RLS policy + `rise_app` grant per new table → Task 1 `_apply_rls_and_grants` over `NEW_TABLES`; verified Task 6.
- Single revision `0008` DDL + `0009` backfill, ONE head → Tasks 1–5 build `0008`; Task 5 adds `0009`; Task 6 single-head guard.
- Legacy backfill (explicit, one per tenant) → Task 5.
- SQLite unit green / RLS in `-m integration` → every model test is SQLite; RLS/round-trip/backfill are integration.
- `project_session()`/`project_scoped_query()` helper → Task 1.
- Second-order isolation (blast-radius, Qdrant, audit chain) → Task 6.
- Pydantic v2 DTOs + MyPy → Tasks 1–4 DTOs; completion gate runs mypy.

**2. Placeholder scan:** No "TBD/TODO/handle edge cases/similar to Task N". Every code step carries real code; the shared migration file is extended with exact `op.create_table` blocks per task (repeated in full, not referenced).

**3. Type consistency:** `Project.id: Mapped[uuid.UUID]`; `project_scoped_query(session, model, project_id) -> Select`; `resource_metadata` → DB column `"metadata"` used identically in model (Task 2), migration DDL (`"metadata"` column), and tests. DTO literals (`ComputeKind`, `K8sKind`, `HealthStatus`, `AlertState`, `MemberRole`, `ProjectStatus`) defined once and reused. `NEW_TABLES` ends at all 12 tables (Task 4 note).

**4. Review Focus:** blast-radius / Qdrant / audit-chain second-order → Task 6 (3 tests); NULL-project_id-before-backfill + explicit Legacy → Task 5; stray second head → Task 6 single-head guard; Secret no value/ciphertext → Task 4 guard test; `metadata` reserved-name collision → Task 2 test. All seven lines pinned to a task with a named test.
