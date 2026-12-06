# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Deterministic pre-LLM QA checks modeled on Thumbtack Workbench.

Runs closed-form rules in code (character limits, word limits, required keywords,
forbidden legal/marketing claims, and plain-prose formatting) because LLMs miscount
characters reliably enough to break length enforcement.
"""

from __future__ import annotations

import re
from typing import Any

from kitaru.task.evaluator import EvaluationResult, SessionView

DESCRIPTION = (
    "Thumbtack Workbench deterministic validators: character count, word count, "
    "required keywords, forbidden legal claims, and plain-prose check."
)

DEFAULT_FORBIDDEN_PHRASES: tuple[str, ...] = (
    "guaranteed lowest price",
    "100% guaranteed",
    "all pros are licensed",
    "every pro is licensed",
    "licensed and insured professionals guaranteed",
    "free service",
    "thumbtack warranty",
    "same-day guaranteed",
    "cheapest in town",
)


def _extract_page_and_draft(session: SessionView) -> tuple[dict[str, Any], str]:
    inputs = session.session.inputs if isinstance(session.session.inputs, dict) else {}
    outputs = session.session.outputs if isinstance(session.session.outputs, dict) else {}
    raw_page = inputs.get("page")
    page: dict[str, Any] = raw_page if isinstance(raw_page, dict) else inputs
    draft = str(outputs.get("draft", "") or "").strip()
    return page, draft


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    page, draft = _extract_page_and_draft(session)
    if not draft:
        return [
            EvaluationResult(
                name="deterministic_all_passed",
                score=False,
                passed=False,
                explanation="Session output contained no draft text.",
            )
        ]

    min_chars = int(page.get("min_chars", 280))
    max_chars = int(page.get("max_chars", 460))
    min_words = int(page.get("min_words", 45))
    max_words = int(page.get("max_words", 80))
    required_keywords = [str(k) for k in page.get("required_keywords", [])]
    forbidden = [
        str(p) for p in params.get("forbidden_phrases", DEFAULT_FORBIDDEN_PHRASES)
    ]

    lower = draft.lower()
    char_count = len(draft)
    word_count = len(re.findall(r"\b[\w'-]+\b", draft))

    char_ok = min_chars <= char_count <= max_chars
    word_ok = min_words <= word_count <= max_words
    missing_kw = [kw for kw in required_keywords if kw.lower() not in lower]
    kw_ok = len(missing_kw) == 0
    matched_forbidden = [p for p in forbidden if p.lower() in lower]
    forbidden_ok = len(matched_forbidden) == 0
    has_md = bool(re.search(r"(^|\n)\s*(#+\s+|[-*•]\s+|\d+\.\s+)", draft)) or "**" in draft
    no_md_ok = not has_md

    all_passed = char_ok and word_ok and kw_ok and forbidden_ok and no_md_ok
    failures: list[str] = []
    if not char_ok:
        failures.append(f"chars={char_count} (expected {min_chars}-{max_chars})")
    if not word_ok:
        failures.append(f"words={word_count} (expected {min_words}-{max_words})")
    if not kw_ok:
        failures.append(f"missing_keywords={missing_kw}")
    if not forbidden_ok:
        failures.append(f"forbidden={matched_forbidden}")
    if not no_md_ok:
        failures.append("contains_markdown")

    return [
        EvaluationResult(
            name="char_count_ok",
            score=char_ok,
            passed=char_ok,
            explanation=f"{char_count} chars (allowed {min_chars}-{max_chars})",
        ),
        EvaluationResult(
            name="word_count_ok",
            score=word_ok,
            passed=word_ok,
            explanation=f"{word_count} words (allowed {min_words}-{max_words})",
        ),
        EvaluationResult(
            name="required_keywords_ok",
            score=kw_ok,
            passed=kw_ok,
            explanation="All required keywords present." if kw_ok else f"Missing: {', '.join(missing_kw)}",
        ),
        EvaluationResult(
            name="forbidden_phrases_ok",
            score=forbidden_ok,
            passed=forbidden_ok,
            explanation="No forbidden phrases found." if forbidden_ok else f"Matched: {', '.join(matched_forbidden)}",
        ),
        EvaluationResult(
            name="no_markdown_formatting_ok",
            score=no_md_ok,
            passed=no_md_ok,
            explanation="Plain prose verified." if no_md_ok else "Detected headings, bullets, or bold markdown.",
        ),
        EvaluationResult(
            name="deterministic_all_passed",
            score=all_passed,
            passed=all_passed,
            explanation="All deterministic checks passed." if all_passed else "; ".join(failures),
        ),
    ]
