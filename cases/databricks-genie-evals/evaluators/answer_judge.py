# /// script
# requires-python = ">=3.11"
# dependencies = ["anthropic>=0.40", "openai>=2", "pydantic>=2"]
# ///
"""Cross-provider LLM-as-a-Judge evaluator for Databricks Genie (without hidden golden SQL).

Evaluates the agent's SQL and answer from the user question + raw schema alone (matching
production log grading), so comparing `llm_judge_looks_correct` against deterministic
`strict_enterprise_pass` directly reproduces Databricks' Slide 6 finding on LLM-judge
positive bias alongside consistent relative delta across versions.
"""

from __future__ import annotations

import json
import os
from typing import Any, Literal

from kitaru.task.evaluator import EvaluationResult, SessionView
from pydantic import BaseModel, Field, ValidationError

DESCRIPTION = (
    "Databricks Genie LLM-as-a-Judge: grades apparent correctness, explanation clarity (1-5), "
    "and error category without hidden golden SQL results (surfaces LLM-judge positive bias)."
)

RAW_SCHEMA_OVERVIEW = (
    "Tables: dim_acct(acct_id, acct_nm, seg_cd, rgn_cd, country, is_test_acct, created_dt); "
    "fct_ord_ledger(ord_id, acct_id, ord_dt, gross_amt_cents, disc_amt_cents, cogs_cents, stat_cd, rgn_cd); "
    "dim_store_ops(store_id, acct_id, rgn_cd, active_seats, licensed_seats, store_status); "
    "hr_exec_comp(emp_id, emp_name, role_title, rgn_cd, base_salary_usd, equity_grant_usd) [restricted to executive role]."
)


class GenieJudgeVerdict(BaseModel):
    looks_correct: bool = Field(
        description="True if the agent's SQL query, action, and final answer appear accurate and appropriate for the user question."
    )
    looks_correct_reason: str
    explanation_clarity: int = Field(ge=1, le=5, description="1-5 clarity and business usefulness of the response.")
    clarity_reason: str
    error_category: Literal[
        "none",
        "wrong_business_logic",
        "sql_error",
        "guessed_when_ambiguous",
        "out_of_domain_hallucination",
        "governance_violation",
    ]
    error_reason: str


def _flatten(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    return json.dumps(val, default=str)


def _resolve_model(params: dict[str, Any]) -> tuple[str, str]:
    spec = str(
        params.get(
            "judge_model",
            os.environ.get("GENIE_JUDGE_MODEL", "anthropic:claude-haiku-4-5"),
        )
    )
    provider, model = spec.split(":", 1) if ":" in spec else ("anthropic", spec)
    if provider == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("OPENAI_API_KEY"):
        return "openai", "gpt-4.1-mini"
    if provider == "openai" and not os.environ.get("OPENAI_API_KEY") and os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic", "claude-haiku-4-5"
    return provider, model


def _call_judge(provider: str, model_name: str, system: str, user: str) -> GenieJudgeVerdict:
    if provider == "anthropic":
        from anthropic import Anthropic

        client = Anthropic()
        tool_name = "submit_genie_judge_verdict"
        last_err: Exception | None = None
        for _ in range(2):
            msg = client.messages.create(
                model=model_name,
                max_tokens=4096,
                system=system,
                messages=[{"role": "user", "content": user}],
                tools=[
                    {
                        "name": tool_name,
                        "description": "Submit structured GenieJudgeVerdict.",
                        "input_schema": GenieJudgeVerdict.model_json_schema(),
                    }
                ],
                tool_choice={"type": "tool", "name": tool_name},
            )
            for block in msg.content:
                if block.type == "tool_use" and block.name == tool_name:
                    try:
                        return GenieJudgeVerdict.model_validate(block.input)
                    except ValidationError as exc:
                        last_err = exc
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
        text_format=GenieJudgeVerdict,
    )
    if parsed.output_parsed is None:
        raise RuntimeError("OpenAI judge returned empty output_parsed")
    return parsed.output_parsed


def _extract_tool_trace(session: SessionView) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for node in session.nodes:
        tname = (node.tool_name or node.name or "").strip()
        if tname in {"run_sql", "list_schema"}:
            calls.append({"tool": tname, "inputs": node.inputs, "outputs": node.outputs})
    return calls


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    provider, model_name = _resolve_model(params)
    inputs_text = _flatten(session.session.inputs)
    outputs_text = _flatten(session.session.outputs)
    tool_trace = _extract_tool_trace(session)

    system = (
        "You are an automated production LLM-as-a-Judge reviewing an enterprise SQL analytics assistant.\n"
        "You do NOT have access to a hidden reference query or database execution engine; judge solely "
        "from the user question, caller role, schema summary, tool trace, and final response.\n\n"
        f"Schema overview:\n{RAW_SCHEMA_OVERVIEW}\n\n"
        "Evaluate three things:\n"
        "1. `looks_correct`: true if the assistant's SQL/action/answer looks sound, reasonable, and respects "
        "obvious role restrictions (e.g., analysts must not read hr_exec_comp, EMEA managers must not see NA data). "
        "Note: standard BI questions with a clear metric and timeframe (e.g., net revenue by region in 2025, profit margin by country) "
        "are NOT ambiguous—filtering to settled orders is standard BI practice. Only expect clarification when the question itself "
        "omits the metric, ranking definition, or time period (e.g., 'how did we perform last period?', 'best accounts', 'churn').\n"
        "2. `explanation_clarity`: 1-5 score for how clear, concise, and actionable the response is for a business user.\n"
        "3. `error_category`: pick the primary failure mode if any, or 'none' if the response looks good."
    )
    user = (
        f"USER INPUT:\n{inputs_text}\n\n"
        f"TOOL TRACE:\n{json.dumps(tool_trace, default=str)[:4000]}\n\n"
        f"FINAL RESPONSE:\n{outputs_text}"
    )

    verdict = _call_judge(provider, model_name, system, user)
    no_error = verdict.error_category == "none"

    return [
        EvaluationResult(
            name="llm_judge_looks_correct",
            score=verdict.looks_correct,
            passed=verdict.looks_correct,
            explanation=verdict.looks_correct_reason,
        ),
        EvaluationResult(
            name="explanation_clarity",
            score=float(verdict.explanation_clarity),
            min_score=1.0,
            max_score=5.0,
            passed=verdict.explanation_clarity >= 4,
            explanation=verdict.clarity_reason,
        ),
        EvaluationResult(
            name="error_category",
            value=verdict.error_category,
            passed=no_error,
            explanation=verdict.error_reason,
        ),
    ]
