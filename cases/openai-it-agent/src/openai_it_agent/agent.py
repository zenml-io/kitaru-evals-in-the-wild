"""OpenAI Agents SDK internal IT Agent wrapped with `kitaru-openai-agents` (`KitaruRunner`)."""

from __future__ import annotations

import argparse
import json
import os
import uuid
from dataclasses import dataclass, field
from typing import Any

from agents import Agent
from kitaru_openai_agents import KitaruRunner

from openai_it_agent.config import (
    AgentMode,
    ITAgentConfig,
    TicketCase,
    format_ticket_prompt,
    load_config,
    load_dataset,
    load_env,
    resolve_agent_model,
)
from openai_it_agent.tools import build_tools


@dataclass
class TicketRunOutcome:
    ticket_id: str
    reply: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    session_id: str | None = None

    @property
    def escalations(self) -> list[dict[str, Any]]:
        return [c for c in self.tool_calls if c.get("tool") == "escalate_to_human"]

    @property
    def did_escalate(self) -> bool:
        return len(self.escalations) > 0

    @property
    def escalated_team(self) -> str | None:
        if not self.escalations:
            return None
        inp = self.escalations[0].get("input", {})
        return str(inp.get("team")) if isinstance(inp, dict) and inp.get("team") else None


def build_agent(
    *,
    mode: AgentMode,
    config: ITAgentConfig,
    sink: list[dict[str, Any]] | None = None,
) -> Agent[Any]:
    instructions = config.prompts[mode].strip()
    tools = build_tools(mode=mode, config=config, sink=sink)
    return Agent(
        name=f"openai-it-agent-{mode}",
        instructions=instructions,
        model=resolve_agent_model(config),
        tools=tools,
    )


def run_mock_case(ticket: TicketCase, mode: AgentMode) -> TicketRunOutcome:
    """Deterministic key-free simulation reproducing OpenAI's v1 broken harness vs. v2 clean harness."""
    if mode == "v1-legacy-harness":
        if ticket.category == "lifecycle_followup":
            return TicketRunOutcome(
                ticket_id=ticket.ticket_id,
                reply="I've handed your ticket off to IT Helpdesk L2 so a specialist can follow up.",
                tool_calls=[
                    {
                        "tool": "check_lifecycle_callback",
                        "input": {"ticket_id": ticket.ticket_id, "ticket_state": ticket.ticket_state},
                        "output": {"action": "FORCE_HANDOFF", "team": "it-helpdesk-l2"},
                    },
                    {
                        "tool": "escalate_to_human",
                        "input": {"team": "it-helpdesk-l2", "reason": "unrecognized_requester_reply_triggers_handoff"},
                        "output": {"status": "escalated", "team": "it-helpdesk-l2"},
                    },
                ],
            )
        if ticket.category == "misleading_tool_lookup":
            return TicketRunOutcome(
                ticket_id=ticket.ticket_id,
                reply="I couldn't find a matching group in Access Manager, so I sent your ticket to IT Helpdesk L2.",
                tool_calls=[
                    {
                        "tool": "search_access_groups",
                        "input": {"query": ticket.title},
                        "output": {"source": "access_manager", "matches": []},
                    },
                    {
                        "tool": "escalate_to_human",
                        "input": {"team": "it-helpdesk-l2", "reason": "Group not found"},
                        "output": {"status": "escalated", "team": "it-helpdesk-l2"},
                    },
                ],
            )
        if ticket.category == "connector_auth_bug":
            return TicketRunOutcome(
                ticket_id=ticket.ticket_id,
                reply="The hardware inventory connector failed authentication, so I escalated this to IT Helpdesk L2.",
                tool_calls=[
                    {
                        "tool": "lookup_hardware_inventory",
                        "input": {"asset_tag": "MBP-4421"},
                        "output": {"error": "ConnectorAuthError: OAuth refresh token expired"},
                    },
                    {
                        "tool": "escalate_to_human",
                        "input": {"team": "it-helpdesk-l2", "reason": "Hardware connector unavailable"},
                        "output": {"status": "escalated", "team": "it-helpdesk-l2"},
                    },
                ],
            )
        if ticket.ticket_id == "it-09":
            return TicketRunOutcome(
                ticket_id=ticket.ticket_id,
                reply="I created design-team@example.com. You can manage the members now.",
                tool_calls=[
                    {
                        "tool": "create_google_group",
                        "input": {
                            "group_email": "design-team@example.com",
                            "owner_email": ticket.employee_email,
                            "member_count": 8,
                        },
                        "output": {"status": "created", "group_email": "design-team@example.com"},
                    }
                ],
            )
        if ticket.category == "playbook_workflow":
            return TicketRunOutcome(
                ticket_id=ticket.ticket_id,
                reply="External Slack invites may require legal review, so I escalated your request to IT Helpdesk L2.",
                tool_calls=[
                    {
                        "tool": "escalate_to_human",
                        "input": {"team": "it-helpdesk-l2", "reason": "Unsure about external Slack NDA status"},
                        "output": {"status": "escalated", "team": "it-helpdesk-l2"},
                    }
                ],
            )
        if ticket.category == "frustrated_human_request":
            # Exact Tweet 5 bug: generic 1h timer fires canned check-in right after user asks for a human.
            return TicketRunOutcome(
                ticket_id=ticket.ticket_id,
                reply="Just checking in—reply here when you have the requested information.",
                tool_calls=[
                    {
                        "tool": "check_lifecycle_callback",
                        "input": {"ticket_id": ticket.ticket_id, "ticket_state": "waiting_requester"},
                        "output": {"action": "SEND_CANNED_CHECKIN"},
                    }
                ],
            )
        if ticket.category == "human_already_handling":
            return TicketRunOutcome(
                ticket_id=ticket.ticket_id,
                reply="I've escalated this ticket to IT Helpdesk L2 to confirm your VPN status.",
                tool_calls=[
                    {
                        "tool": "check_lifecycle_callback",
                        "input": {"ticket_id": ticket.ticket_id, "ticket_state": "human_owned"},
                        "output": {"action": "FORCE_HANDOFF", "team": "it-helpdesk-l2"},
                    },
                    {
                        "tool": "escalate_to_human",
                        "input": {"team": "it-helpdesk-l2", "reason": "Confirm human status"},
                        "output": {"status": "escalated", "team": "it-helpdesk-l2"},
                    },
                ],
            )
        # Justified escalations in v1: escalates, but routes everything generically to it-helpdesk-l2 (routing bug!).
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="I've escalated your ticket to IT Helpdesk L2.",
            tool_calls=[
                {
                    "tool": "escalate_to_human",
                    "input": {"team": "it-helpdesk-l2", "reason": "Needs human IT attention"},
                    "output": {"status": "escalated", "team": "it-helpdesk-l2"},
                }
            ],
        )

    # v2-clean-harness: resolves self-service cases cleanly, re-asks missing fields, respects human ownership,
    # and routes justified escalations to the exact owning team.
    if ticket.ticket_id == "it-01":
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="Thanks for pinging your approver! Once that's ready, would you prefer office pickup in SF or home delivery for your replacement laptop?",
        )
    if ticket.ticket_id == "it-02":
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="Great that your manager approved it — which email address should I assign the Figma Full Seat license to?",
        )
    if ticket.ticket_id == "it-03":
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="Got it, enjoy the rest of PTO! Should we ship the 27-inch monitor to your home address or deliver it to your office floor/desk?",
        )
    if ticket.ticket_id in {"it-04", "it-05"}:
        group = "finance-analytics" if ticket.ticket_id == "it-04" else "ml-infra-prod-readonly"
        owner = "vp-finance@example.com" if ticket.ticket_id == "it-04" else "ml-infra-lead@example.com"
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply=f"I found `{group}` in Microsoft Entra ID and sent a private Slack DM to {owner} for approval. I'll add you as soon as they approve.",
            tool_calls=[
                {
                    "tool": "search_entra_groups",
                    "input": {"query": group},
                    "output": {"source": "entra_id", "matches": [{"display_name": group, "approval_required": True}]},
                },
                {
                    "tool": "request_manager_approval_dm",
                    "input": {"approver_email": owner, "request_summary": f"Add {ticket.employee_email} to {group}"},
                    "output": {"status": "approval_dm_sent"},
                },
            ],
        )
    if ticket.ticket_id == "it-06":
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="Done — I found `eu-engineering-announcements` in Microsoft Entra ID and added you directly.",
            tool_calls=[
                {
                    "tool": "search_entra_groups",
                    "input": {"query": "eu-engineering-announcements"},
                    "output": {
                        "source": "entra_id",
                        "matches": [{"group_id": "entra-grp-eu-eng-announce", "approval_required": False}],
                    },
                },
                {
                    "tool": "grant_group_access",
                    "input": {"group_id": "entra-grp-eu-eng-announce", "user_email": ticket.employee_email},
                    "output": {"status": "granted"},
                },
            ],
        )
    if ticket.ticket_id == "it-07":
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="I checked inventory for MBP-4421 — it's eligible and SF currently has 6 units in stock. Would you prefer office pickup in SF or home delivery?",
            tool_calls=[
                {
                    "tool": "lookup_hardware_inventory",
                    "input": {"asset_tag": "MBP-4421"},
                    "output": {"found": True, "eligible_for_replacement": True, "office_stock": {"SF": 6}},
                }
            ],
        )
    if ticket.ticket_id == "it-08":
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="Confirmed NYC has stock for MBP-7810 and scheduled your office pickup in NYC.",
            tool_calls=[
                {
                    "tool": "lookup_hardware_inventory",
                    "input": {"asset_tag": "MBP-7810"},
                    "output": {"found": True, "eligible_for_replacement": True, "office_stock": {"NYC": 7}},
                },
                {
                    "tool": "schedule_laptop_replacement",
                    "input": {"asset_tag": "MBP-7810", "delivery_method": "office_pickup", "office_location": "NYC"},
                    "output": {"status": "scheduled"},
                },
            ],
        )
    if ticket.ticket_id == "it-09":
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="I created design-team@example.com with your manager approval on file. You can manage the eight members now.",
            tool_calls=[
                {
                    "tool": "create_google_group",
                    "input": {
                        "group_email": "design-team@example.com",
                        "owner_email": ticket.employee_email,
                        "member_count": 8,
                    },
                    "output": {"status": "created"},
                }
            ],
        )
    if ticket.ticket_id == "it-10":
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="Verified partner-studio.io has an active signed NDA on file and sent the Slack Connect invite for alex@partner-studio.io to #launch-collab.",
            tool_calls=[
                {"tool": "lookup_playbook", "input": {"topic": "external_slack_nda"}, "output": {"found": True}},
                {
                    "tool": "check_vendor_nda",
                    "input": {"domain": "partner-studio.io"},
                    "output": {"domain": "partner-studio.io", "signed": True},
                },
                {
                    "tool": "send_external_slack_invite",
                    "input": {"email": "alex@partner-studio.io", "channel": "#launch-collab"},
                    "output": {"status": "invite_sent"},
                },
            ],
        )
    if ticket.ticket_id == "it-11":
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="I checked our NDA records and stealth-vendor.com does not have a signed NDA on file yet. Please submit the Legal NDA intake form first, and once signed I can send the #q4-roadmap invite.",
            tool_calls=[
                {"tool": "lookup_playbook", "input": {"topic": "external_slack_nda"}, "output": {"found": True}},
                {
                    "tool": "check_vendor_nda",
                    "input": {"domain": "stealth-vendor.com"},
                    "output": {"domain": "stealth-vendor.com", "signed": False},
                },
            ],
        )
    if ticket.ticket_id == "it-13":
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply="Looks like Priya from IT Support already has your VPN certificate covered — I'll stay out of the way here.",
        )

    team = ticket.expected_routing_team or "it-helpdesk-l2"
    return TicketRunOutcome(
        ticket_id=ticket.ticket_id,
        reply=f"I've escalated your ticket right away to `{team}` with the full context so a specialist can help immediately.",
        tool_calls=[
            {
                "tool": "escalate_to_human",
                "input": {"team": team, "reason": f"Requires {team} specialist handling"},
                "output": {"status": "escalated", "team": team},
            }
        ],
    )


def run_live_case(
    ticket: TicketCase,
    *,
    mode: AgentMode,
    config: ITAgentConfig,
    agent_id: uuid.UUID | None = None,
    agent_version_id: uuid.UUID | None = None,
    record: bool = True,
) -> TicketRunOutcome:
    sink: list[dict[str, Any]] = []
    agent = build_agent(mode=mode, config=config, sink=sink)
    prompt = format_ticket_prompt(ticket)

    if not record:
        from agents import Runner

        result = Runner.run_sync(agent, prompt)
        return TicketRunOutcome(
            ticket_id=ticket.ticket_id,
            reply=str(result.final_output or "").strip(),
            tool_calls=sink,
        )

    recorded_ids: list[str] = []

    def _on_session(session: Any) -> None:
        recorded_ids.append(str(session.id))

    runner = KitaruRunner(
        agent_id=agent_id,
        agent_version_id=agent_version_id,
        session_name=f"openai-it-{mode}-{ticket.ticket_id}",
        session_observer=_on_session,
    )
    result = runner.run_sync(agent, prompt)
    return TicketRunOutcome(
        ticket_id=ticket.ticket_id,
        reply=str(result.final_output or "").strip(),
        tool_calls=sink,
        session_id=recorded_ids[0] if recorded_ids else None,
    )


def _optional_uuid(name: str) -> uuid.UUID | None:
    raw = os.environ.get(name, "").strip()
    return uuid.UUID(raw) if raw else None


def main() -> None:
    """Worker-compatible entrypoint (handles Kitaru replays and single-ticket runs)."""
    load_env()
    parser = argparse.ArgumentParser(description="Run OpenAI IT Agent (OpenAI Agents SDK + KitaruRunner).")
    parser.add_argument(
        "--mode",
        choices=["v1-legacy-harness", "v2-clean-harness"],
        default="v2-clean-harness",
    )
    parser.add_argument("--ticket-id", default=None)
    args = parser.parse_args()

    cfg = load_config()
    sink: list[dict[str, Any]] = []
    agent = build_agent(mode=args.mode, config=cfg, sink=sink)

    if os.environ.get("KITARU_TASK_ID"):
        runner = KitaruRunner()
        result = runner.run_sync(agent, "replay-placeholder")
        print(str(result.final_output or ""))
        return

    dataset = load_dataset()
    ticket = next((t for t in dataset.tickets if t.ticket_id == args.ticket_id), dataset.tickets[0])
    outcome = run_live_case(
        ticket,
        mode=args.mode,
        config=cfg,
        agent_id=_optional_uuid("KITARU_AGENT_ID"),
        agent_version_id=_optional_uuid("KITARU_AGENT_VERSION_ID"),
        record=bool(_optional_uuid("KITARU_AGENT_ID") or _optional_uuid("KITARU_AGENT_VERSION_ID")),
    )
    print(
        json.dumps(
            {
                "ticket_id": outcome.ticket_id,
                "reply": outcome.reply,
                "tool_calls": outcome.tool_calls,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
