# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Deterministic serving-policy evaluator for Netflix recommendation explanations.

Checks output contract, conservative drop handling, concise length, reference-title
mention, and absence of unexpanded placeholder brackets.
"""

from __future__ import annotations

import json
import re
from typing import Any

from kitaru.task.evaluator import EvaluationResult, SessionView

DESCRIPTION = (
    "Netflix deterministic serving-policy checks: valid served/dropped contract, "
    "concise length, reference title mentioned, and no placeholder brackets."
)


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


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    max_chars = int(params.get("max_chars", 240))
    pair = _extract_pair(session.session.inputs)
    out = _extract_output(session.session.outputs)

    status = str(out.get("status", "served")).lower()
    explanation = out.get("explanation")
    revision_count = int(out.get("revision_count", 0) or 0)
    ref_title = str((pair.get("reference_title") or {}).get("title", "")).strip()

    if status == "dropped":
        clean_drop = explanation is None or str(explanation).strip() == ""
        return [
            EvaluationResult(
                name="serving_decision",
                value="dropped",
                passed=True,
                explanation="Conservatively dropped after failing QA guardrail.",
            ),
            EvaluationResult(
                name="policy_contract_ok",
                score=clean_drop,
                passed=clean_drop,
                explanation="Dropped with empty explanation." if clean_drop else "Dropped status still leaked explanation text.",
            ),
            EvaluationResult(
                name="revision_count",
                score=float(revision_count),
                min_score=0.0,
                max_score=3.0,
                explanation=f"{revision_count} revision(s) attempted before dropping.",
            ),
        ]

    text = str(explanation or "").strip()
    has_text = len(text) > 0
    len_ok = has_text and len(text) <= max_chars
    no_brackets = "[" not in text and "]" not in text
    ref_ok = (ref_title.lower() in text.lower()) if ref_title else True
    all_ok = has_text and len_ok and no_brackets and ref_ok

    issues: list[str] = []
    if not has_text:
        issues.append("empty explanation")
    if not len_ok:
        issues.append(f"length={len(text)} > {max_chars}")
    if not no_brackets:
        issues.append("contains unexpanded placeholder brackets")
    if not ref_ok:
        issues.append(f"missing reference title '{ref_title}'")

    return [
        EvaluationResult(
            name="serving_decision",
            value="served",
            passed=all_ok,
            explanation="Served explanation to member." if all_ok else f"Served with policy issues: {', '.join(issues)}",
        ),
        EvaluationResult(
            name="policy_contract_ok",
            score=all_ok,
            passed=all_ok,
            explanation=f"Passed ({len(text)} chars)." if all_ok else "; ".join(issues),
        ),
        EvaluationResult(
            name="revision_count",
            score=float(revision_count),
            min_score=0.0,
            max_score=3.0,
            explanation=f"{revision_count} judge-guided revision(s).",
        ),
    ]
