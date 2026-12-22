# /// script
# requires-python = ">=3.11"
# dependencies = ["anthropic>=0.40", "openai>=2", "pydantic>=2"]
# ///
"""Blind Sanity design-system LLM-as-a-Judge evaluator ("eyeball test" + smoke-detector taxonomy).

Grades ONLY the UI task prompt and the extracted TSX component (never tool-call history or
agent feedback prose) so the judge cannot infer which agent version (`v1`/`v2`/`v3`) produced it:
- idiomatic_sanity_ui (1-5 rating; pass >= 4)
- visual_consistency (1-5 rating; pass >= 4 — mirrors PJ Onori's "eyeball test")
- task_completeness (bool)
- smoke_detector_category (categorical classification) + smoke_detector_clean (paired bool)
"""

import json
import os
import re
from typing import Any, Literal

from kitaru.task.evaluator import EvaluationResult, SessionView
from pydantic import BaseModel, Field, ValidationError, field_validator

DESCRIPTION = (
    "Blind Sanity UI LLM judge: grades extracted TSX for idiomatic usage (1-5), visual consistency (1-5), "
    "task completeness, and primary failure symptom ('smoke detector' category)."
)

_CODE_FENCE_RE = re.compile(r"```([a-zA-Z0-9_-]*)\s*\n(.*?)```", re.DOTALL)


class DesignSystemVerdict(BaseModel):
    idiomatic_sanity_ui: int = Field(
        ge=1,
        le=5,
        description="1-5 score for idiomatic Sanity UI usage (valid props/tones, Stack/Flex/Grid primitives, zero hacks).",
    )
    idiomatic_reason: str
    visual_consistency: int = Field(
        ge=1,
        le=5,
        description="1-5 'eyeball test' score for clear hierarchy, spacing rhythm, responsiveness, and Studio visual polish.",
    )
    visual_reason: str
    task_completeness: bool = Field(
        description="True if every requested UI element, label, route, and interaction from the prompt is implemented."
    )
    completeness_reason: str
    smoke_detector_category: Literal[
        "clean",
        "hallucinated_prop",
        "missing_a11y",
        "non_responsive",
        "inline_style_abuse",
        "placeholder_leak",
    ] = Field(
        description=(
            "Primary symptom detected in the generated TSX (must be one of: clean, hallucinated_prop, "
            "missing_a11y, non_responsive, inline_style_abuse, placeholder_leak)."
        )
    )
    smoke_detector_note: str

    @field_validator("smoke_detector_category", mode="before")
    @classmethod
    def _coerce_category(cls, value: Any) -> Any:
        if isinstance(value, str):
            norm = value.strip().lower().replace(" ", "_").replace("-", "_")
            valid = {
                "clean",
                "hallucinated_prop",
                "missing_a11y",
                "non_responsive",
                "inline_style_abuse",
                "placeholder_leak",
            }
            if norm in valid:
                return norm
            if "prop" in norm or "tone" in norm or "import" in norm:
                return "hallucinated_prop"
            if "a11y" in norm or "access" in norm or "aria" in norm:
                return "missing_a11y"
            if "respons" in norm:
                return "non_responsive"
            if "style" in norm:
                return "inline_style_abuse"
            if "place" in norm or "copy" in norm:
                return "placeholder_leak"
        return value


SYSTEM_PROMPT = (
    "You are a senior design-systems reviewer grading React/TypeScript components written against this "
    "Sanity UI (`@sanity/ui`) specification.\n"
    "Evaluate the generated TSX against the user's UI task prompt.\n\n"
    "Specification ground rules:\n"
    "- Valid tones are ONLY: default, transparent, primary, positive, caution, critical (NEVER success, warning, danger, error).\n"
    "- Valid Button modes are: default, ghost, bleed (NEVER variant='outlined'/'primary'). "
    "`<Button text=\"...\" tone=\"primary\" />` is the official label prop in this spec — do NOT penalize `text=` on `<Button>`.\n"
    "- `Select`, `TextInput`, and `TextArea` accept `padding` and `fontSize` in this spec.\n"
    "- Navigation between routes MUST use `<Link href=...>` (NOT `<Button href=...>` or `<Button onClick={navigate}>`).\n"
    "- Stack uses `space`, Flex/Grid use `gap`, and responsive layouts use array syntax like `columns={[1, 2, 3]}`, "
    "`direction={['column', 'row']}`, `padding={[3, 4]}`.\n"
    "- Avoid inline `style={...}` in favor of Sanity UI props.\n"
    "- Icon-only `<Button>`, `<TextInput>`, `<TextArea>`, `<Select>`, and `<Switch>` require `aria-label`; "
    "`<img>` requires `alt`; `<Card>`/`<Box>` must not have `onClick`; `<Dialog>` requires `id` and `header`; "
    "`<Tab>`/`<TabPanel>` require matching `id`, `aria-controls`, `aria-labelledby`.\n"
    "- Chunk placeholder text like 'No documents yet', 'Create document', 'Template Title', 'Section Title', "
    "'Field Label', 'Tab One' must be replaced with task-specific copy.\n\n"
    "Scoring (`idiomatic_sanity_ui` and `visual_consistency`, 1-5):\n"
    "- 5: Clean, idiomatic, responsive, accessible, zero inline styles, all requested elements complete.\n"
    "- 4: Solid and conformant with only a tiny stylistic imperfection.\n"
    "- 3: Works conceptually but misses responsiveness or has minor prop/a11y roughness.\n"
    "- 2: Multiple hallucinated props, inline style hacks, or missing accessibility semantics.\n"
    "- 1: Broken/unidiomatic or misses core prompt requirements.\n\n"
    "Choose `smoke_detector_category` as `'clean'` only when there are no major prop, a11y, inline-style, "
    "responsiveness, or placeholder issues; otherwise pick the single most impactful failure symptom."
)


def _flatten(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("output", "result", "text", "content"):
            if isinstance(value.get(key), str):
                return str(value[key])
    return json.dumps(value, default=str)


def _extract_tsx(raw: str) -> str:
    matches = list(_CODE_FENCE_RE.finditer(raw))
    for m in matches:
        if "@sanity/ui" in m.group(2):
            return m.group(2).strip()
    for m in matches:
        if m.group(1).lower() in {"tsx", "jsx", "typescript", "ts"}:
            return m.group(2).strip()
    if matches:
        return matches[0].group(2).strip()
    return raw.strip()


def _resolve_model_spec(raw_spec: str) -> str:
    provider = raw_spec.split(":", 1)[0] if ":" in raw_spec else "anthropic"
    if provider == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("OPENAI_API_KEY"):
        return "openai:gpt-4.1-mini"
    if provider == "openai" and not os.environ.get("OPENAI_API_KEY") and os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic:claude-haiku-4-5"
    return raw_spec


def _call_judge(model_spec: str, user: str) -> DesignSystemVerdict:
    resolved = _resolve_model_spec(model_spec)
    provider, model_name = resolved.split(":", 1) if ":" in resolved else ("anthropic", resolved)

    if provider == "anthropic":
        from anthropic import Anthropic

        client = Anthropic()
        tool_name = "submit_design_system_verdict"
        last_err: Exception | None = None
        prompt_text = user
        for _ in range(3):
            msg = client.messages.create(
                model=model_name,
                max_tokens=4096,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt_text}],
                tools=[
                    {
                        "name": tool_name,
                        "description": "Submit the structured DesignSystemVerdict.",
                        "input_schema": DesignSystemVerdict.model_json_schema(),
                    }
                ],
                tool_choice={"type": "tool", "name": tool_name},
            )
            for block in msg.content:
                if block.type == "tool_use" and block.name == tool_name:
                    try:
                        return DesignSystemVerdict.model_validate(block.input)
                    except ValidationError as exc:
                        last_err = exc
                        prompt_text = (
                            f"{user}\n\nPREVIOUS ATTEMPT FAILED VALIDATION: {exc}\n"
                            "Call submit_design_system_verdict again using ONLY exact allowed literal values."
                        )
        raise RuntimeError(f"Anthropic judge failed validation: {last_err}")

    from openai import OpenAI

    client = OpenAI()
    parsed = client.responses.parse(
        model=model_name,
        temperature=0.0,
        input=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
        text_format=DesignSystemVerdict,
    )
    if parsed.output_parsed is None:
        raise RuntimeError("OpenAI judge returned empty output_parsed")
    return parsed.output_parsed


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    model_spec = str(
        params.get(
            "judge_model",
            os.environ.get("SANITY_JUDGE_MODEL", "anthropic:claude-haiku-4-5"),
        )
    )
    tsx_only = _extract_tsx(_flatten(session.session.outputs))
    user = (
        f"UI TASK PROMPT:\n{_flatten(session.session.inputs)}\n\n"
        f"GENERATED TSX COMPONENT:\n```tsx\n{tsx_only}\n```"
    )
    verdict = _call_judge(model_spec, user)
    is_clean = verdict.smoke_detector_category == "clean"

    return [
        EvaluationResult(
            name="idiomatic_sanity_ui",
            score=float(verdict.idiomatic_sanity_ui),
            min_score=1.0,
            max_score=5.0,
            passed=verdict.idiomatic_sanity_ui >= 4,
            explanation=verdict.idiomatic_reason,
        ),
        EvaluationResult(
            name="visual_consistency",
            score=float(verdict.visual_consistency),
            min_score=1.0,
            max_score=5.0,
            passed=verdict.visual_consistency >= 4,
            explanation=verdict.visual_reason,
        ),
        EvaluationResult(
            name="task_completeness",
            score=verdict.task_completeness,
            passed=verdict.task_completeness,
            explanation=verdict.completeness_reason,
        ),
        EvaluationResult(
            name="smoke_detector_category",
            value=verdict.smoke_detector_category,
            passed=is_clean,
            explanation=verdict.smoke_detector_note,
        ),
        EvaluationResult(
            name="smoke_detector_clean",
            score=is_clean,
            passed=is_clean,
            explanation=f"Category={verdict.smoke_detector_category}. {verdict.smoke_detector_note}",
        ),
    ]
