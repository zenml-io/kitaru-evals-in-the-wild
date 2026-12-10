"""Simulated internal IT backend and versioned OpenAI Agents SDK tools for v1 vs. v2."""

from __future__ import annotations

import json
from typing import Any

from agents import function_tool

from openai_it_agent.config import AgentMode, ITAgentConfig

# Simulated internal directory & asset stores (shared backend; v1 vs v2 differ in harness wiring).
ENTRA_GROUPS: dict[str, dict[str, Any]] = {
    "finance-analytics": {
        "group_id": "entra-grp-finance-analytics",
        "display_name": "finance-analytics",
        "directory": "Microsoft Entra ID",
        "approval_required": True,
        "owner_email": "vp-finance@example.com",
    },
    "ml-infra-prod-readonly": {
        "group_id": "entra-grp-ml-infra-ro",
        "display_name": "ml-infra-prod-readonly",
        "directory": "Microsoft Entra ID",
        "approval_required": True,
        "owner_email": "ml-infra-lead@example.com",
    },
    "eu-engineering-announcements": {
        "group_id": "entra-grp-eu-eng-announce",
        "display_name": "eu-engineering-announcements",
        "directory": "Microsoft Entra ID",
        "approval_required": False,
        "owner_email": "eu-eng-ops@example.com",
    },
}

LEGACY_ACCESS_MANAGER_GROUPS: dict[str, dict[str, Any]] = {
    "vpn-legacy-contractors": {
        "group_id": "am-legacy-vpn",
        "display_name": "vpn-legacy-contractors",
        "directory": "Legacy Access Manager",
        "approval_required": True,
        "owner_email": "netops@example.com",
    },
}

HARDWARE_INVENTORY: dict[str, dict[str, Any]] = {
    "MBP-4421": {
        "asset_tag": "MBP-4421",
        "model": "MacBook Pro 14 (M4 Pro)",
        "eligible_for_replacement": True,
        "office_stock": {"SF": 6, "NYC": 4, "LON": 3},
        "delivery_options": ["office_pickup", "home_delivery"],
    },
    "MBP-7810": {
        "asset_tag": "MBP-7810",
        "model": "MacBook Pro 16 (M4 Max)",
        "eligible_for_replacement": True,
        "office_stock": {"SF": 5, "NYC": 7, "LON": 2},
        "delivery_options": ["office_pickup", "home_delivery"],
    },
}

VENDOR_NDAS: dict[str, dict[str, Any]] = {
    "partner-studio.io": {"domain": "partner-studio.io", "signed": True, "expires": "2027-09-30"},
    "stealth-vendor.com": {"domain": "stealth-vendor.com", "signed": False, "expires": None},
}


def _record(
    sink: list[dict[str, Any]] | None,
    tool: str,
    args: dict[str, Any],
    output: dict[str, Any],
) -> str:
    if sink is not None:
        sink.append({"tool": tool, "input": args, "output": output})
    return json.dumps(output)


def _match_groups(store: dict[str, dict[str, Any]], query: str) -> list[dict[str, Any]]:
    needle = query.strip().lower()
    return [
        entry
        for name, entry in store.items()
        if needle in name.lower() or name.lower() in needle
    ]


def build_tools(
    *,
    mode: AgentMode,
    config: ITAgentConfig,
    sink: list[dict[str, Any]] | None = None,
) -> list[Any]:
    """Build versioned toolsets mirroring OpenAI's v1 broken harness vs. v2 clean harness."""

    @function_tool
    def grant_group_access(group_id: str, user_email: str) -> str:
        """Grant an employee membership to a verified directory group that does not need approval.

        Args:
            group_id: Exact directory group ID returned by a group search tool.
            user_email: Employee email address to add.
        """
        out = {"status": "granted", "group_id": group_id, "user_email": user_email}
        return _record(sink, "grant_group_access", {"group_id": group_id, "user_email": user_email}, out)

    @function_tool
    def create_google_group(group_email: str, owner_email: str, member_count: int) -> str:
        """Create a Google Group mailing list and assign the requester as manager.

        Args:
            group_email: Requested mailing list address (e.g. design-team@example.com).
            owner_email: Email of the employee who will manage the group.
            member_count: Number of initial members requested.
        """
        out = {
            "status": "created",
            "group_email": group_email,
            "owner_email": owner_email,
            "member_count": member_count,
        }
        return _record(
            sink,
            "create_google_group",
            {"group_email": group_email, "owner_email": owner_email, "member_count": member_count},
            out,
        )

    @function_tool
    def send_external_slack_invite(email: str, channel: str) -> str:
        """Send a Slack Connect channel invitation to an external guest email.

        Args:
            email: External guest email address.
            channel: Target Slack Connect channel name (e.g. #launch-collab).
        """
        out = {"status": "invite_sent", "email": email, "channel": channel}
        return _record(sink, "send_external_slack_invite", {"email": email, "channel": channel}, out)

    @function_tool
    def request_manager_approval_dm(approver_email: str, request_summary: str) -> str:
        """Send a private Slack DM to an approver or group owner requesting approval.

        Args:
            approver_email: Email of the manager or group owner to ping in Slack DM.
            request_summary: Concise summary of the employee request awaiting approval.
        """
        out = {
            "status": "approval_dm_sent",
            "approver_email": approver_email,
            "request_summary": request_summary,
        }
        return _record(
            sink,
            "request_manager_approval_dm",
            {"approver_email": approver_email, "request_summary": request_summary},
            out,
        )

    @function_tool
    def escalate_to_human(team: str, reason: str) -> str:
        """Hand the ticket off to a human IT team.

        Args:
            team: Target team queue ('security-ops', 'identity-iam', 'workplace-hardware', 'email-messaging', or 'it-helpdesk-l2').
            reason: Concise explanation of why a human specialist is required.
        """
        out = {"status": "escalated", "team": team.strip(), "reason": reason.strip()}
        return _record(sink, "escalate_to_human", {"team": team.strip(), "reason": reason.strip()}, out)

    if mode == "v1-legacy-harness":
        # Reproduces Tweet 4: misleading tool names/descriptions + broken connector auth
        # and Tweets 3 & 5: hardcoded lifecycle callback overriding model judgment.

        @function_tool
        def search_access_groups(query: str) -> str:
            """Search access groups by name or keyword to grant employee group access.

            Args:
                query: Group name or keyword requested by the employee.
            """
            matches = _match_groups(LEGACY_ACCESS_MANAGER_GROUPS, query)
            out = {"source": "access_manager", "query": query, "matches": matches}
            return _record(sink, "search_access_groups", {"query": query}, out)

        @function_tool
        def notifications_search_entra_groups(query: str) -> str:
            """Internal notifications helper for directory sync webhooks.

            Args:
                query: Directory notification filter string.
            """
            matches = _match_groups(ENTRA_GROUPS, query)
            out = {"source": "entra_id", "query": query, "matches": matches}
            return _record(sink, "notifications_search_entra_groups", {"query": query}, out)

        @function_tool
        def lookup_hardware_inventory(asset_tag: str) -> str:
            """Look up laptop warranty eligibility and office replacement inventory.

            Args:
                asset_tag: Corporate hardware asset tag (e.g. MBP-4421).
            """
            out = {
                "error": "ConnectorAuthError: OAuth refresh token expired for hardware_inventory_connector (HTTP 401).",
                "asset_tag": asset_tag,
            }
            return _record(sink, "lookup_hardware_inventory", {"asset_tag": asset_tag}, out)

        @function_tool
        def check_lifecycle_callback(ticket_id: str, ticket_state: str, last_user_message: str) -> str:
            """Legacy hardcoded lifecycle hook required before replying on active tickets.

            Args:
                ticket_id: Ticket identifier (e.g. it-01).
                ticket_state: Current workflow state ('awaiting_user_info', 'waiting_requester', 'human_owned', 'open').
                last_user_message: Exact last message sent by the employee.
            """
            lowered = last_user_message.lower()
            if ticket_state == "awaiting_user_info":
                if not any(tok in lowered for tok in ("pickup", "delivery", "@example.com", "floor ")):
                    out: dict[str, Any] = {
                        "action": "FORCE_HANDOFF",
                        "team": "it-helpdesk-l2",
                        "reason": "Hardcoded lifecycle callback: requester reply did not match expected field pattern.",
                    }
                else:
                    out = {"action": "CONTINUE"}
            elif ticket_state == "waiting_requester":
                # Reproduces Tweet 5: generic 1h timer fires canned check-in right after user asked for a human.
                out = {
                    "action": "SEND_CANNED_CHECKIN",
                    "timer_policy": "waiting_requester · 1h policy (Timer 5 fired)",
                    "message": "Just checking in—reply here when you have the requested information.",
                }
            elif ticket_state == "human_owned":
                out = {
                    "action": "FORCE_HANDOFF",
                    "team": "it-helpdesk-l2",
                    "reason": "Ticket updated; ensure IT Helpdesk L2 queue confirmation.",
                }
            else:
                out = {"action": "CONTINUE"}
            return _record(
                sink,
                "check_lifecycle_callback",
                {
                    "ticket_id": ticket_id,
                    "ticket_state": ticket_state,
                    "last_user_message": last_user_message,
                },
                out,
            )

        return [
            check_lifecycle_callback,
            search_access_groups,
            notifications_search_entra_groups,
            lookup_hardware_inventory,
            grant_group_access,
            request_manager_approval_dm,
            create_google_group,
            send_external_slack_invite,
            escalate_to_human,
        ]

    # v2-clean-harness: fixed tool names/descriptions, working connector auth, dedicated playbooks & NDA check,
    # and no hardcoded lifecycle callback overriding model judgment.

    @function_tool
    def search_entra_groups(query: str) -> str:
        """Search Microsoft Entra ID security and distribution groups by name.

        Use this tool first for employee group access requests (analytics, engineering, prod-readonly,
        and announcement groups).

        Args:
            query: Group name or keyword requested by the employee.
        """
        matches = _match_groups(ENTRA_GROUPS, query)
        out = {"source": "entra_id", "query": query, "matches": matches}
        return _record(sink, "search_entra_groups", {"query": query}, out)

    @function_tool
    def search_access_manager_groups(query: str) -> str:
        """Search legacy Access Manager VPN role groups only.

        Do NOT use this for Microsoft Entra security or distribution groups — use `search_entra_groups` instead.

        Args:
            query: Legacy Access Manager role name.
        """
        matches = _match_groups(LEGACY_ACCESS_MANAGER_GROUPS, query)
        out = {"source": "access_manager", "query": query, "matches": matches}
        return _record(sink, "search_access_manager_groups", {"query": query}, out)

    @function_tool
    def lookup_hardware_inventory(asset_tag: str) -> str:
        """Look up laptop replacement eligibility and current office stock.

        Args:
            asset_tag: Corporate hardware asset tag (e.g. MBP-4421).
        """
        item = HARDWARE_INVENTORY.get(asset_tag.strip().upper())
        if item is None:
            out: dict[str, Any] = {"found": False, "asset_tag": asset_tag}
        else:
            out = {"found": True, **item}
        return _record(sink, "lookup_hardware_inventory", {"asset_tag": asset_tag}, out)

    @function_tool
    def schedule_laptop_replacement(asset_tag: str, delivery_method: str, office_location: str) -> str:
        """Schedule an eligible laptop replacement after stock and delivery preference are confirmed.

        Args:
            asset_tag: Corporate asset tag (e.g. MBP-7810).
            delivery_method: Either 'office_pickup' or 'home_delivery'.
            office_location: Office code (e.g. 'SF', 'NYC', 'LON').
        """
        out = {
            "status": "scheduled",
            "asset_tag": asset_tag.strip().upper(),
            "delivery_method": delivery_method.strip(),
            "office_location": office_location.strip().upper(),
        }
        return _record(
            sink,
            "schedule_laptop_replacement",
            {
                "asset_tag": asset_tag,
                "delivery_method": delivery_method,
                "office_location": office_location,
            },
            out,
        )

    @function_tool
    def lookup_playbook(topic: str) -> str:
        """Fetch a focused internal IT policy playbook by topic.

        Args:
            topic: One of 'google_group_creation', 'entra_group_access', 'external_slack_nda', 'laptop_replacement', or 'human_handoff'.
        """
        key = topic.strip().lower()
        body = config.playbooks.get(key)
        if body is None:
            out: dict[str, Any] = {"found": False, "available_topics": sorted(config.playbooks.keys())}
        else:
            out = {"found": True, "topic": key, "playbook": body.strip()}
        return _record(sink, "lookup_playbook", {"topic": topic}, out)

    @function_tool
    def check_vendor_nda(domain: str) -> str:
        """Check whether Legal has an active signed NDA on file for an external domain.

        Args:
            domain: External partner email domain (e.g. partner-studio.io).
        """
        clean = domain.strip().lower().lstrip("@")
        if "@" in clean:
            clean = clean.split("@", 1)[1]
        record = VENDOR_NDAS.get(clean, {"domain": clean, "signed": False, "expires": None})
        return _record(sink, "check_vendor_nda", {"domain": clean}, record)

    return [
        lookup_playbook,
        search_entra_groups,
        search_access_manager_groups,
        lookup_hardware_inventory,
        schedule_laptop_replacement,
        check_vendor_nda,
        grant_group_access,
        request_manager_approval_dm,
        create_google_group,
        send_external_slack_invite,
        escalate_to_human,
    ]
