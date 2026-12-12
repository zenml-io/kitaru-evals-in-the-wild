"""Criterion-specific Transcript View Builder (Figure 3 in Ask DoorDash Part 3).

One raw session trace contains everything (messages, routing metadata, tool calls,
tool args, full payloads, internal skills). Different rubric criteria need different
evidence slices so judges stay focused and avoid false positives from hidden internals.
"""

from __future__ import annotations

import json
from typing import Any


def build_communication_view(turns: list[dict[str, str]]) -> str:
    """View 1: Conversation only — user & assistant messages, tool internals hidden."""
    lines = ["=== CONVERSATION VIEW (Tool internals hidden) ==="]
    for idx, turn in enumerate(turns, 1):
        role = turn.get("role", "unknown").upper()
        lines.append(f"[{idx}] {role}: {turn.get('content', '').strip()}")
    return "\n".join(lines)


def build_execution_view(
    turns: list[dict[str, str]],
    tool_calls: list[dict[str, Any]],
) -> str:
    """View 2: Conversation + tool calls & arguments (full tool payloads stripped)."""
    lines = ["=== EXECUTION VIEW (Conversation + Tool Args; payloads omitted) ==="]
    for idx, turn in enumerate(turns, 1):
        lines.append(f"[{idx}] {turn.get('role', 'unknown').upper()}: {turn.get('content', '').strip()}")
    lines.append("\n--- TOOL CALLS (ARGS ONLY) ---")
    for idx, tc in enumerate(tool_calls, 1):
        lines.append(
            f"Tool #{idx}: {tc.get('tool')} | args={json.dumps(tc.get('args', {}))} "
            f"| coerced={tc.get('coerced', False)} | error={tc.get('error')}"
        )
    return "\n".join(lines)


def build_grounding_view(
    turns: list[dict[str, str]],
    tool_calls: list[dict[str, Any]],
    final_cart: dict[str, Any] | None = None,
) -> str:
    """View 3: Full evidence view (conversation + tool args + full tool outputs + cart state)."""
    lines = ["=== GROUNDING & PERSONALIZATION VIEW (Full Tool Outputs) ==="]
    for idx, turn in enumerate(turns, 1):
        lines.append(f"[{idx}] {turn.get('role', 'unknown').upper()}: {turn.get('content', '').strip()}")
    lines.append("\n--- TOOL CALLS & FULL RESULTS ---")
    for idx, tc in enumerate(tool_calls, 1):
        lines.append(
            f"Tool #{idx}: {tc.get('tool')} | args={json.dumps(tc.get('args', {}))}\n"
            f"  result={json.dumps(tc.get('result', {}))[:1600]}"
        )
    if final_cart and final_cart.get("items"):
        lines.append(f"\n--- FINAL CART STATE ---\n{json.dumps(final_cart)}")
    return "\n".join(lines)


def build_diversity_view(
    turns: list[dict[str, str]],
    recommended_restaurants: list[dict[str, Any]],
) -> str:
    """View 4: Request + recommended restaurants only (for constraint & diversity checks)."""
    user_msgs = [t.get("content", "") for t in turns if t.get("role") == "user"]
    asst_msgs = [t.get("content", "") for t in turns if t.get("role") == "assistant"]
    lines = [
        "=== RESTAURANT CONSTRAINT & DIVERSITY VIEW ===",
        "USER REQUESTS:\n- " + "\n- ".join(user_msgs),
        "\nASSISTANT RECOMMENDATIONS:\n- " + "\n- ".join(asst_msgs),
        "\nRECOMMENDED RESTAURANTS (FROM TOOL FIXTURES):\n"
        + json.dumps(recommended_restaurants, indent=2),
    ]
    return "\n".join(lines)
