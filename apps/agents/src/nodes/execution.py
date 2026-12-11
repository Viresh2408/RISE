"""Execution Agent node for RISE.

Carries out approved ActionPlans via allow-listed MCP tools.
Enforces:
  1. Strict plan hash verification (ACTION_PLAN_CHANGED 409).
  2. Per-resource Redis locking (RESOURCE_LOCKED 409).
  3. Sequential step execution through MCP Client Gateway allow-list middleware.
  4. Immediate abort on partial tool failure (deferring rollback to Verification/Rollback node).
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

from mcp_client.gateway import MCPGateway
from mcp_client.hash import compute_action_plan_hash
from mcp_client.lock import ResourceLockManager, ResourceLockedException, ResourceLockUnavailableError
from schemas.agent_state import ActionPlan, ExecutionLog

logger = logging.getLogger(__name__)


def _live_post_action_metrics(
    tenant_id: Any,
    incident_id: Any,
    *,
    action_type: Optional[str] = None,
    db_session: Any = None,
) -> Dict[str, Any]:
    """Build post-action metrics honestly (WS-4b/c).

    Project-scoped incidents get a REAL post-fix read via the telemetry
    poller; Prometheus unreachable yields ``{"missing_data": True}`` so the
    verifier goes inconclusive/rollback instead of trusting a sentinel.
    Non-project code-fix incidents remain explicitly unmeasured. The local
    non-code-fix execution harness also reports ``unmeasured`` rather than
    fabricating a healthy status or zero error rate, so no path can be closed
    on a sentinel.
    """
    if db_session is not None and incident_id:
        try:
            import uuid as _uuid
            from sqlalchemy import select as _select
            from db.models import Incident as _Incident
            try:
                iid = _uuid.UUID(str(incident_id))
            except (ValueError, TypeError):
                iid = None
            incident = None
            if iid is not None:
                incident = db_session.execute(_select(_Incident).where(
                    _Incident.id == iid)).scalar_one_or_none()
            if incident is not None and getattr(incident, "project_id", None):
                from apps.agents.src.nodes.verification import select_project_health_signal
                from apps.api.src.services.telemetry.poller import query_health, scrape_prometheus
                from db.models import Project
                project = db_session.execute(_select(Project).where(
                    Project.id == incident.project_id,
                    Project.tenant_id == getattr(incident, "tenant_id", tenant_id),
                )).scalar_one_or_none()
                signal = select_project_health_signal(
                    getattr(project, "health_config", {}) if project is not None else {})
                if signal["signal_kind"] == "availability":
                    snapshot = query_health(
                        incident.project_id,
                        promql=signal["promql"],
                        tenant_id=getattr(incident, "tenant_id", tenant_id),
                    )
                    if snapshot.get("status") in {"unavailable", "unknown"}:
                        return {
                            "missing_data": True,
                            "reason": snapshot.get("summary", {}).get(
                                "error", "no post-action health sample"
                            ),
                            "query": signal["promql"],
                        }
                    return {
                        "health_status": snapshot.get("status"),
                        "live_snapshot": True,
                        "signal_kind": signal["signal_kind"],
                        "query": signal["promql"],
                        "summary": snapshot.get("summary", {}),
                    }

                data = scrape_prometheus(signal["promql"])
                series = data.get("result", [])
                values = [float((item.get("value") or [None, None])[1]) for item in series]
                if not values:
                    return {
                        "missing_data": True,
                        "reason": "no post-action error/health samples returned",
                        "query": signal["promql"],
                    }
                worst = max(values)
                return {
                    "health_status": "healthy" if worst <= signal["error_threshold"] else "degraded",
                    "live_snapshot": True,
                    "signal_kind": signal["signal_kind"],
                    "query": signal["promql"],
                    "signal_values": values,
                    "error_threshold": signal["error_threshold"],
                }
        except Exception as exc:
            logger.warning("execution live metrics read failed: %s", exc)
            return {"missing_data": True, "reason": f"live read failed: {exc}"}
    if action_type != "code_fix_pr":
        # Honest no-op completion: this harness path did not measure live
        # telemetry, so it must NOT fabricate a healthy status or a zero
        # error rate. Mark it explicitly unmeasured so the verifier goes
        # inconclusive/rollback (never success) instead of trusting a sentinel.
        return {
            "unmeasured": True,
            "reason": "no project telemetry source for this non-code-fix harness action",
        }
    return {
        "unmeasured": True,
        "reason": "no project telemetry source for this code-fix action",
    }


class ActionPlanChangedError(ValueError):
    """Raised when an action plan hash does not match the approved hash."""

    def __init__(self, message: str = "Action plan hash changed since approval"):
        self.code = "ACTION_PLAN_CHANGED"
        self.status_code = 409
        super().__init__(message)


class InvalidActionPlanError(TypeError):
    """Raised when a raw plan cannot be coerced into an ActionPlan."""


def coerce_action_plan(raw_plan: Any) -> ActionPlan:
    """Normalize a raw plan (dict or ActionPlan) into an ActionPlan.

    This is the single source of truth for turning a raw plan into the ActionPlan
    that gets hashed and executed. Any caller that needs to compute the approved
    plan hash *before* execution (e.g. the orchestrator's human-approval gate)
    MUST use this helper so its anchor hash matches the hash ``run_execution_agent``
    recomputes at execution time. In particular the ``plan_rationale`` default
    injection below must be applied identically on both sides — otherwise the
    canonical hashes diverge and a legitimate approved execution fails closed with
    a spurious ACTION_PLAN_CHANGED.
    """
    if isinstance(raw_plan, ActionPlan):
        return raw_plan
    if isinstance(raw_plan, dict):
        plan_dict = dict(raw_plan)
        if not plan_dict.get("plan_rationale"):
            plan_dict["plan_rationale"] = f"Remediate via {plan_dict.get('action_type', 'action')}"
        return ActionPlan(**plan_dict)
    raise InvalidActionPlanError(f"Invalid action_plan type: {type(raw_plan)}")


async def run_execution_agent(
    state: Dict[str, Any],
    *,
    gateway: Optional[MCPGateway] = None,
    redis_client: Optional[Any] = None,
    db_session: Optional[Any] = None,
) -> Dict[str, Any]:
    """Execute the Execution Agent node logic."""
    new_state = dict(state)

    raw_plan = state.get("action_plan") or (state.get("decision") or {}).get("action_plan")
    if not raw_plan:
        err_msg = "No action_plan present in state for Execution Agent"
        logger.error(err_msg)
        execution_log = ExecutionLog(
            status="failed",
            steps_completed=0,
            steps_total=0,
            error=err_msg,
        ).model_dump()
        new_state["execution_log"] = execution_log
        return new_state

    # Parse ActionPlan model if needed (shared normalization — see coerce_action_plan
    # so the executor and the approval gate hash the plan identically).
    try:
        action_plan = coerce_action_plan(raw_plan)
    except InvalidActionPlanError as exc:
        execution_log = ExecutionLog(
            status="failed",
            steps_completed=0,
            steps_total=0,
            error=str(exc),
        ).model_dump()
        new_state["execution_log"] = execution_log
        return new_state

    # 1. Plan Hash Verification
    approved_hash = state.get("approved_plan_hash")
    current_hash = compute_action_plan_hash(action_plan)

    # Fail closed when the caller marks this run as approval-bearing: an execution
    # that is SUPPOSED to be anchored to a persisted human approval must not run
    # un-anchored. This closes the "only enforced when a hash happens to be present"
    # gap on the canonical approval path (ADR-005); default is off, so raw/staging
    # harness callers that never had an anchor are unaffected.
    env_name = (state.get("environment") or os.environ.get("ENVIRONMENT", "local")).lower().strip()
    is_prod_env = env_name in ("production", "prod")
    is_rollback = bool(state.get("is_rollback") or getattr(action_plan, "action_type", "") == "rollback")
    requires_anchor = (
        state.get("require_approved_hash")
        or state.get("human_approval") == "approved"
        or (is_prod_env and not is_rollback)
    )
    if requires_anchor and not approved_hash:
        err_msg = "Execution requires an approved plan hash anchor, but none was supplied"
        logger.error(err_msg)
        execution_log = ExecutionLog(
            status="failed",
            steps_completed=0,
            steps_total=len(action_plan.action_steps),
            error=err_msg,
        ).model_dump()
        new_state["execution_log"] = execution_log
        new_state["error"] = err_msg
        new_state["error_code"] = "ACTION_PLAN_CHANGED"
        return new_state

    if approved_hash and approved_hash != current_hash:
        logger.error("Plan hash mismatch: approved=%s, current=%s", approved_hash, current_hash)
        err = ActionPlanChangedError(
            f"Action plan hash changed since approval (approved: {approved_hash[:8]}, current: {current_hash[:8]})"
        )
        execution_log = ExecutionLog(
            status="failed",
            steps_completed=0,
            steps_total=len(action_plan.action_steps),
            error=str(err),
        ).model_dump()
        new_state["execution_log"] = execution_log
        new_state["error"] = str(err)
        new_state["error_code"] = "ACTION_PLAN_CHANGED"
        return new_state

    # 2. Per-Resource Redis Locking
    resource_id = state.get("resource_id") or state.get("affected_service") or "default-resource"
    lock_token: Optional[str] = None

    try:
        lock_token = ResourceLockManager.acquire_lock(
            resource_id=resource_id,
            redis_client=redis_client,
            owner_id=state.get("incident_id"),
        )
    except (ResourceLockedException, ResourceLockUnavailableError) as rle:
        logger.error("Resource lock failed for '%s': %s", resource_id, rle)
        execution_log = ExecutionLog(
            status="failed",
            steps_completed=0,
            steps_total=len(action_plan.action_steps),
            error=str(rle),
        ).model_dump()
        new_state["execution_log"] = execution_log
        new_state["error"] = str(rle)
        new_state["error_code"] = rle.code
        return new_state

    # 3. Execute plan steps sequentially via MCP Gateway
    gw = gateway or MCPGateway()
    tenant_id = state.get("tenant_id", "00000000-0000-0000-0000-000000000001")
    incident_id = state.get("incident_id")
    environment = state.get("environment", "staging")

    steps_completed = 0
    steps_total = len(action_plan.action_steps)
    step_results = []
    last_error: Optional[str] = None

    try:
        for idx, step in enumerate(action_plan.action_steps):
            logger.info("Execution Agent running step %d/%d: %s", idx + 1, steps_total, step.tool)
            try:
                res = await gw.dispatch_tool_call(
                    agent_identity="execution-agent",
                    tool_name=step.tool,
                    params=step.params,
                    approved_plan=action_plan,
                    approved_plan_hash=approved_hash,
                    step_index=idx,
                    environment=environment,
                    tenant_id=tenant_id,
                    incident_id=incident_id,
                    resource_id=resource_id,
                    redis_client=redis_client,
                    db_session=db_session,
                )

                # A tool that reports an explicit failure or unavailable backend
                # did not remediate anything. Never count it as a completed step
                # (previously only GitHub tools were checked, so a no-op
                # rollback/scale with no cluster reachable looked successful).
                if isinstance(res, dict) and (
                    res.get("status") in ("failed", "unavailable")
                    or res.get("success") is False
                ):
                    err_msg = (
                        res.get("error")
                        or res.get("message")
                        or f"Tool '{step.tool}' reported {res.get('status') or 'failure'}"
                    )
                    raise RuntimeError(err_msg)

                # Strict validation of response payload for GitHub / PR tools
                if step.tool in ("create_pr", "code_fix_pr", "apply_github_patch", "git_commit"):
                    if not isinstance(res, dict):
                        raise ValueError(f"Tool '{step.tool}' returned invalid response type: {type(res).__name__}")
                    if res.get("status") == "failed" or res.get("success") is False:
                        err_msg = res.get("error") or res.get("message") or "GitHub API execution failed"
                        raise RuntimeError(f"Tool '{step.tool}' execution failed: {err_msg}")
                    
                    if step.tool in ("create_pr", "code_fix_pr"):
                        pr_num = res.get("pr_number") or res.get("number")
                        pr_url = res.get("pr_url") or res.get("html_url")
                        has_real_pr = (
                            (isinstance(pr_num, int) and pr_num > 0)
                            or (isinstance(pr_url, str) and "/pull/" in pr_url and "/pull/new" not in pr_url)
                        )
                        if not has_real_pr:
                            raise RuntimeError(
                                f"Tool '{step.tool}' response missing a genuine Pull Request entity (no valid PR number or PR URL): {res}"
                            )
                    else:
                        has_commit = bool(res.get("commit_sha"))
                        if not has_commit:
                            raise RuntimeError(
                                f"Tool '{step.tool}' response missing valid commit SHA: {res}"
                            )

                steps_completed += 1
                step_results.append(res)
            except Exception as step_exc:
                logger.error("Tool execution failed at step %d (%s): %s", idx + 1, step.tool, step_exc)
                last_error = str(step_exc)
                # ABORT IMMEDIATELY - do NOT run remaining steps
                break

        # Construct final ExecutionLog outcome
        if steps_completed == steps_total:
            result_str = f"Successfully executed all {steps_total} steps in action plan." if steps_total > 0 else "No execution steps required."
            # Check if any PR was created
            for r in step_results:
                if isinstance(r, dict) and "pr_url" in r:
                    result_str += f" Created PR: {r['pr_url']}"
            execution_log = ExecutionLog(
                status="success",
                steps_completed=steps_completed,
                steps_total=steps_total,
                result=result_str,
            )
            if not new_state.get("post_action_metrics"):
                new_state["post_action_metrics"] = _live_post_action_metrics(
                    tenant_id, incident_id, action_type=action_plan.action_type,
                    db_session=db_session)
        elif steps_completed > 0:
            execution_log = ExecutionLog(
                status="partial",
                steps_completed=steps_completed,
                steps_total=steps_total,
                error=last_error or "Partial execution aborted on tool failure",
            )
        else:
            execution_log = ExecutionLog(
                status="failed",
                steps_completed=0,
                steps_total=steps_total,
                error=last_error or "First step failed execution",
            )

        new_state["execution_log"] = execution_log.model_dump()
        return new_state

    finally:
        # Release resource lock when execution completes
        if lock_token:
            try:
                ResourceLockManager.release_lock(
                    resource_id=resource_id,
                    lock_token=lock_token,
                    redis_client=redis_client,
                )
            except Exception as release_exc:
                logger.warning("Failed to release lock for '%s': %s", resource_id, release_exc)
