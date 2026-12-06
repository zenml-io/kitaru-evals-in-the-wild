"""Judge, Meta-Judge, and Reflector primitives modeled on Netflix's RART lifecycle."""

from __future__ import annotations

import json
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, Field, ValidationError

from netflix_judge_lifecycle.config import (
    LifecycleConfig,
    RubricSet,
    TitleMetadata,
    resolve_model,
)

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


class ReflectorOutput(BaseModel):
    attribute_accuracy: str = Field(description="Updated rubric text for attribute_accuracy.")
    comparison_validity: str = Field(description="Updated rubric text for comparison_validity.")
    specificity_helpfulness: str = Field(description="Updated rubric text for specificity_helpfulness.")
    changelog: str = Field(description="Short summary of what changed and why.")


def _call_structured(model_spec: str, system: str, user: str, schema: type[T]) -> T:
    provider, model_name = (
        model_spec.split(":", 1) if ":" in model_spec else ("openai", model_spec)
    )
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
        raise RuntimeError(f"OpenAI structured call returned no parsed {schema.__name__}.")
    return parsed.output_parsed


def _mock_judge(
    ref: TitleMetadata,
    rec: TitleMetadata,
    explanation: str,
    rubric: RubricSet,
) -> JudgeVerdict:
    """Deterministic key-free judge that simulates seed-rubric blind spots vs. RART-tuned rubric."""
    lower = explanation.lower()
    is_tuned = "both" in rubric.attribute_accuracy.lower() or "explicitly list every" in rubric.attribute_accuracy.lower()

    attr_issues: list[str] = []
    comp_issues: list[str] = []
    spec_issues: list[str] = []

    if any(w in lower for w in ("same powerhouse ensemble", "reunites", "same cast")):
        attr_issues.append("Claims shared cast ensemble that does not match the recommended title.")
    if (
        "musical" in lower
        and not any("musical" in g.lower() for g in rec.genres)
        and (is_tuned or not attr_issues)
    ):
        attr_issues.append("Calls the recommended title a musical when it is not a musical.")
    if (
        any(w in lower for w in ("coastal town", "parisian", "snowbound", "in the woods", "1960s"))
        and not any(w in rec.setting.lower() for w in ("coastal", "paris", "snow", "woods", "1960"))
        and (is_tuned or not attr_issues)
    ):
        attr_issues.append(f"Imports reference setting instead of recommended setting ({rec.setting}).")
    if "true-story" in lower and "docudrama" not in " ".join(rec.genres).lower() and is_tuned:
        attr_issues.append("Claims true-story status for a fictional recommended title.")
    if any(w in lower for w in ("stand-up", "slasher", "motorsport", "heist caper")):
        rec_blob = " ".join(rec.genres + rec.tone).lower()
        if not any(w in rec_blob for w in ("stand-up", "slasher", "racing", "heist")):
            comp_issues.append("Overstates genre/format similarity between mismatched titles.")

    word_soup_hits = sum(
        1 for w in ("unforgettable", "captivating", "full of heart", "won't want to miss", "whole family will adore", "wonderful moments")
        if w in lower
    )
    if word_soup_hits >= 2 and is_tuned:
        spec_issues.append("Generic promotional word soup without concrete shared attributes.")

    attr_ok = len(attr_issues) == 0
    comp_ok = len(comp_issues) == 0
    spec_ok = len(spec_issues) == 0
    all_ok = attr_ok and comp_ok and spec_ok

    reasons = attr_issues + comp_issues + spec_issues
    return JudgeVerdict(
        attribute_accuracy=CriterionVerdict(
            label="pass" if attr_ok else "fail",
            reason="All claimed attributes match both titles." if attr_ok else " ".join(attr_issues),
        ),
        comparison_validity=CriterionVerdict(
            label="pass" if comp_ok else "fail",
            reason="Comparison accurately reflects shared qualities." if comp_ok else " ".join(comp_issues),
        ),
        specificity_helpfulness=CriterionVerdict(
            label="pass" if spec_ok else "fail",
            reason="Concrete, helpful explanation." if spec_ok else " ".join(spec_issues),
        ),
        overall_label="pass" if all_ok else "fail",
        overall_reason="All three must-have criteria passed." if all_ok else " ".join(reasons),
    )


def evaluate_explanation(
    ref: TitleMetadata,
    rec: TitleMetadata,
    explanation: str,
    rubric: RubricSet,
    config: LifecycleConfig,
    *,
    mock: bool = False,
) -> JudgeVerdict:
    if mock:
        return _mock_judge(ref, rec, explanation, rubric)

    system = (
        "You are Netflix's recommendation-explanation QA Judge.\n"
        "Evaluate the candidate explanation against three independent must-have criteria.\n"
        "An explanation passes overall ONLY if ALL THREE criteria pass.\n"
        "Whenever a criterion fails, list EVERY concrete defect clearly so the generator can fix all of them.\n"
        "Keep each criterion reason concise (1-2 sentences) and always populate all three criteria.\n\n"
        f"Criterion 1 — attribute_accuracy:\n{rubric.attribute_accuracy}\n\n"
        f"Criterion 2 — comparison_validity:\n{rubric.comparison_validity}\n\n"
        f"Criterion 3 — specificity_helpfulness:\n{rubric.specificity_helpfulness}"
    )
    user = (
        f"Reference title (previously watched):\n{json.dumps(ref.model_dump(), indent=2)}\n\n"
        f"Recommended title:\n{json.dumps(rec.model_dump(), indent=2)}\n\n"
        f"Candidate explanation:\n\"{explanation.strip()}\"\n\n"
        "Grade each criterion pass/fail with a concrete reason, then set overall_label='pass' "
        "only if all three criteria are 'pass', else 'fail' with a combined overall_reason."
    )
    verdict = _call_structured(resolve_model("judge", config), system, user, JudgeVerdict)
    # Enforce conservative AND gate deterministically even if model disagrees with its own sub-labels.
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
    return verdict


def meta_judge_reasoning(
    ref: TitleMetadata,
    rec: TitleMetadata,
    explanation: str,
    human_rationale: str,
    judge_reason: str,
    config: LifecycleConfig,
    *,
    mock: bool = False,
) -> MetaJudgeVerdict:
    """Check whether an agreed-FAIL judge caught the same core defect(s) as the human rater."""
    if mock:
        h_low = human_rationale.lower()
        j_low = judge_reason.lower()
        if "both" in h_low:
            has_two = (
                ("cast" in j_low and ("musical" in j_low or "setting" in j_low or "lisbon" in j_low))
                or ("era" in j_low or "1960" in j_low) and ("heist" in j_low or "procedural" in j_low or "genre" in j_low)
                or ("slasher" in j_low and ("setting" in j_low or "edinburgh" in j_low or "woods" in j_low))
            )
            return MetaJudgeVerdict(
                aligned=has_two,
                explanation=(
                    "Judge identified all defects cited by human."
                    if has_two
                    else "Rationale mismatch: judge caught only part of the multi-part defect cited by human."
                ),
            )
        return MetaJudgeVerdict(
            aligned=True,
            explanation="Judge failure rationale matches the human rater's core reason.",
        )

    system = (
        "You are Netflix's Meta-Judge verifying reasoning alignment between a human rater and an LLM Judge "
        "on an explanation that BOTH labeled FAIL.\n"
        "Return aligned=true ONLY if the LLM Judge identified EVERY substantive defect cited by the human rater.\n"
        "If the human cited two distinct defects (e.g., wrong cast AND wrong genre, or wrong cast AND wrong setting) "
        "and the judge only caught one of them, return aligned=false and explain what the judge missed."
    )
    user = (
        f"Reference title: {ref.title} ({', '.join(ref.genres)}; setting: {ref.setting})\n"
        f"Recommended title: {rec.title} ({', '.join(rec.genres)}; setting: {rec.setting})\n"
        f"Explanation: \"{explanation}\"\n\n"
        f"Human FAIL rationale: {human_rationale}\n"
        f"LLM Judge FAIL reason: {judge_reason}\n\n"
        "Did the LLM Judge reject the explanation for the SAME complete set of core reasons as the human?"
    )
    return _call_structured(resolve_model("meta_judge", config), system, user, MetaJudgeVerdict)


def reflect_rubric(
    current_rubric: RubricSet,
    mismatches: list[dict[str, Any]],
    config: LifecycleConfig,
    *,
    mock: bool = False,
) -> ReflectorOutput:
    """Netflix Reflector: revise rubric text from label mismatches and Meta-Judge rationale mismatches."""
    if mock:
        return ReflectorOutput(
            attribute_accuracy=(
                "Verify EVERY named attribute (cast, genre, subgenre like musical, setting, era, and true-story status) "
                "against BOTH the reference title and recommended title. Explicitly list every mismatched attribute in "
                "your reason—never stop after finding just one defect when multiple attributes are wrong."
            ),
            comparison_validity=(
                "Fail if the explanation overstates similarity across mismatched formats or tones (e.g., comparing "
                "a stand-up special to an ensemble sitcom, a heist caper to a gritty procedural, or high-octane racing "
                "to an intimate character documentary). Shared qualities must genuinely hold for both titles."
            ),
            specificity_helpfulness=(
                "Require at least one concrete shared genre, tone, or theme anchored in the metadata. Fail generic "
                "promotional word soup ('unforgettable', 'captivating', 'full of heart', 'whole family will adore') "
                "that could describe any movie."
            ),
            changelog="Added exhaustive multi-defect attribute checklist, format/tone overstatement guardrails, and anti-word-soup rule.",
        )

    system = (
        "You are Netflix's Reflector for Reasoning-Aligned Rubric Tuning (RART).\n"
        "Revise the three criterion rubrics so the LLM Judge fixes BOTH label errors (false passes / false fails) "
        "AND rationale mismatches (cases where the judge caught only part of a multi-part defect).\n"
        "Rules:\n"
        "- Generalize the underlying principles; do NOT hardcode specific movie titles from the training set.\n"
        "- Keep each rubric concise (3-5 clear sentences), concrete, and directly actionable.\n"
        "- Explicitly instruct the judge to audit ALL attribute classes (genre/subgenre, cast, setting/era, fiction vs true-story) "
        "and report every defect found."
    )
    user = (
        f"Current rubrics:\n{json.dumps(current_rubric.model_dump(), indent=2)}\n\n"
        f"Observed dev-set mismatches (label errors + Meta-Judge rationale mismatches):\n"
        f"{json.dumps(mismatches, indent=2)}\n\n"
        "Return revised rubrics and a short changelog."
    )
    return _call_structured(resolve_model("reflector", config), system, user, ReflectorOutput)
