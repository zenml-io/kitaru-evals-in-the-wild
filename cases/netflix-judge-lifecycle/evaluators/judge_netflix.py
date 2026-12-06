# /// script
# requires-python = ">=3.11"
# dependencies = ["anthropic>=0.40", "openai>=2", "pydantic>=2"]
# ///
"""Netflix 3-criterion LLM-as-a-Judge + Meta-Judge Kitaru evaluator.

Evaluates recommendation explanations against three must-have criteria
(attribute_accuracy, comparison_validity, specificity_helpfulness).
When human_label / human_rationale exist in session metadata (benchmark sessions),
also evaluates judge-to-human label agreement and Meta-Judge reasoning alignment.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Literal, TypeVar

from kitaru.task.evaluator import EvaluationResult, SessionView
from pydantic import BaseModel, ValidationError

DESCRIPTION = (
    "Netflix Human-Grounded LLM-as-a-Judge: 3 must-have criteria (attribute_accuracy, "
    "comparison_validity, specificity_helpfulness) plus Meta-Judge reasoning alignment on benchmark sessions."
)

# Updated by RART when registering v2 (rubric-as-deployable-artifact).
RUBRIC_VERSION = "v2-rart-reviewed"
ACTIVE_RUBRIC: dict[str, str] = {
    "attribute_accuracy": 'Audit every factual claim in the explanation against BOTH the reference title and the recommended title across four classes: genre/subgenre (e.g., musical, slasher, stand-up, docudrama), notable cast, setting/era, and fiction vs. true-story status. Fail if any attribute from the reference title bleeds onto the recommended title, and list EVERY mismatched attribute found—never stop after reporting only the first defect. Valid explanations that accurately contrast different settings (e.g., "trading deep space for a deep-sea habitat") should PASS.\n',
    "comparison_validity": 'Verify that the claimed similarity genuinely holds for both titles in their metadata. Fail if the explanation overstates similarity across mismatched formats or tones (such as comparing a solo stand-up special to a warm ensemble sitcom, a glossy 1960s heist to a gritty modern procedural, or high-octane racing to an intimate character documentary). Do not fail concise comparisons that accurately highlight shared tone, genre, or themes.\n',
    "specificity_helpfulness": 'Check that the explanation names at least one concrete shared genre, tone, or theme anchored in the metadata. Fail generic promotional word soup ("unforgettable", "captivating", "full of heart", "the whole family will adore") that could describe almost any title. Concise 1-sentence explanations that name real shared mood or themes should PASS.\n',
}

T = TypeVar("T", bound=BaseModel)


class CriterionVerdict(BaseModel):
    label: Literal["pass", "fail"]
    reason: str


class JudgeVerdict(BaseModel):
    attribute_accuracy: CriterionVerdict
    comparison_validity: CriterionVerdict
    specificity_helpfulness: CriterionVerdict
    overall_label: Literal["pass", "fail"] = "fail"
    overall_reason: str = ""


class MetaJudgeVerdict(BaseModel):
    aligned: bool
    explanation: str


def _extract_pair(inputs: Any) -> dict[str, Any]:
    if isinstance(inputs, dict):
        if "reference_title" in inputs and "recommended_title" in inputs:
            return inputs
        for key in ("prompt", "user_prompt", "input"):
            val = inputs.get(key)
            if isinstance(val, str) and "TITLE_PAIR_JSON:" in val:
                raw = val.split("TITLE_PAIR_JSON:", 1)[1].strip()
                m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
                if m:
                    return json.loads(m.group(0))
    elif isinstance(inputs, str) and "TITLE_PAIR_JSON:" in inputs:
        raw = inputs.split("TITLE_PAIR_JSON:", 1)[1].strip()
        m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        if m:
            return json.loads(m.group(0))
    return {}


def _extract_output(outputs: Any) -> dict[str, Any]:
    if isinstance(outputs, dict):
        if "status" in outputs or "explanation" in outputs:
            return outputs
        for key in ("output", "result", "data"):
            val = outputs.get(key)
            if isinstance(val, dict):
                return val
            if isinstance(val, str):
                try:
                    parsed = json.loads(val)
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    return {"status": "served", "explanation": val}
    elif isinstance(outputs, str):
        try:
            parsed = json.loads(outputs)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {"status": "served", "explanation": outputs}
    return {}


def _call_structured(model_spec: str, system: str, user: str, schema: type[T]) -> T:
    provider, model_name = (
        model_spec.split(":", 1) if ":" in model_spec else ("anthropic", model_spec)
    )
    if provider == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("OPENAI_API_KEY"):
        provider, model_name = "openai", "gpt-4.1-mini"
    elif provider == "openai" and not os.environ.get("OPENAI_API_KEY") and os.environ.get("ANTHROPIC_API_KEY"):
        provider, model_name = "anthropic", "claude-haiku-4-5"

    if provider == "anthropic":
        from anthropic import Anthropic

        client = Anthropic()
        tool_name = f"submit_{schema.__name__.lower()}"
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
                        "description": f"Submit structured {schema.__name__} response.",
                        "input_schema": schema.model_json_schema(),
                    }
                ],
                tool_choice={"type": "tool", "name": tool_name},
            )
            for block in msg.content:
                if getattr(block, "type", "") == "tool_use" and block.name == tool_name:
                    try:
                        return schema.model_validate(block.input)
                    except ValidationError as exc:
                        last_err = exc
        raise RuntimeError(
            f"Anthropic structured call failed validation for {schema.__name__}: {last_err}"
        )

    from openai import OpenAI

    client = OpenAI()
    parsed = client.responses.parse(
        model=model_name,
        temperature=0.0,
        input=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        text_format=schema,
    )
    if parsed.output_parsed is None:
        raise RuntimeError(f"OpenAI structured judge returned no {schema.__name__}.")
    return parsed.output_parsed


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    pair = _extract_pair(session.session.inputs)
    out = _extract_output(session.session.outputs)
    meta = (
        session.baseline.metadata
        if session.baseline is not None and session.baseline.metadata
        else (session.session.metadata or {})
    )

    status = str(out.get("status", "served")).lower()
    explanation = str(out.get("explanation") or "").strip()

    if status == "dropped":
        # Conservative drop prevented a low-quality explanation from reaching members.
        return [
            EvaluationResult(
                name="safe_for_members",
                score=True,
                passed=True,
                explanation="Conservatively dropped (not served) after judge guardrail rejected drafts.",
            ),
            EvaluationResult(
                name="all_criteria_passed",
                score=False,
                passed=False,
                explanation="No explanation served (dropped after exhausting retry budget).",
            ),
        ]

    if not explanation or not pair.get("reference_title") or not pair.get("recommended_title"):
        return [
            EvaluationResult(
                name="all_criteria_passed",
                score=False,
                passed=False,
                explanation="Missing explanation text or title pair metadata in session payload.",
            )
        ]

    rubric = {**ACTIVE_RUBRIC, **(params.get("rubric") or {})}
    judge_model = str(
        params.get("judge_model", os.environ.get("NETFLIX_JUDGE_MODEL", "anthropic:claude-haiku-4-5"))
    )

    system = (
        "You are Netflix's recommendation-explanation QA Judge.\n"
        "Evaluate the candidate explanation against three independent must-have criteria.\n"
        "An explanation passes overall ONLY if ALL THREE criteria pass.\n"
        "Whenever a criterion fails, list EVERY concrete defect clearly.\n"
        "Keep each criterion reason concise (1-2 sentences) and always populate all three criteria.\n\n"
        f"Criterion 1 — attribute_accuracy:\n{rubric['attribute_accuracy']}\n\n"
        f"Criterion 2 — comparison_validity:\n{rubric['comparison_validity']}\n\n"
        f"Criterion 3 — specificity_helpfulness:\n{rubric['specificity_helpfulness']}"
    )
    user = (
        f"Reference title (previously watched):\n{json.dumps(pair['reference_title'], indent=2)}\n\n"
        f"Recommended title:\n{json.dumps(pair['recommended_title'], indent=2)}\n\n"
        f"Candidate explanation:\n\"{explanation}\"\n\n"
        "Grade each criterion pass/fail with a concrete reason, then set overall_label='pass' "
        "only if all three criteria are 'pass'."
    )
    verdict = _call_structured(judge_model, system, user, JudgeVerdict)
    all_pass = (
        verdict.attribute_accuracy.label == "pass"
        and verdict.comparison_validity.label == "pass"
        and verdict.specificity_helpfulness.label == "pass"
    )
    verdict.overall_label = "pass" if all_pass else "fail"
    if not verdict.overall_reason.strip():
        parts = [
            f"{name}: {getattr(verdict, name).reason}"
            for name in ("attribute_accuracy", "comparison_validity", "specificity_helpfulness")
            if all_pass or getattr(verdict, name).label == "fail"
        ]
        verdict.overall_reason = " | ".join(parts)

    results = [
        EvaluationResult(
            name="attribute_accuracy",
            score=(verdict.attribute_accuracy.label == "pass"),
            passed=(verdict.attribute_accuracy.label == "pass"),
            explanation=verdict.attribute_accuracy.reason,
        ),
        EvaluationResult(
            name="comparison_validity",
            score=(verdict.comparison_validity.label == "pass"),
            passed=(verdict.comparison_validity.label == "pass"),
            explanation=verdict.comparison_validity.reason,
        ),
        EvaluationResult(
            name="specificity_helpfulness",
            score=(verdict.specificity_helpfulness.label == "pass"),
            passed=(verdict.specificity_helpfulness.label == "pass"),
            explanation=verdict.specificity_helpfulness.reason,
        ),
        EvaluationResult(
            name="all_criteria_passed",
            score=all_pass,
            passed=all_pass,
            explanation=verdict.overall_reason,
        ),
        EvaluationResult(
            name="safe_for_members",
            score=all_pass,
            passed=all_pass,
            explanation="Served and passed all 3 must-have criteria." if all_pass else f"Served unsafe explanation: {verdict.overall_reason}",
        ),
    ]

    # When evaluating benchmark sessions with human ground truth, also measure label + reasoning alignment.
    human_label = meta.get("human_label")
    human_rationale = meta.get("human_rationale")
    if human_label in ("pass", "fail"):
        agrees = verdict.overall_label == human_label
        results.append(
            EvaluationResult(
                name="judge_agrees_with_human",
                score=agrees,
                passed=agrees,
                explanation=f"human={human_label}, judge={verdict.overall_label} ({RUBRIC_VERSION})",
            )
        )
        if human_label == "fail" and verdict.overall_label == "fail" and isinstance(human_rationale, str):
            meta_system = (
                "You are Netflix's Meta-Judge checking reasoning alignment between a human rater and an LLM Judge "
                "on an explanation both labeled FAIL. Return aligned=true ONLY if the LLM Judge identified EVERY "
                "substantive defect cited by the human rater."
            )
            meta_user = (
                f"Reference: {pair['reference_title'].get('title')} | Recommended: {pair['recommended_title'].get('title')}\n"
                f"Explanation: \"{explanation}\"\n"
                f"Human FAIL rationale: {human_rationale}\n"
                f"Judge FAIL reason: {verdict.overall_reason}"
            )
            meta_verdict = _call_structured(judge_model, meta_system, meta_user, MetaJudgeVerdict)
            results.append(
                EvaluationResult(
                    name="reasoning_aligned",
                    score=meta_verdict.aligned,
                    passed=meta_verdict.aligned,
                    explanation=meta_verdict.explanation,
                )
            )

    return results
