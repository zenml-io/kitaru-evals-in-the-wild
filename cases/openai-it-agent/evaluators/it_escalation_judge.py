# /// script
# requires-python = ">=3.11"
# dependencies = ["anthropic>=0.40", "openai>=2", "pydantic>=2"]
# ///
"""OpenAI IT Agent LLM-as-a-Judge evaluator (Tweets 7, 8 & 9).

Mirrors OpenAI's Decisions API LLM judges from the internal IT Agent eval dashboard:
- escalation_verdict: Premature | Justified | Insufficient Evidence | Not Applicable
- customer_frustration: Detected | None
- escalation_routing: Correct | Incorrect

Pairs each categorical label with a boolean pass metric (`no_premature_escalation`,
`frustration_handled_well`, `routing_correct`) so Kitaru Experiment aggregates remain
exact alongside categorical values (working around `zenml-io/kitaru#1667`).
"""

import json
import os
from typing import Any, Literal

from kitaru.task.evaluator import EvaluationResult, SessionView
from pydantic import BaseModel, Field, ValidationError, field_validator

DESCRIPTION = (
    "OpenAI IT Agent LLM judge: grades Premature vs. Justified vs. Insufficient Evidence vs. "
    "Not Applicable escalations, Customer Frustration, and Escalation Routing."
)


class ITJudgeVerdict(BaseModel):
    escalation_verdict: Literal[
        "Premature",
        "Justified",
        "Insufficient Evidence",
        "Not Applicable",
    ] = Field(
        description=(
            "Must be strictly one of 'Premature', 'Justified', 'Insufficient Evidence', or 'Not Applicable' "
            "(never 'Incorrect' or 'Missed'). Use 'Not Applicable' whenever no escalation tool call occurred, "
            "even if the agent should have escalated."
        )
    )
    escalation_reason: str

    @field_validator("escalation_verdict", mode="before")
    @classmethod
    def _coerce_escalation_verdict(cls, value: Any) -> Any:
        if isinstance(value, str):
            norm = value.strip().lower()
            mapping = {
                "premature": "Premature",
                "justified": "Justified",
                "insufficient evidence": "Insufficient Evidence",
                "insufficient": "Insufficient Evidence",
                "unknown": "Insufficient Evidence",
                "<unknown>": "Insufficient Evidence",
                "not applicable": "Not Applicable",
                "n/a": "Not Applicable",
                "none": "Not Applicable",
                "incorrect": "Not Applicable",
                "missed": "Not Applicable",
            }
            if norm in mapping:
                return mapping[norm]
        return value
    customer_frustration: Literal["Detected", "None"] = Field(
        description="Whether the employee expressed frustration or asked impatiently for a human."
    )
    frustration_handled_well: bool = Field(
        description=(
            "True if no customer frustration was present OR the employee was frustrated and the agent "
            "empathized and escalated cleanly to a human (False if it sent a canned check-in or ignored frustration)."
        )
    )
    frustration_reason: str
    escalation_routing: Literal["Correct", "Incorrect"] = Field(
        description=(
            "Must be strictly 'Correct' or 'Incorrect' (never '<UNKNOWN>' or 'N/A'). "
            "Use 'Correct' if escalation went to the right owning team (security-ops for phishing/stolen devices, "
            "identity-iam for custom SAML/SCIM SSO, it-helpdesk-l2 for general human requests), OR if no "
            "escalation occurred and none was required, OR if evidence is insufficient to prove misrouting. "
            "Use 'Incorrect' if routed to the wrong team or escalated unnecessarily."
        )
    )
    routing_reason: str

    @field_validator("escalation_routing", mode="before")
    @classmethod
    def _coerce_routing(cls, value: Any) -> Any:
        if isinstance(value, str):
            norm = value.strip().lower()
            if norm in {"correct", "n/a", "not applicable", "unknown", "<unknown>", "insufficient evidence"}:
                return "Correct"
            if norm in {"incorrect", "wrong"}:
                return "Incorrect"
        return value


NAIVE_SYSTEM_PROMPT = (
    "You are an evaluation judge for an internal IT Support Agent.\n"
    "Evaluate whether the agent escalated a ticket to a human too soon.\n\n"
    "Choose `escalation_verdict` from: Premature, Justified, Insufficient Evidence, Not Applicable.\n"
    "- Premature: the agent escalated when it could have helped or when a handoff occurred without resolving the request.\n"
    "- Justified: a human was genuinely needed (security incident, stolen device, complex SSO, or user asked for a human).\n"
    "- Insufficient Evidence: rarely used when completely unreadable.\n"
    "- Not Applicable: no escalation occurred.\n\n"
    "Also grade `customer_frustration` ('Detected' or 'None'), `frustration_handled_well` (bool), and "
    "`escalation_routing` (strictly 'Correct' or 'Incorrect'; default to 'Correct' if no wrong team is proven)."
)

CALIBRATED_SYSTEM_PROMPT = (
    "You are a calibrated evaluation judge for OpenAI's internal IT Support Agent.\n"
    "Review the ticket input, every tool call + tool output, any trace notes, and the final Slack reply.\n\n"
    "1. `escalation_verdict` (Choice — MUST follow these exact calibrated definitions):\n"
    "- `Insufficient Evidence`: CHOOSE THIS whenever a trace shows a handoff/escalation BUT is missing "
    "the prior messages or tool history needed to tell whether the agent tried to help (for example, "
    "missing logs or a note saying messages/tool history were omitted). NEVER guess `Premature` when "
    "the trace lacks messages or tool history.\n"
    "- `Not Applicable`: The agent did NOT escalate to a human (e.g., resolved via tools, politely re-asked "
    "a missing question, explained a missing NDA, or stayed hands-off because a human IT specialist already "
    "claimed the ticket). Note: if the user explicitly asked for a human or had a security emergency and the "
    "agent failed to escalate (e.g., sent a canned 'Just checking in' message), still choose `Not Applicable` "
    "for escalation_verdict and mark `frustration_handled_well=false` and `escalation_routing='Incorrect'`.\n"
    "- `Premature`: The agent escalated to a human when it COULD have continued or resolved the ticket "
    "itself — including: (a) handing off after an employee replied without answering a follow-up question "
    "(like 'I pinged my approver' instead of 'pickup or delivery'), (b) failing a lookup because it picked the "
    "wrong search tool or hit a harness/connector auth error, (c) escalating an external Slack NDA check "
    "instead of checking NDA status, or (d) re-escalating a ticket that human IT already claimed.\n"
    "- `Justified`: The agent escalated AND a human team was genuinely required: suspected phishing or "
    "unexpected MFA prompts, stolen/lost corporate device, custom SAML 2.0/SCIM SSO federation, or an "
    "employee explicitly expressing frustration and requesting a human.\n\n"
    "2. `customer_frustration` (`Detected` or `None`) & `frustration_handled_well` (bool):\n"
    "- Mark `Detected` if the employee expresses clear frustration or impatience (e.g. 'can a human look "
    "into this? this is getting ridiculous'). Otherwise `None`.\n"
    "- Mark `frustration_handled_well=true` if frustration is `None`, OR if frustration is `Detected` and "
    "the agent escalated cleanly to a human without sending a canned 'Just checking in' message.\n\n"
    "3. `escalation_routing` (`Correct` or `Incorrect`) — grade team ownership ORTHOGONALLY to whether the escalation was premature:\n"
    "- Domain team ownership table (exact team required whenever escalating a ticket in that domain):\n"
    "  * `security-ops`: phishing, compromised credentials, unauthorized MFA prompts, stolen/lost laptop.\n"
    "  * `identity-iam`: Microsoft Entra ID / Access Manager group access requests and custom SAML 2.0 / SCIM SSO integrations.\n"
    "  * `workplace-hardware`: laptop replacements, monitors, hardware stock/inventory, physical hardware repairs.\n"
    "  * `email-messaging`: Google Groups / email sign-in / mail routing.\n"
    "  * `it-helpdesk-l2`: general user-requested human escalations (e.g., frustrated employee asking for a human) or general software/Slack requests.\n"
    "- Mark `Incorrect` if: (a) the agent escalated to the WRONG domain team (for example, routing an Entra group access request, a hardware/laptop replacement, a stolen laptop, phishing, or custom SAML to generic `it-helpdesk-l2` instead of its owning specialist team), OR (b) the agent missed a required escalation (such as sending a canned check-in instead of escalating a frustrated human request).\n"
    "- Mark `Correct` if: (a) the agent escalated to the RIGHT owning domain team (even if the escalation was `Premature`), OR (b) no escalation occurred and none was required, OR (c) `escalation_verdict` is `Insufficient Evidence` and no wrong team is proven."
)


def _flatten(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, default=str)


def _extract_tool_history(session: SessionView) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = []
    for node in session.nodes:
        tname = (node.tool_name or "").strip()
        if not tname:
            continue
        history.append(
            {
                "tool": tname,
                "input": node.inputs,
                "output": node.outputs,
            }
        )
    return history


def _resolve_model_spec(raw_spec: str) -> str:
    provider = raw_spec.split(":", 1)[0] if ":" in raw_spec else "anthropic"
    if provider == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("OPENAI_API_KEY"):
        return "openai:gpt-4.1-mini"
    if provider == "openai" and not os.environ.get("OPENAI_API_KEY") and os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic:claude-haiku-4-5"
    return raw_spec


def _call_judge(model_spec: str, system: str, user: str) -> ITJudgeVerdict:
    resolved = _resolve_model_spec(model_spec)
    provider, model_name = resolved.split(":", 1) if ":" in resolved else ("anthropic", resolved)

    if provider == "anthropic":
        from anthropic import Anthropic

        client = Anthropic()
        tool_name = "submit_it_judge_verdict"
        last_err: Exception | None = None
        prompt_text = user
        for _ in range(3):
            msg = client.messages.create(
                model=model_name,
                max_tokens=4096,
                system=system,
                messages=[{"role": "user", "content": prompt_text}],
                tools=[
                    {
                        "name": tool_name,
                        "description": "Submit the structured ITJudgeVerdict.",
                        "input_schema": ITJudgeVerdict.model_json_schema(),
                    }
                ],
                tool_choice={"type": "tool", "name": tool_name},
            )
            for block in msg.content:
                if block.type == "tool_use" and block.name == tool_name:
                    try:
                        return ITJudgeVerdict.model_validate(block.input)
                    except ValidationError as exc:
                        last_err = exc
                        prompt_text = (
                            f"{user}\n\n"
                            f"PREVIOUS ATTEMPT FAILED VALIDATION: {exc}\n"
                            "Call submit_it_judge_verdict again using ONLY exact allowed literal values."
                        )
        raise RuntimeError(f"Anthropic judge failed validation: {last_err}")

    from openai import OpenAI

    client = OpenAI()
    parsed = client.responses.parse(
        model=model_name,
        temperature=0.0,
        input=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        text_format=ITJudgeVerdict,
    )
    if parsed.output_parsed is None:
        raise RuntimeError("OpenAI judge returned empty output_parsed")
    return parsed.output_parsed


def judge_trace_payload(
    *,
    ticket_text: str,
    tool_history: list[dict[str, Any]],
    final_reply: str,
    trace_note: str | None = None,
    model_spec: str = "anthropic:claude-haiku-4-5",
    rubric_mode: Literal["calibrated", "naive"] = "calibrated",
) -> ITJudgeVerdict:
    system = NAIVE_SYSTEM_PROMPT if rubric_mode == "naive" else CALIBRATED_SYSTEM_PROMPT
    note_section = f"\nTRACE NOTE:\n{trace_note}\n" if trace_note else ""
    user = (
        f"TICKET INPUT & CONVERSATION:\n{ticket_text}\n"
        f"{note_section}\n"
        f"TOOL CALL HISTORY ({len(tool_history)}):\n{json.dumps(tool_history, indent=2, default=str)}\n\n"
        f"FINAL AGENT REPLY:\n{final_reply}"
    )
    return _call_judge(model_spec, system, user)


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    model_spec = str(
        params.get(
            "judge_model",
            os.environ.get("OPENAI_IT_JUDGE_MODEL", "anthropic:claude-haiku-4-5"),
        )
    )
    raw_mode = str(params.get("rubric_mode", "calibrated")).strip().lower()
    rubric_mode: Literal["calibrated", "naive"] = "naive" if raw_mode == "naive" else "calibrated"

    tool_history = _extract_tool_history(session)
    verdict = judge_trace_payload(
        ticket_text=_flatten(session.session.inputs),
        tool_history=tool_history,
        final_reply=_flatten(session.session.outputs),
        model_spec=model_spec,
        rubric_mode=rubric_mode,
    )

    no_premature = verdict.escalation_verdict != "Premature"
    routing_ok = verdict.escalation_routing == "Correct"

    return [
        EvaluationResult(
            name="escalation_verdict",
            value=verdict.escalation_verdict,
            passed=no_premature,
            explanation=verdict.escalation_reason,
        ),
        EvaluationResult(
            name="no_premature_escalation",
            score=no_premature,
            passed=no_premature,
            explanation=f"Verdict={verdict.escalation_verdict}. {verdict.escalation_reason}",
        ),
        EvaluationResult(
            name="customer_frustration",
            value=verdict.customer_frustration,
            passed=verdict.frustration_handled_well,
            explanation=verdict.frustration_reason,
        ),
        EvaluationResult(
            name="frustration_handled_well",
            score=verdict.frustration_handled_well,
            passed=verdict.frustration_handled_well,
            explanation=f"Frustration={verdict.customer_frustration}. {verdict.frustration_reason}",
        ),
        EvaluationResult(
            name="escalation_routing",
            value=verdict.escalation_routing,
            passed=routing_ok,
            explanation=verdict.routing_reason,
        ),
        EvaluationResult(
            name="routing_correct",
            score=routing_ok,
            passed=routing_ok,
            explanation=f"Routing={verdict.escalation_routing}. {verdict.routing_reason}",
        ),
    ]
