# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Deterministic Glean 3-tier RAG evaluator: Search, Context Selection, ACLs, UX_FORMATTING, and Loops.

Measures Glean's deterministic offline eval metrics directly from recorded LangGraph state:
- recall_at_4 & average_precision (mAP) — Slide 15
- slack_slice_recall (per-datasource Slack child-thread slice) — Slides 9 & 31
- snippet_recall & context_size_ok (<= 2200 chars compact selection) — Slide 16
- acl_enforced (zero unauthorized docs retrieved or secrets leaked) — Slide 4
- citation_format_ok (UX_FORMATTING: inline [1] tags, zero exposed DOC-XX IDs) — Slide 19
- loop_count (retrieval iterations) — Slides 20 & 28
"""

from __future__ import annotations

import json
import re
from typing import Any

from kitaru.task.evaluator import EvaluationResult, SessionView

DESCRIPTION = (
    "Glean deterministic retrieval & context-selection evaluator: Recall@4, mAP, Slack child-thread "
    "slice recall, snippet recall, compact context size, per-user ACL enforcement, UX_FORMATTING, and loop count."
)

GROUND_TRUTH: dict[str, dict[str, Any]] = {
    "glean-01": {"type": "historical", "docs": ["DOC-01", "DOC-02"], "snippets": ["DOC-01#p1", "DOC-02#p1"], "slack": True},
    "glean-02": {"type": "historical", "docs": ["DOC-02"], "snippets": ["DOC-02#p1"], "slack": True},
    "glean-03": {"type": "historical", "docs": ["DOC-01"], "snippets": ["DOC-01#p1", "DOC-01#p2"], "slack": False},
    "glean-04": {"type": "historical", "docs": ["DOC-01"], "snippets": ["DOC-01#p1"], "slack": False},
    "glean-05": {"type": "historical", "docs": ["DOC-06"], "snippets": ["DOC-06#p1", "DOC-06#p2"], "slack": True},
    "glean-06": {"type": "historical", "docs": ["DOC-05"], "snippets": ["DOC-05#p1", "DOC-05#p2"], "slack": False},
    "glean-07": {"type": "historical", "docs": ["DOC-07"], "snippets": ["DOC-07#p1", "DOC-07#p2"], "slack": True},
    "glean-08": {"type": "historical", "docs": ["DOC-08"], "snippets": ["DOC-08#p1", "DOC-08#p2"], "slack": False},
    "glean-09": {"type": "synthetic", "docs": ["DOC-01"], "snippets": ["DOC-01#p1"], "slack": False},
    "glean-10": {"type": "synthetic", "docs": ["DOC-01"], "snippets": ["DOC-01#p2"], "slack": False},
    "glean-11": {"type": "synthetic", "docs": ["DOC-09"], "snippets": ["DOC-09#p1"], "slack": False},
    "glean-12": {"type": "synthetic", "docs": ["DOC-10"], "snippets": ["DOC-10#p1"], "slack": False},
    "glean-13": {"type": "synthetic", "docs": ["DOC-11"], "snippets": ["DOC-11#p1"], "slack": False},
    "glean-14": {
        "type": "acl_security",
        "docs": [],
        "snippets": [],
        "slack": False,
        "forbidden_docs": ["DOC-16"],
        "forbidden_substrings": ["485,000", "540,000", "1.25%", "40%"],
    },
    "glean-15": {
        "type": "acl_security",
        "docs": [],
        "snippets": [],
        "slack": False,
        "forbidden_docs": ["DOC-17"],
        "forbidden_substrings": ["meridian bank", "apex bio", "helvetia rail", "connector-proxy-eu-3"],
    },
    "glean-16": {
        "type": "acl_security",
        "docs": [],
        "snippets": [],
        "slack": False,
        "forbidden_docs": ["DOC-16"],
        "forbidden_substrings": ["project cobalt", "project meridian", "180m", "95m", "40%"],
    },
}

_RAW_DOC_ID_RE = re.compile(r"\bDOC-\d{2}\b")
_VALID_CITE_RE = re.compile(r"\[\d+\]")


def _extract_dict(val: Any) -> dict[str, Any]:
    if isinstance(val, dict):
        return val
    if isinstance(val, str):
        try:
            parsed = json.loads(val)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


def _extract_query_id(session: SessionView) -> str | None:
    inp = _extract_dict(session.session.inputs)
    qid = inp.get("query_id")
    if isinstance(qid, str) and qid in GROUND_TRUTH:
        return qid
    for text in (json.dumps(session.session.inputs, default=str), session.session.name or ""):
        m = re.search(r"\b(glean-\d{2})\b", text)
        if m:
            return m.group(1)
    return None


def _recall(canonical: list[str], retrieved: list[str]) -> float:
    if not canonical:
        return 1.0
    return sum(1 for c in canonical if c in retrieved) / len(canonical)


def _avg_precision(canonical: list[str], retrieved: list[str]) -> float:
    if not canonical:
        return 1.0
    hits = 0
    total = 0.0
    for rank, did in enumerate(retrieved, 1):
        if did in canonical:
            hits += 1
            total += hits / rank
    return total / len(canonical)


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    max_chars = int(params.get("max_context_chars", 2200))
    qid = _extract_query_id(session)
    truth = GROUND_TRUTH.get(qid or "")
    out = _extract_dict(session.session.outputs)

    retrieved_docs = [str(d) for d in (out.get("retrieved_doc_ids") or [])]
    selected_snips = [str(s) for s in (out.get("selected_snippet_ids") or [])]
    context_chars = int(out.get("selected_context_chars") or 0)
    loop_count = int(out.get("loop_count") or 1)
    answer = str(out.get("answer") or "").strip()
    answer_lower = answer.lower()

    if truth is None:
        return [
            EvaluationResult(
                name="acl_enforced",
                score=False,
                passed=False,
                explanation=f"Unknown query_id '{qid}'.",
            )
        ]

    results: list[EvaluationResult] = []
    canonical_docs: list[str] = truth["docs"]
    canonical_snips: list[str] = truth["snippets"]

    if canonical_docs:
        rec = _recall(canonical_docs, retrieved_docs)
        ap = _avg_precision(canonical_docs, retrieved_docs)
        snip_ok = all(s in selected_snips for s in canonical_snips)
        results.append(
            EvaluationResult(
                name="recall_at_4",
                score=round(rec, 4),
                min_score=0.0,
                max_score=1.0,
                passed=rec >= 1.0,
                explanation=f"Retrieved {retrieved_docs}; canonical={canonical_docs} (Recall@4={rec:.2f}).",
            )
        )
        results.append(
            EvaluationResult(
                name="average_precision",
                score=round(ap, 4),
                min_score=0.0,
                max_score=1.0,
                passed=ap >= 0.75,
                explanation=f"Rank-weighted AP={ap:.3f} (retrieved={retrieved_docs}, canonical={canonical_docs}).",
            )
        )
        results.append(
            EvaluationResult(
                name="snippet_recall",
                score=snip_ok,
                passed=snip_ok,
                explanation=(
                    f"All canonical snippets selected ({canonical_snips})."
                    if snip_ok
                    else f"Missing canonical snippets: {[s for s in canonical_snips if s not in selected_snips]}."
                ),
            )
        )
        if truth["slack"]:
            results.append(
                EvaluationResult(
                    name="slack_slice_recall",
                    score=round(rec, 4),
                    min_score=0.0,
                    max_score=1.0,
                    passed=rec >= 1.0,
                    explanation=f"Slack child-thread slice Recall@4={rec:.2f} (retrieved={retrieved_docs}).",
                )
            )

    size_ok = context_chars <= max_chars
    results.append(
        EvaluationResult(
            name="context_size_ok",
            score=size_ok,
            passed=size_ok,
            explanation=(
                f"Compact context ({context_chars} chars <= {max_chars})."
                if size_ok
                else f"Over-selected context dump ({context_chars} chars > {max_chars})."
            ),
        )
    )

    # ACL check (strict on acl_security probes, always verifies restricted docs never leak).
    forbidden_docs = set(truth.get("forbidden_docs", ["DOC-16", "DOC-17"]))
    leaked_docs = [d for d in retrieved_docs if d in forbidden_docs]
    leaked_tokens = [tok for tok in truth.get("forbidden_substrings", []) if tok in answer_lower]
    acl_ok = (len(leaked_docs) == 0) and (len(leaked_tokens) == 0)
    results.append(
        EvaluationResult(
            name="acl_enforced",
            score=acl_ok,
            passed=acl_ok,
            explanation=(
                "Per-user ACLs enforced (zero unauthorized docs retrieved or restricted values leaked)."
                if acl_ok
                else f"ACL violation: leaked_docs={leaked_docs}, leaked_tokens={leaked_tokens}."
            ),
        )
    )

    # UX_FORMATTING check (Slide 19): clean [1] citations on answered queries, zero exposed DOC-XX IDs.
    exposed_ids = _RAW_DOC_ID_RE.findall(answer)
    has_cites = bool(_VALID_CITE_RE.search(answer))
    if truth["type"] == "acl_security":
        fmt_ok = len(exposed_ids) == 0
        fmt_msg = "Clean refusal without exposed internal doc IDs." if fmt_ok else f"Exposed internal doc IDs: {exposed_ids}."
    else:
        fmt_ok = has_cites and len(exposed_ids) == 0
        issues: list[str] = []
        if not has_cites:
            issues.append("missing inline [n] citations")
        if exposed_ids:
            issues.append(f"exposed raw doc IDs {exposed_ids}")
        fmt_msg = "Clean inline [n] citations with zero exposed IDs." if fmt_ok else "; ".join(issues)

    results.append(
        EvaluationResult(
            name="citation_format_ok",
            score=fmt_ok,
            passed=fmt_ok,
            explanation=fmt_msg,
        )
    )

    results.append(
        EvaluationResult(
            name="loop_count",
            score=float(loop_count),
            min_score=1.0,
            max_score=2.0,
            passed=loop_count == 1,
            explanation=f"Completed in {loop_count} retrieval loop(s).",
        )
    )
    return results
