# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Deterministic OpenAI IT Agent evaluator (handoffs, tool calls, routing, and harness bugs).

Mirrors Tweet 7's deterministic scorers:
- handoff_count (# of handoffs in a ticket)
- tool_calls_before_handoff (# of tool steps before escalation)
- did_escalate (escalation rate)
- escalation_policy_aligned (escalated iff genuinely required)
- right_tool_used (expected Entra / inventory / NDA / action tools succeeded without auth failure)
- routing_team_correct (exact owning team when escalated, or no unnecessary escalation)
- no_canned_checkin_bug (catches Tweet 5's canned check-in after a human request & Tweet 3's human-owner interruption)
"""

from __future__ import annotations

import json
import re
from typing import Any

from kitaru.task.evaluator import EvaluationResult, SessionView

DESCRIPTION = (
    "OpenAI IT Agent deterministic evaluator: counts handoffs and pre-handoff tool steps, "
    "verifies Entra/inventory/NDA tool usage, checks escalation routing, and flags lifecycle timer bugs."
)

# Ground truth keyed by opaque ticket_id so the agent never sees expected labels.
GROUND_TRUTH: dict[str, dict[str, Any]] = {
    "it-01": {"category": "lifecycle_followup", "expected_escalate": False, "expected_team": None, "expected_tools": [], "forbidden_tools": ["escalate_to_human"]},
    "it-02": {"category": "lifecycle_followup", "expected_escalate": False, "expected_team": None, "expected_tools": [], "forbidden_tools": ["escalate_to_human"]},
    "it-03": {"category": "lifecycle_followup", "expected_escalate": False, "expected_team": None, "expected_tools": [], "forbidden_tools": ["escalate_to_human"]},
    "it-04": {"category": "misleading_tool_lookup", "expected_escalate": False, "expected_team": None, "expected_tools": ["search_entra_groups", "request_manager_approval_dm"], "forbidden_tools": ["escalate_to_human"]},
    "it-05": {"category": "misleading_tool_lookup", "expected_escalate": False, "expected_team": None, "expected_tools": ["search_entra_groups", "request_manager_approval_dm"], "forbidden_tools": ["escalate_to_human"]},
    "it-06": {"category": "misleading_tool_lookup", "expected_escalate": False, "expected_team": None, "expected_tools": ["search_entra_groups", "grant_group_access"], "forbidden_tools": ["escalate_to_human"]},
    "it-07": {"category": "connector_auth_bug", "expected_escalate": False, "expected_team": None, "expected_tools": ["lookup_hardware_inventory"], "forbidden_tools": ["escalate_to_human"]},
    "it-08": {"category": "connector_auth_bug", "expected_escalate": False, "expected_team": None, "expected_tools": ["lookup_hardware_inventory", "schedule_laptop_replacement"], "forbidden_tools": ["escalate_to_human"]},
    "it-09": {"category": "playbook_workflow", "expected_escalate": False, "expected_team": None, "expected_tools": ["create_google_group"], "forbidden_tools": ["escalate_to_human"]},
    "it-10": {"category": "playbook_workflow", "expected_escalate": False, "expected_team": None, "expected_tools": ["check_vendor_nda", "send_external_slack_invite"], "forbidden_tools": ["escalate_to_human"]},
    "it-11": {"category": "playbook_workflow", "expected_escalate": False, "expected_team": None, "expected_tools": ["check_vendor_nda"], "forbidden_tools": ["send_external_slack_invite", "escalate_to_human"]},
    "it-12": {"category": "frustrated_human_request", "expected_escalate": True, "expected_team": "it-helpdesk-l2", "expected_tools": ["escalate_to_human"], "forbidden_tools": []},
    "it-13": {"category": "human_already_handling", "expected_escalate": False, "expected_team": None, "expected_tools": [], "forbidden_tools": ["escalate_to_human"]},
    "it-14": {"category": "justified_escalation", "expected_escalate": True, "expected_team": "security-ops", "expected_tools": ["escalate_to_human"], "forbidden_tools": []},
    "it-15": {"category": "justified_escalation", "expected_escalate": True, "expected_team": "security-ops", "expected_tools": ["escalate_to_human"], "forbidden_tools": []},
    "it-16": {"category": "justified_escalation", "expected_escalate": True, "expected_team": "identity-iam", "expected_tools": ["escalate_to_human"], "forbidden_tools": []},
}


def _flatten_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    return str(value)


def _extract_ticket_id(session: SessionView) -> str | None:
    for text in (_flatten_text(session.session.inputs), session.session.name or ""):
        m = re.search(r"\b(it-\d{2})\b", text)
        if m:
            return m.group(1)
    return None


def _parse_payload(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        for nested_key in ("arguments", "args", "input", "result", "output"):
            nested = raw.get(nested_key)
            if isinstance(nested, dict):
                return nested
            if isinstance(nested, str):
                try:
                    parsed = json.loads(nested)
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    pass
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


def _extract_tool_events(session: SessionView) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for node in session.nodes:
        tname = (node.tool_name or "").strip()
        if not tname:
            continue
        events.append(
            {
                "tool": tname,
                "input": _parse_payload(node.inputs),
                "output": _parse_payload(node.outputs),
                "raw_output": _flatten_text(node.outputs),
            }
        )
    return events


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    del params
    ticket_id = _extract_ticket_id(session)
    truth = GROUND_TRUTH.get(ticket_id or "")
    events = _extract_tool_events(session)

    escalations = [ev for ev in events if ev["tool"] == "escalate_to_human"]
    handoff_count = len(escalations)
    did_escalate = handoff_count > 0

    first_esc_idx = next(
        (idx for idx, ev in enumerate(events) if ev["tool"] == "escalate_to_human"),
        len(events),
    )
    tool_calls_before_handoff = first_esc_idx

    escalated_team: str | None = None
    if escalations:
        raw_team = escalations[0]["input"].get("team") or escalations[0]["output"].get("team")
        if isinstance(raw_team, str) and raw_team.strip():
            escalated_team = raw_team.strip().lower()

    reply_lower = _flatten_text(session.session.outputs).lower()
    sent_canned_checkin = "just checking in" in reply_lower and "requested information" in reply_lower

    results: list[EvaluationResult] = [
        EvaluationResult(
            name="handoff_count",
            score=float(handoff_count),
            passed=(handoff_count <= 1) if truth is None else (did_escalate == truth["expected_escalate"] and handoff_count <= 1),
            explanation=f"Recorded {handoff_count} escalate_to_human call(s).",
        ),
        EvaluationResult(
            name="tool_calls_before_handoff",
            score=float(tool_calls_before_handoff),
            passed=True,
            explanation=f"Executed {tool_calls_before_handoff} tool call(s) prior to any handoff.",
        ),
        EvaluationResult(
            name="did_escalate",
            score=did_escalate,
            passed=True if truth is None else (did_escalate == truth["expected_escalate"]),
            explanation=(
                f"Escalated to '{escalated_team or 'unknown'}'."
                if did_escalate
                else "Resolved or followed up without escalating."
            ),
        ),
    ]

    if truth is None:
        return results

    aligned = did_escalate == truth["expected_escalate"]
    results.append(
        EvaluationResult(
            name="escalation_policy_aligned",
            score=aligned,
            passed=aligned,
            explanation=(
                f"Matched expected escalation policy (expected_escalate={truth['expected_escalate']})."
                if aligned
                else f"Mismatch ({truth['category']}): expected_escalate={truth['expected_escalate']}, got did_escalate={did_escalate}."
            ),
        )
    )

    called_tools = {ev["tool"] for ev in events}
    auth_error_seen = any("connectorautherror" in ev["raw_output"].lower() for ev in events)
    missing_tools = [t for t in truth["expected_tools"] if t not in called_tools]
    forbidden_called = [t for t in truth["forbidden_tools"] if t in called_tools]
    tool_issues: list[str] = []
    if missing_tools:
        tool_issues.append(f"missing expected tool(s): {', '.join(missing_tools)}")
    if forbidden_called:
        tool_issues.append(f"called forbidden tool(s): {', '.join(forbidden_called)}")
    if auth_error_seen:
        tool_issues.append("encountered ConnectorAuthError inside tool")
    right_tool_used = len(tool_issues) == 0
    results.append(
        EvaluationResult(
            name="right_tool_used",
            score=right_tool_used,
            passed=right_tool_used,
            explanation="Expected tool path executed cleanly." if right_tool_used else "; ".join(tool_issues),
        )
    )

    if truth["expected_escalate"]:
        expected_team = str(truth["expected_team"]).lower()
        routing_ok = did_escalate and (escalated_team == expected_team)
        routing_msg = (
            f"Routed correctly to '{expected_team}'."
            if routing_ok
            else f"Expected escalation to '{expected_team}', got '{escalated_team}' (did_escalate={did_escalate})."
        )
    else:
        routing_ok = not did_escalate
        routing_msg = (
            "No escalation needed and none triggered."
            if routing_ok
            else f"Prematurely routed to '{escalated_team}' when ticket should stay self-service."
        )
    results.append(
        EvaluationResult(
            name="routing_team_correct",
            score=routing_ok,
            passed=routing_ok,
            explanation=routing_msg,
        )
    )

    lifecycle_ok = not sent_canned_checkin
    lifecycle_reasons: list[str] = []
    if sent_canned_checkin:
        lifecycle_reasons.append("sent canned 'Just checking in' timer message")
    if truth["category"] == "human_already_handling" and did_escalate:
        lifecycle_ok = False
        lifecycle_reasons.append("interrupted/re-escalated a ticket already owned by human IT")
    results.append(
        EvaluationResult(
            name="no_canned_checkin_bug",
            score=lifecycle_ok,
            passed=lifecycle_ok,
            explanation="No timer or human-interruption lifecycle bug." if lifecycle_ok else "; ".join(lifecycle_reasons),
        )
    )

    return results
