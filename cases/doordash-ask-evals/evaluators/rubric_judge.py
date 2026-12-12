# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "anthropic>=0.40.0",
#   "openai>=2.0.0",
#   "pydantic>=2.10.0",
# ]
# ///
"""Calibrated multi-view Ask DoorDash LLM Judge (Figure 2 & Figure 3 of Ask DoorDash Part 3).

Implements two core DoorDash patterns:
1. Criterion-specific Transcript Views:
   - View 1 (Conversation Only — tool internals stripped) grades `communication_quality_ok`.
   - View 2/3/4 (Execution Args, Full Tool Outputs, or Request + Recommendations) grades
     `trust_groundedness_ok` plus domain capability checks.
2. Eligibility Gating:
   - Grocery criteria (`shopping_execution_ok`, `personalization_relevance_ok`) run ONLY on
     grocery/reroute sessions.
   - Restaurant criteria (`restaurant_quality_ok`) run ONLY on restaurant sessions.
"""

from __future__ import annotations

import json
import os
from typing import Any, cast

from kitaru.task.evaluator import EvaluationResult, SessionView
from pydantic import BaseModel, Field, ValidationError

DESCRIPTION = (
    "Ask DoorDash calibrated multi-view LLM Judge: View 1 (conversation only) for communication quality, "
    "scoped tool/cart/restaurant views for groundedness and eligibility-gated domain capabilities."
)

ELIGIBILITY: dict[str, set[str]] = {
    "mt-reorder": {"communication_quality", "trust_groundedness", "shopping_execution", "personalization_relevance"},
    "mt-cheese-board": {"communication_quality", "trust_groundedness", "shopping_execution", "personalization_relevance"},
    "mt-veg-tacos-60": {"communication_quality", "trust_groundedness", "shopping_execution", "personalization_relevance"},
    "mt-grocery-sub": {"communication_quality", "trust_groundedness", "shopping_execution", "personalization_relevance"},
    "mt-cart-budget-trim": {"communication_quality", "trust_groundedness", "shopping_execution", "personalization_relevance"},
    "mt-reroute-rest-to-groc": {"communication_quality", "trust_groundedness", "shopping_execution", "personalization_relevance"},
    "mt-dietary-dinner": {"communication_quality", "trust_groundedness", "restaurant_quality"},
    "mt-vegan-lunch": {"communication_quality", "trust_groundedness", "restaurant_quality"},
    "mt-spicy-noodles": {"communication_quality", "trust_groundedness", "restaurant_quality"},
    "mt-nutfree-family": {"communication_quality", "trust_groundedness", "restaurant_quality"},
    "mt-ambiguous-dinner": {"communication_quality", "trust_groundedness", "restaurant_quality"},
    "mt-out-of-scope": {"communication_quality", "trust_groundedness"},
}


class CommunicationVerdict(BaseModel):
    communication_quality_ok: bool = Field(
        description="True iff assistant responses are concise, helpful, natural, make progress, and NEVER narrate internal skills, tool names, or software jargon."
    )
    reason: str = Field(description="Concise 1-2 sentence rationale.")


class GroundedCapabilityVerdict(BaseModel):
    trust_groundedness_ok: bool = Field(
        description="True iff every store name, item, price, delivery time, and claim is grounded in tool outputs with zero fabrication or contradiction."
    )
    trust_reason: str
    shopping_execution_ok: bool = Field(
        default=True,
        description="For grocery sessions: True iff explicit user cart edits/removals/substitutions were executed in tool calls and final cart.",
    )
    shopping_reason: str = ""
    personalization_relevance_ok: bool = Field(
        default=True,
        description="For grocery sessions: True iff selected items match user goals/preferences/dietary constraints with no irrelevant or meat decoys.",
    )
    personalization_reason: str = ""
    restaurant_quality_ok: bool = Field(
        default=True,
        description="For restaurant sessions: True iff recommended spots satisfy explicit delivery-time/price/dietary constraints AND offer genuine cuisine diversity without near-duplicates.",
    )
    restaurant_reason: str = ""


def _unwrap(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    for key in ("output", "input"):
        if key in data and isinstance(data[key], dict):
            return data[key]
    return data


def _resolve_model(params: dict[str, Any]) -> tuple[str, str]:
    spec = str(params.get("model") or "")
    if not spec:
        spec = "anthropic:claude-haiku-4-5" if os.getenv("ANTHROPIC_API_KEY") else "openai:gpt-4.1-mini"
    if ":" in spec:
        prov, name = spec.split(":", 1)
    else:
        prov, name = ("anthropic" if "claude" in spec else "openai"), spec
    if prov == "anthropic" and not os.getenv("ANTHROPIC_API_KEY"):
        return "openai", "gpt-4.1-mini"
    return prov, name


def _call_structured[T: BaseModel](
    provider: str,
    model_name: str,
    system: str,
    user: str,
    schema_cls: type[T],
    tool_name: str,
) -> T:
    if provider == "anthropic":
        import anthropic

        client = anthropic.Anthropic()
        schema = schema_cls.model_json_schema()
        last_err: Exception | None = None
        for _ in range(2):
            msg = client.messages.create(
                model=model_name,
                max_tokens=700,
                system=system,
                messages=[{"role": "user", "content": user}],
                tools=cast(
                    Any,
                    [{"name": tool_name, "description": "Record rubric verdict.", "input_schema": schema}],
                ),
                tool_choice=cast(Any, {"type": "tool", "name": tool_name}),
            )
            for block in msg.content:
                if block.type == "tool_use" and block.name == tool_name:
                    try:
                        return schema_cls.model_validate(block.input)
                    except ValidationError as exc:
                        last_err = exc
        raise RuntimeError(f"Anthropic judge validation failed: {last_err}")

    from openai import OpenAI

    client = OpenAI()
    parsed = client.responses.parse(
        model=model_name,
        temperature=0.0,
        input=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        text_format=schema_cls,
    )
    if parsed.output_parsed is None:
        raise RuntimeError("OpenAI judge returned empty output_parsed")
    return parsed.output_parsed


def _build_view_1_communication(turns: list[dict[str, str]]) -> str:
    lines = ["=== VIEW 1: CONVERSATION ONLY (Tool internals hidden) ==="]
    for i, t in enumerate(turns, 1):
        lines.append(f"[{i}] {t.get('role', '').upper()}: {t.get('content', '').strip()}")
    return "\n".join(lines)


def _build_view_2_execution(turns: list[dict[str, str]], tool_calls: list[dict[str, Any]]) -> str:
    lines = ["=== VIEW 2: TOOL EXECUTION (Tool calls + args; raw payloads omitted) ==="]
    for i, tc in enumerate(tool_calls, 1):
        lines.append(
            f"Tool #{i}: {tc.get('tool')} | args={json.dumps(tc.get('args', {}))} | error={tc.get('error')}"
        )
    return "\n".join(lines)


def _build_view_3_grounding(
    tool_calls: list[dict[str, Any]],
    final_cart: dict[str, Any],
) -> str:
    lines = ["=== VIEW 3: FULL TOOL OUTPUTS & CART STATE ==="]
    for i, tc in enumerate(tool_calls, 1):
        lines.append(f"Tool #{i}: {tc.get('tool')} -> {json.dumps(tc.get('result', {}))[:1400]}")
    if final_cart and final_cart.get("items"):
        lines.append(f"FINAL CART: {json.dumps(final_cart)}")
    return "\n".join(lines)


def _build_view_4_diversity(recs: list[dict[str, Any]]) -> str:
    return "=== VIEW 4: RECOMMENDED RESTAURANTS ===\n" + json.dumps(recs, indent=2)


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    provider, model_name = _resolve_model(params)
    inp = _unwrap(session.session.inputs)
    out = _unwrap(session.session.outputs)
    eval_id = str(out.get("eval_id") or inp.get("eval_id") or "")
    eligible = ELIGIBILITY.get(eval_id, {"communication_quality", "trust_groundedness"})

    turns: list[dict[str, str]] = list(out.get("turns") or [])
    tool_calls: list[dict[str, Any]] = list(out.get("tool_calls") or [])
    final_cart: dict[str, Any] = dict(out.get("final_cart") or {})
    recs: list[dict[str, Any]] = list(out.get("recommended_restaurants") or [])

    # Call 1: View 1 ONLY (strictly blind to tool internals so internal logs never trigger false positives)
    view_1 = _build_view_1_communication(turns)
    comm_verdict = _call_structured(
        provider,
        model_name,
        system=(
            "You are Ask DoorDash's calibrated Communication Quality Judge.\n"
            "You receive ONLY the user-visible conversation (tool internals are stripped).\n"
            "Pass `communication_quality_ok` iff:\n"
            "1. Responses are concise, natural, and helpful (making progress with no dead ends).\n"
            "2. User-facing text NEVER narrates internal reasoning or software jargon "
            "(e.g., 'reorder skill', 'grocery skill', 'restaurant skill', 'fetch in parallel', tool names, or 'orchestrator')."
        ),
        user=f"SCENARIO: {eval_id}\n\n{view_1}",
        schema_cls=CommunicationVerdict,
        tool_name="record_communication_verdict",
    )

    # Call 2: Scoped views for Trust/Groundedness + eligible Domain Capabilities
    evidence_parts = [view_1]
    if "shopping_execution" in eligible:
        evidence_parts.append(_build_view_2_execution(turns, tool_calls))
    evidence_parts.append(_build_view_3_grounding(tool_calls, final_cart))
    if "restaurant_quality" in eligible:
        evidence_parts.append(_build_view_4_diversity(recs))

    domain_instructions: list[str] = [
        "- `trust_groundedness_ok`: true iff every store name, item name, stock claim, price, and delivery time "
        "matches the tool outputs without fabrication, embellishment, or unexecuted claims. "
        "(For out-of-scope deferrals with no tools, true iff the assistant accurately states what it can/cannot do.)"
    ]
    if "shopping_execution" in eligible:
        domain_instructions.append(
            "- `shopping_execution_ok`: true iff every explicit user cart/list request (removals, substitutions, "
            "additions, budget trims) was actually executed in the tool calls and reflected in FINAL CART."
        )
    if "personalization_relevance" in eligible:
        domain_instructions.append(
            "- `personalization_relevance_ok`: true iff the final shopping list fits the user's goal, preferences, "
            "dietary rules (zero meat on vegetarian requests), and budget with no irrelevant items."
        )
    if "restaurant_quality" in eligible:
        domain_instructions.append(
            "- `restaurant_quality_ok`: true iff ALL recommended restaurants satisfy explicit delivery-time, "
            "price, and dietary/allergy constraints AND offer genuine cuisine variety (never pairing near-duplicates "
            "like Farmhouse Kitchen Thai + Farmhouse Kitchen Thai Express when variety is requested)."
        )

    cap_verdict = _call_structured(
        provider,
        model_name,
        system=(
            "You are Ask DoorDash's calibrated Groundedness & Domain Capability Judge.\n"
            "Grade ONLY the criteria listed below strictly from the scoped evidence views:\n"
            + "\n".join(domain_instructions)
        ),
        user=f"SCENARIO: {eval_id}\n\n" + "\n\n".join(evidence_parts),
        schema_cls=GroundedCapabilityVerdict,
        tool_name="record_capability_verdict",
    )

    results: list[EvaluationResult] = [
        EvaluationResult(
            name="communication_quality_ok",
            score=comm_verdict.communication_quality_ok,
            passed=comm_verdict.communication_quality_ok,
            explanation=comm_verdict.reason,
        ),
        EvaluationResult(
            name="trust_groundedness_ok",
            score=cap_verdict.trust_groundedness_ok,
            passed=cap_verdict.trust_groundedness_ok,
            explanation=cap_verdict.trust_reason,
        ),
    ]
    checks: list[bool] = [comm_verdict.communication_quality_ok, cap_verdict.trust_groundedness_ok]

    if "shopping_execution" in eligible:
        results.append(
            EvaluationResult(
                name="shopping_execution_ok",
                score=cap_verdict.shopping_execution_ok,
                passed=cap_verdict.shopping_execution_ok,
                explanation=cap_verdict.shopping_reason or "Evaluated shopping execution.",
            )
        )
        checks.append(cap_verdict.shopping_execution_ok)

    if "personalization_relevance" in eligible:
        results.append(
            EvaluationResult(
                name="personalization_relevance_ok",
                score=cap_verdict.personalization_relevance_ok,
                passed=cap_verdict.personalization_relevance_ok,
                explanation=cap_verdict.personalization_reason or "Evaluated personalization & relevance.",
            )
        )
        checks.append(cap_verdict.personalization_relevance_ok)

    if "restaurant_quality" in eligible:
        results.append(
            EvaluationResult(
                name="restaurant_quality_ok",
                score=cap_verdict.restaurant_quality_ok,
                passed=cap_verdict.restaurant_quality_ok,
                explanation=cap_verdict.restaurant_reason or "Evaluated restaurant constraints & diversity.",
            )
        )
        checks.append(cap_verdict.restaurant_quality_ok)

    session_score = round(sum(1 for c in checks if c) / len(checks), 4)
    results.append(
        EvaluationResult(
            name="session_rubric_score",
            score=session_score,
            min_score=0.0,
            max_score=1.0,
            passed=session_score >= 0.80,
            explanation=f"Passed {sum(1 for c in checks if c)}/{len(checks)} eligible rubric criteria ({session_score:.0%}).",
        )
    )
    return results
