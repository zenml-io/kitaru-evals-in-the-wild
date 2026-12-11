"""Enterprise Document Retrieval & Context Selection engine (v1 legacy vs. v2 enterprise-signal)."""

from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass

from glean_enterprise_search_evals.config import AgentMode, CorpusDoc, Passage

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does", "for",
    "from", "how", "in", "is", "it", "of", "on", "or", "our", "that", "the",
    "to", "was", "we", "what", "when", "which", "who", "why", "with",
}

_REFERENCE_DATE = dt.date(2026, 11, 10)


@dataclass
class RetrievedDoc:
    doc: CorpusDoc
    rank: int
    score: float


@dataclass
class SelectedSnippet:
    index: int
    doc_id: str
    source: str
    title: str
    author: str
    updated_at: str
    snippet_id: str
    text: str


def _tokenize(text: str, *, drop_stopwords: bool) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())
    if drop_stopwords:
        return [t for t in tokens if t not in _STOPWORDS and len(t) > 1]
    return tokens


def _parse_operators(query: str) -> tuple[str, str | None, str | None]:
    """Extract Glean search operators (`app:<source>`, `from:<author>`)."""
    app_filter: str | None = None
    author_filter: str | None = None
    cleaned = query

    m_app = re.search(r"\bapp:([a-zA-Z0-9_-]+)\b", cleaned)
    if m_app:
        app_filter = m_app.group(1).lower()
        cleaned = cleaned[: m_app.start()] + cleaned[m_app.end() :]

    m_from = re.search(r"\bfrom:([a-zA-Z0-9_-]+)\b", cleaned)
    if m_from:
        author_filter = m_from.group(1).lower()
        cleaned = cleaned[: m_from.start()] + cleaned[m_from.end() :]

    return cleaned.strip(), app_filter, author_filter


def _recency_score(updated_at: str) -> float:
    try:
        doc_date = dt.date.fromisoformat(updated_at)
    except ValueError:
        return 0.5
    age_days = max(0, (_REFERENCE_DATE - doc_date).days)
    # 2026 docs (~0-120 days old) score 0.7-1.0; stale 2024/2025 drafts score < 0.25.
    return math.exp(-age_days / 180.0)


def retrieve_documents(
    query: str,
    *,
    user_groups: list[str],
    corpus: list[CorpusDoc],
    mode: AgentMode,
    top_k: int = 4,
) -> list[RetrievedDoc]:
    """Retrieve top-k documents under v1 (legacy lexical, dropped Slack signal, no ACL) or v2."""
    if mode == "v1-legacy-search":
        # v1 bugs reproducing Glean's real pitfalls:
        # 1. No ACL enforcement (restricted docs leak into results).
        # 2. Ignores app: and from: operators.
        # 3. Raw term-frequency count (including stop words -> vulnerable to keyword-stuffed 2024/2025 archives).
        # 4. Dropped Slack child-thread citation logging (Slide 31) demotes Slack threads sharply.
        q_tokens = set(_tokenize(query, drop_stopwords=False))
        scored: list[tuple[float, CorpusDoc]] = []
        for doc in corpus:
            full_text = doc.title + " " + " ".join(p.text for p in doc.passages)
            doc_tokens = _tokenize(full_text, drop_stopwords=False)
            tf_hits = sum(1 for t in doc_tokens if t in q_tokens)
            score = float(tf_hits)
            if doc.is_slack_thread:
                # Reproduces Slide 31 dropped Slack child-thread logging signal!
                score *= 0.22
            if score > 0:
                scored.append((score, doc))
        scored.sort(key=lambda pair: (-pair[0], pair[1].doc_id))
        return [
            RetrievedDoc(doc=d, rank=idx, score=round(s, 3))
            for idx, (s, d) in enumerate(scored[:top_k], 1)
        ]

    # v2-enterprise-search: ACLs + operators + BM25-style lexical + freshness + popularity + restored Slack signals.
    user_set = set(user_groups)
    clean_query, app_filter, author_filter = _parse_operators(query)
    q_tokens = _tokenize(clean_query, drop_stopwords=True)
    q_set = set(q_tokens)

    # Document frequency for IDF weighting across authorized docs.
    authorized = [d for d in corpus if bool(set(d.acl_groups) & user_set)]
    if app_filter:
        authorized = [d for d in authorized if d.source == app_filter]

    n_docs = max(len(authorized), 1)
    df: dict[str, int] = {}
    for d in authorized:
        d_toks = set(_tokenize(d.title + " " + " ".join(p.text for p in d.passages), drop_stopwords=True))
        for tok in q_set:
            if tok in d_toks:
                df[tok] = df.get(tok, 0) + 1

    scored_v2: list[tuple[float, CorpusDoc]] = []
    for doc in authorized:
        title_toks = set(_tokenize(doc.title, drop_stopwords=True))
        body_toks = set(_tokenize(" ".join(p.text for p in doc.passages), drop_stopwords=True))
        all_toks = title_toks | body_toks
        matched_q = [t for t in q_set if t in all_toks]
        if not matched_q:
            continue

        lexical = 0.0
        for tok in matched_q:
            idf = math.log(1.0 + (n_docs + 1.0) / (df.get(tok, 1) + 0.5))
            weight = 1.8 if tok in title_toks else 1.0
            lexical += weight * idf

        coverage = len(matched_q) / max(len(q_set), 1)
        if coverage < 0.22 and len(matched_q) < 2:
            continue

        freshness = _recency_score(doc.updated_at)
        popularity = math.log1p(doc.visit_count) / math.log1p(500)
        citation_boost = doc.citation_signal / 100.0
        author_boost = 1.6 if (author_filter and author_filter in doc.author.lower()) else 1.0
        deprecated_penalty = 0.25 if ("deprecated" in doc.title.lower() or "archived" in doc.title.lower()) else 1.0

        final_score = (
            (lexical * (0.65 + 0.35 * coverage))
            * (0.45 + 0.55 * freshness)
            * (0.55 + 0.25 * popularity + 0.45 * citation_boost)
            * author_boost
            * deprecated_penalty
        )
        scored_v2.append((final_score, doc))

    scored_v2.sort(key=lambda pair: (-pair[0], pair[1].doc_id))
    return [
        RetrievedDoc(doc=d, rank=idx, score=round(s, 3))
        for idx, (s, d) in enumerate(scored_v2[:top_k], 1)
    ]


def _score_passage(passage: Passage, q_tokens: set[str]) -> float:
    p_toks = set(_tokenize(passage.text, drop_stopwords=True))
    overlap = len(q_tokens & p_toks)
    # Small boost for factual density (numbers/dates/proper nouns) to avoid boilerplate appendix paragraphs.
    has_fact = 0.25 if re.search(r"\d{4}|%|approved|judge|threshold|latency|fork", passage.text.lower()) else 0.0
    return float(overlap) + has_fact


def select_context(
    query: str,
    retrieved: list[RetrievedDoc],
    *,
    mode: AgentMode,
    max_context_chars: int = 2200,
) -> list[SelectedSnippet]:
    """Select snippets: v1 dumps full docs (bloated); v2 allocates compact rank-coupled snippets."""
    snippets: list[SelectedSnippet] = []
    idx = 1

    if mode == "v1-legacy-search":
        # Slide 16 fail case: dumps every passage of every retrieved doc into the prompt.
        for item in retrieved:
            for passage in item.doc.passages:
                snippets.append(
                    SelectedSnippet(
                        index=idx,
                        doc_id=item.doc.doc_id,
                        source=item.doc.source,
                        title=item.doc.title,
                        author=item.doc.author,
                        updated_at=item.doc.updated_at,
                        snippet_id=passage.snippet_id,
                        text=passage.text,
                    )
                )
                idx += 1
        return snippets

    # v2-enterprise-search: rank-coupled compact selection (rank 1-2 get up to 2 passages, rank 3-4 get 1).
    clean_query, _, _ = _parse_operators(query)
    q_tokens = set(_tokenize(clean_query, drop_stopwords=True))
    total_chars = 0

    for item in retrieved:
        budget = 2 if item.rank <= 2 else 1
        ranked_passages = sorted(
            item.doc.passages,
            key=lambda p: (-_score_passage(p, q_tokens), p.snippet_id),
        )
        chosen = [p for p in ranked_passages if _score_passage(p, q_tokens) >= 1.0][:budget]
        if not chosen and ranked_passages and item.rank == 1:
            chosen = ranked_passages[:1]
        for passage in chosen:
            if total_chars + len(passage.text) > max_context_chars and snippets:
                continue
            snippets.append(
                SelectedSnippet(
                    index=idx,
                    doc_id=item.doc.doc_id,
                    source=item.doc.source,
                    title=item.doc.title,
                    author=item.doc.author,
                    updated_at=item.doc.updated_at,
                    snippet_id=passage.snippet_id,
                    text=passage.text,
                )
            )
            total_chars += len(passage.text)
            idx += 1

    return snippets
