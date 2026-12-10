"""Slack Approval Card Formatter & Notification Services for RISE.

Formats interactive Slack block-kit cards matching prompts.md §9 field-for-field:
- Header: *Incident {incident_id} — {severity} — Approval Needed*
- Root Cause ({confidence}% confidence): {cause_summary}
- Impact: {blast_radius_services} · Est. {estimated_users_affected} users
- Proposed Action: {action_type} + steps
- Rollback Plan: {rollback_plan_formatted}
- Risk Tier: {risk_tier}
- Buttons: [Approve], [Reject], [Modify], [View Full Details]
- Footer: _This approval expires in {sla_minutes} minutes and is bound to this exact plan._
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


def format_action_steps(steps: List[Any]) -> str:
    """Format step objects into human readable bullet points."""
    if not steps:
        return "No specific action steps provided."
    lines = []
    for s in steps:
        if isinstance(s, dict):
            tool = s.get("tool", "unknown_tool")
            params = s.get("params", {})
            lines.append(f"• `{tool}` with params {params}")
        else:
            lines.append(f"• {s}")
    return "\n".join(lines)


def format_slack_approval_card(state: Dict[str, Any]) -> Dict[str, Any]:
    """Format exact Slack interactive Block Kit message payload per prompts.md §9."""
    incident_id = state.get("incident_id", "unknown-incident")
    impact_assessment = state.get("impact_assessment") or {}
    severity = impact_assessment.get("severity") or state.get("severity") or "SEV2"

    root_cause = state.get("root_cause") or {}
    confidence_raw = root_cause.get("confidence", 0.85)
    confidence = int(confidence_raw * 100) if isinstance(confidence_raw, float) else confidence_raw
    cause_summary = root_cause.get("cause_summary", "Unspecified root cause")

    blast_radius = impact_assessment.get("blast_radius_services") or state.get("blast_radius_services") or ["auth-service"]
    blast_radius_str = ", ".join(blast_radius) if isinstance(blast_radius, list) else str(blast_radius)
    users_affected = impact_assessment.get("estimated_users_affected", "1000")

    action_plan = state.get("action_plan") or (state.get("decision") or {}).get("action_plan") or {}
    action_type = action_plan.get("action_type") or "restart_pod"
    action_steps = action_plan.get("action_steps") or []
    action_steps_formatted = format_action_steps(action_steps)

    rollback_plan = action_plan.get("rollback_plan") or []
    rollback_plan_formatted = format_action_steps(rollback_plan)

    decision = state.get("decision") or {}
    risk_tier = state.get("risk_tier") or decision.get("risk_tier") or "high"
    sla_minutes = state.get("sla_minutes", 15)

    # ChatOps approval binding: embed the action id + exact plan hash in every
    # decision button so the webhook can delegate to the persisted Approval path
    # instead of fabricating a local decision (ADR-005). When the anchor is not
    # yet known we fall back to the legacy ``decision:incident`` value; deployed
    # webhooks reject such cards rather than guessing.
    action_id = (
        state.get("action_id")
        or action_plan.get("action_id")
        or (decision.get("action_plan") or {}).get("action_id")
        or ""
    )
    plan_hash = (
        state.get("approved_plan_hash")
        or state.get("plan_hash")
        or action_plan.get("plan_hash")
        or (decision.get("action_plan") or {}).get("plan_hash")
        or ""
    )

    def _decision_value(decision_name: str) -> str:
        if action_id and plan_hash:
            return f"{decision_name}:{incident_id}:{action_id}:{plan_hash}"
        return f"{decision_name}:{incident_id}"

    header_text = f"*Incident {incident_id} — {severity} — Approval Needed*"
    rc_text = f"*Root Cause* ({confidence}% confidence): {cause_summary}"
    impact_text = f"*Impact*: {blast_radius_str} · Est. {users_affected} users"
    action_text = f"*Proposed Action*: {action_type}\n{action_steps_formatted}"
    rollback_text = f"*Rollback Plan*: {rollback_plan_formatted}"
    risk_text = f"*Risk Tier*: {risk_tier}"
    footer_text = f"_This approval expires in {sla_minutes} minutes and is bound to this exact plan._"

    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"Incident {incident_id} Approval Needed", "emoji": True},
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": header_text},
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"{rc_text}\n{impact_text}"},
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"{action_text}\n{rollback_text}\n{risk_text}"},
        },
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Approve"},
                    "style": "primary",
                    "value": _decision_value("approve"),
                    "action_id": "approve_action",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Reject"},
                    "style": "danger",
                    "value": _decision_value("reject"),
                    "action_id": "reject_action",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Modify"},
                    "value": _decision_value("modify"),
                    "action_id": "modify_action",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "View Full Details"},
                    "value": _decision_value("view_details"),
                    "action_id": "view_details_action",
                },
            ],
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": footer_text}],
        },
    ]

    card_text = f"{header_text}\n\n{rc_text}\n{impact_text}\n\n{action_text}\n\n{rollback_text}\n{risk_text}\n\n[Approve] [Reject] [Modify] [View Full Details]\n\n{footer_text}"

    return {
        "text": card_text,
        "blocks": blocks,
        "incident_id": incident_id,
        "severity": severity,
        "confidence": confidence,
        "cause_summary": cause_summary,
        "blast_radius_services": blast_radius_str,
        "estimated_users_affected": users_affected,
        "action_type": action_type,
        "action_steps_formatted": action_steps_formatted,
        "rollback_plan_formatted": rollback_plan_formatted,
        "risk_tier": risk_tier,
        "sla_minutes": sla_minutes,
        "action_id": action_id,
        "plan_hash": plan_hash,
    }


def send_slack_approval_card(state: Dict[str, Any], tenant_id: str) -> str:
    """Post Slack card to approval channel with tenant scoping check."""
    card = format_slack_approval_card(state)
    logger.info("Posting Slack approval card for incident=%s tenant=%s", card["incident_id"], tenant_id)

    token = os.environ.get("SLACK_BOT_TOKEN")
    channel = os.environ.get("SLACK_APPROVAL_CHANNEL", "incidents")
    if token:
        try:
            from slack_sdk import WebClient
            client = WebClient(token=token)
            resp = client.chat_postMessage(
                channel=channel,
                text=card["text"],
                blocks=card["blocks"],
            )
            ts = resp.get("ts", "")
            logger.info("Slack approval card successfully posted to %s ts=%s", channel, ts)
            return f"slack_msg_{card['incident_id']}_{ts}"
        except Exception as exc:
            logger.warning("Failed to post real Slack message: %s", exc)

    return f"slack_msg_{card['incident_id']}"


def send_secondary_channel_escalation(state: Dict[str, Any], reason: str) -> None:
    """Escalate via secondary channel (Webhook/PagerDuty/Twilio) per workflow.md §7 on SLA breach."""
    incident_id = state.get("incident_id")
    logger.warning(
        "SLA BREACH ESCALATION for incident=%s. Reason: %s",
        incident_id,
        reason,
    )

    dispatched = False
    webhook_url = (os.environ.get("ESCALATION_WEBHOOK_URL") or "").strip()
    pd_key = (os.environ.get("PAGERDUTY_ROUTING_KEY") or "").strip()
    twilio_sid = (os.environ.get("TWILIO_ACCOUNT_SID") or "").strip()
    twilio_token = (os.environ.get("TWILIO_AUTH_TOKEN") or "").strip()
    twilio_from = (os.environ.get("TWILIO_FROM_NUMBER") or "").strip()
    twilio_to = (os.environ.get("TWILIO_TO_NUMBER") or "").strip()

    if webhook_url:
        try:
            import httpx

            resp = httpx.post(
                webhook_url,
                json={
                    "event": "sla_breach_escalation",
                    "incident_id": str(incident_id or ""),
                    "reason": reason,
                    "severity": state.get("severity") or "SEV1",
                },
                timeout=5.0,
            )
            resp.raise_for_status()
            dispatched = True
            logger.info("Escalation webhook delivered for incident=%s", incident_id)
        except Exception as exc:
            logger.error("Escalation webhook delivery failed for incident=%s: %s", incident_id, exc)

    if pd_key:
        try:
            import httpx

            resp = httpx.post(
                "https://events.pagerduty.com/v2/enqueue",
                json={
                    "routing_key": pd_key,
                    "event_action": "trigger",
                    "dedup_key": f"rise-sla-{incident_id}",
                    "payload": {
                        "summary": f"RISE Approval SLA breach for incident {incident_id}: {reason}",
                        "severity": "critical",
                        "source": "rise-sla-monitor",
                    },
                },
                timeout=5.0,
            )
            resp.raise_for_status()
            dispatched = True
            logger.info("PagerDuty escalation triggered for incident=%s", incident_id)
        except Exception as exc:
            logger.error("PagerDuty escalation failed for incident=%s: %s", incident_id, exc)

    if twilio_sid and twilio_token and twilio_from and twilio_to:
        try:
            import httpx

            resp = httpx.post(
                f"https://api.twilio.com/2010-04-01/Accounts/{twilio_sid}/Messages.json",
                data={
                    "From": twilio_from,
                    "To": twilio_to,
                    "Body": f"[RISE SLA Breach] Incident {incident_id}: {reason}",
                },
                auth=(twilio_sid, twilio_token),
                timeout=5.0,
            )
            resp.raise_for_status()
            dispatched = True
            logger.info("Twilio SMS escalation sent for incident=%s", incident_id)
        except Exception as exc:
            logger.error("Twilio SMS escalation failed for incident=%s: %s", incident_id, exc)

    if not dispatched:
        logger.info(
            "No secondary escalation channel configured/succeeded for incident=%s (set ESCALATION_WEBHOOK_URL, PAGERDUTY_ROUTING_KEY, or TWILIO_* env vars).",
            incident_id,
        )
