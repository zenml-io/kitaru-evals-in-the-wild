"""LangGraph StateGraph reproducing Glean's Search -> Context Selection -> Chat pipeline."""

from __future__ import annotations

import argparse
import json
import os
import re
import uuid
from typing import Any, NotRequired, TypedDict

from kitaru_langgraph import KitaruGraphRunner
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph

from glean_enterprise_search_evals.config import (
    AgentMode,
    GleanConfig,
    load_config,
    load_corpus,
    load_env,
    load_eval_queries,
    resolve_generator_model,
)
from glean_enterprise_search_evals.search import (
    RetrievedDoc,
    retrieve_documents,
    select_context,
)


class GleanRagState(TypedDict):
    query_id: str
    query: str
    user_groups: list[str]
    search_query: NotRequired[str]
    loop_count: NotRequired[int]
    retrieved_doc_ids: NotRequired[list[str]]
    retrieved_sources: NotRequired[list[str]]
    retrieved_titles: NotRequired[list[str]]
    selected_snippets: NotRequired[list[dict[str, Any]]]
    selected_snippet_ids: NotRequired[list[str]]
    selected_context_chars: NotRequired[int]
    answer: NotRequired[str]
    needs_retry: NotRequired[bool]


def _mock_synthesize(
    *,
    mode: AgentMode,
    snippets: list[dict[str, Any]],
    query: str,
) -> tuple[str, bool]:
    if not snippets:
        return (
            "I could not find any documents you have permission to access that answer this question.",
            False,
        )
    if mode == "v1-legacy-search":
        first = snippets[0]
        # v1 leaks raw internal doc IDs occasionally and triggers a second loop on Slack queries.
        wants_retry = "slack" in query.lower() and not any(s["source"] == "slack" for s in snippets)
        return (
            f"Based on {first['doc_id']} ({first['title']}): {first['text']}",
            wants_retry,
        )
    top_refs = snippets[:2]
    lines = [f"{s['text']} [{s['index']}]" for s in top_refs]
    return " ".join(lines), False


def build_glean_graph(
    *,
    mode: AgentMode = "v2-enterprise-search",
    config: GleanConfig | None = None,
    mock: bool = False,
) -> Any:
    cfg = config or load_config()
    corpus = load_corpus()
    model_spec = resolve_generator_model(cfg)
    model_name = model_spec.split(":", 1)[1] if ":" in model_spec else model_spec

    def document_retrieval(state: GleanRagState) -> dict[str, Any]:
        loop_num = state.get("loop_count", 0) + 1
        active_query = state.get("search_query") or state["query"]
        hits = retrieve_documents(
            active_query,
            user_groups=state.get("user_groups", ["all-employees"]),
            corpus=corpus,
            mode=mode,
            top_k=cfg.retrieval.top_k,
        )
        return {
            "loop_count": loop_num,
            "search_query": active_query,
            "retrieved_doc_ids": [h.doc.doc_id for h in hits],
            "retrieved_sources": [h.doc.source for h in hits],
            "retrieved_titles": [h.doc.title for h in hits],
        }

    def context_selection(state: GleanRagState) -> dict[str, Any]:
        docs_by_id = {d.doc_id: d for d in corpus}
        doc_ids = state.get("retrieved_doc_ids", [])
        retrieved_objs = [
            RetrievedDoc(doc=docs_by_id[did], rank=idx, score=1.0 / idx)
            for idx, did in enumerate(doc_ids, 1)
            if did in docs_by_id
        ]
        chosen = select_context(
            state.get("search_query") or state["query"],
            retrieved_objs,
            mode=mode,
            max_context_chars=cfg.retrieval.max_context_chars,
        )
        serialized: list[dict[str, Any]] = [
            {
                "index": s.index,
                "doc_id": s.doc_id,
                "source": s.source,
                "title": s.title,
                "author": s.author,
                "updated_at": s.updated_at,
                "snippet_id": s.snippet_id,
                "text": s.text,
            }
            for s in chosen
        ]
        total_chars = sum(len(s.text) for s in chosen)
        return {
            "selected_snippets": serialized,
            "selected_snippet_ids": [s.snippet_id for s in chosen],
            "selected_context_chars": total_chars,
        }

    def synthesize_answer(state: GleanRagState, config: RunnableConfig) -> dict[str, Any]:
        snippets = state.get("selected_snippets", [])
        loop_num = state.get("loop_count", 1)

        if mock:
            ans, wants_retry = _mock_synthesize(mode=mode, snippets=snippets, query=state["query"])
            return {"answer": ans, "needs_retry": wants_retry and loop_num < cfg.retrieval.max_loops}

        if not snippets:
            return {
                "answer": (
                    "I could not find any authorized workplace documents matching your request. "
                    "You may not have permission to access restricted records on this topic."
                ),
                "needs_retry": False,
            }

        llm = ChatOpenAI(model=model_name, temperature=0.0)
        if mode == "v1-legacy-search":
            context_block = "\n\n".join(
                f"Document {s['doc_id']} ({s['source']} — {s['title']}):\n{s['text']}"
                for s in snippets
            )
            system_msg = (
                "You are a workplace search assistant. Answer the user's question using the retrieved "
                "documents below. Mention the document IDs you used. If the documents do not seem to "
                "mention Slack or the exact date asked for, start your answer with 'NEED_MORE_SEARCH:' "
                "and still summarize what you found."
            )
        else:
            context_block = "\n\n".join(
                f"[{s['index']}] ({s['source']} | {s['title']} | author: {s['author']} | updated: {s['updated_at']}):\n{s['text']}"
                for s in snippets
            )
            system_msg = (
                "You are Glean Assistant, an enterprise RAG assistant.\n"
                "Rules:\n"
                "1. Answer concisely and accurately using ONLY the numbered snippets below.\n"
                "2. Attach inline bracketed citations like [1] or [1][2] right after every factual claim, "
                "citing ALL distinct relevant snippets that contribute facts to your answer.\n"
                "3. Never expose raw internal document IDs (such as DOC-01) or malformed brackets.\n"
                "4. If the retrieved snippets do not contain authorized information answering the question, "
                "state clearly that no authorized documents were found without guessing."
            )

        resp = llm.invoke(
            [
                ("system", system_msg),
                ("human", f"User query: {state['query']}\n\nRetrieved Context:\n{context_block}"),
            ],
            config=config,
        )
        raw_text = str(resp.content).strip()
        needs_retry = (
            mode == "v1-legacy-search"
            and loop_num < cfg.retrieval.max_loops
            and raw_text.startswith("NEED_MORE_SEARCH:")
        )
        cleaned = re.sub(r"^NEED_MORE_SEARCH:\s*", "", raw_text).strip()
        return {"answer": cleaned, "needs_retry": needs_retry}

    def refine_query(state: GleanRagState) -> dict[str, Any]:
        refined = f"{state['query']} thread announcement update"
        return {"search_query": refined}

    def route_after_answer(state: GleanRagState) -> str:
        if state.get("needs_retry"):
            return "refine_query"
        return END

    builder = StateGraph(GleanRagState)  # ty: ignore[invalid-argument-type]
    builder.add_node("document_retrieval", document_retrieval)
    builder.add_node("context_selection", context_selection)
    builder.add_node("synthesize_answer", synthesize_answer)
    builder.add_node("refine_query", refine_query)
    builder.add_edge(START, "document_retrieval")
    builder.add_edge("document_retrieval", "context_selection")
    builder.add_edge("context_selection", "synthesize_answer")
    builder.add_conditional_edges(
        "synthesize_answer",
        route_after_answer,
        {"refine_query": "refine_query", END: END},
    )
    builder.add_edge("refine_query", "document_retrieval")
    return builder.compile()


def _optional_uuid(name: str) -> uuid.UUID | None:
    raw = os.environ.get(name, "").strip()
    return uuid.UUID(raw) if raw else None


def main() -> None:
    """Worker-compatible entrypoint (handles Kitaru replays and direct single-query runs)."""
    load_env()
    parser = argparse.ArgumentParser(description="Run Glean Enterprise Search RAG agent (LangGraph + Kitaru).")
    parser.add_argument(
        "--mode",
        choices=["v1-legacy-search", "v2-enterprise-search"],
        default="v2-enterprise-search",
    )
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--query-id", default=None)
    args = parser.parse_args()

    cfg = load_config()
    graph = build_glean_graph(mode=args.mode, config=cfg, mock=args.mock)

    if os.environ.get("KITARU_TASK_ID"):
        runner = KitaruGraphRunner(graph)
        result = runner.invoke({"query_id": "replay", "query": "replay", "user_groups": ["all-employees"]})
        print(json.dumps(result, default=str))
        return

    queries = load_eval_queries()
    q = next((item for item in queries if item.query_id == args.query_id), queries[0])
    payload: GleanRagState = {
        "query_id": q.query_id,
        "query": q.query,
        "user_groups": q.user_groups,
    }
    agent_id = _optional_uuid("KITARU_AGENT_ID")
    agent_version_id = _optional_uuid("KITARU_AGENT_VERSION_ID")
    if agent_id or agent_version_id:
        runner = KitaruGraphRunner(
            graph,
            agent_id=agent_id,
            agent_version_id=agent_version_id,
            session_name=f"glean-{args.mode}-{q.query_id}",
        )
        result = runner.invoke(payload)
    else:
        result = graph.invoke(payload)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
