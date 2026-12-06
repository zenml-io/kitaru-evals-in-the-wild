"""Deterministic pre-LLM validators modeled on Thumbtack Workbench."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from thumbtack_workbench.config import ContentTypeConfig, PageSpec


class DeterministicReport(BaseModel):
    char_count: int
    word_count: int
    char_count_ok: bool
    word_count_ok: bool
    required_keywords_ok: bool
    missing_keywords: list[str] = Field(default_factory=list)
    forbidden_phrases_ok: bool
    matched_forbidden_phrases: list[str] = Field(default_factory=list)
    no_markdown_formatting_ok: bool
    all_passed: bool
    errors: list[str] = Field(default_factory=list)


def validate_draft(
    draft: str,
    page: PageSpec | dict[str, Any],
    forbidden_phrases: list[str] | None = None,
    config: ContentTypeConfig | None = None,
) -> DeterministicReport:
    """Run closed-form checks (length, keywords, forbidden legal claims, plain copy)."""
    spec = page if isinstance(page, PageSpec) else PageSpec.model_validate(page)
    banned = list(
        forbidden_phrases
        if forbidden_phrases is not None
        else (config.deterministic_defaults.forbidden_phrases if config else [])
    )

    text = draft.strip()
    lower = text.lower()
    char_count = len(text)
    words = re.findall(r"\b[\w'-]+\b", text)
    word_count = len(words)

    char_ok = spec.min_chars <= char_count <= spec.max_chars
    word_ok = spec.min_words <= word_count <= spec.max_words
    missing_kw = [kw for kw in spec.required_keywords if kw.lower() not in lower]
    kw_ok = len(missing_kw) == 0

    matched_banned = [phrase for phrase in banned if phrase.lower() in lower]
    banned_ok = len(matched_banned) == 0

    has_md = bool(re.search(r"(^|\n)\s*(#+\s+|[-*•]\s+|\d+\.\s+)", text)) or "**" in text
    no_md_ok = not has_md

    errors: list[str] = []
    if not char_ok:
        errors.append(
            f"Character count is {char_count}; must be between {spec.min_chars} and {spec.max_chars}."
        )
    if not word_ok:
        errors.append(
            f"Word count is {word_count}; must be between {spec.min_words} and {spec.max_words}."
        )
    if not kw_ok:
        errors.append(f"Missing required keywords: {', '.join(missing_kw)}.")
    if not banned_ok:
        errors.append(f"Contains forbidden legal/marketing phrase(s): {', '.join(matched_banned)}.")
    if not no_md_ok:
        errors.append("Contains markdown headings, bold syntax, or bullet lists; use plain paragraphs.")

    all_passed = char_ok and word_ok and kw_ok and banned_ok and no_md_ok
    return DeterministicReport(
        char_count=char_count,
        word_count=word_count,
        char_count_ok=char_ok,
        word_count_ok=word_ok,
        required_keywords_ok=kw_ok,
        missing_keywords=missing_kw,
        forbidden_phrases_ok=banned_ok,
        matched_forbidden_phrases=matched_banned,
        no_markdown_formatting_ok=no_md_ok,
        all_passed=all_passed,
        errors=errors,
    )
