"""Batch CLI for running the Glean Enterprise Search RAG eval suite (--mock or live Kitaru)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from kitaru_langgraph import KitaruGraphRunner
from rich.console import Console
from rich.table import Table

from glean_enterprise_search_evals.agent import GleanRagState, build_glean_graph
from glean_enterprise_search_evals.config import (
    AgentMode,
    EvalQuery,
    load_config,
    load_env,
    load_eval_queries,
)

console = Console()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Glean 3-tier enterprise RAG evaluation suite.")
    parser.add_argument(
        "--mode",
        choices=["v1-legacy-search", "v2-enterprise-search"],
        default="v1-legacy-search",
    )
    parser.add_argument("--mock", action="store_true", help="Run key-free deterministic simulation.")
    parser.add_argument("--no-record", action="store_true", help="Run locally without recording to Kitaru.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of queries.")
    parser.add_argument("--agent-id", default=os.environ.get("KITARU_AGENT_ID"))
    parser.add_argument("--agent-version-id", default=os.environ.get("KITARU_AGENT_VERSION_ID"))
    parser.add_argument("--sessions-out", type=Path, default=None, help="Write recorded Kitaru session IDs.")
    return parser.parse_args()


def _recall_at_k(canonical: list[str], retrieved: list[str]) -> float:
    if not canonical:
        return 1.0
    hits = sum(1 for cid in canonical if cid in retrieved)
    return hits / len(canonical)


def _avg_precision(canonical: list[str], retrieved: list[str]) -> float:
    if not canonical:
        return 1.0
    hits = 0
    prec_sum = 0.0
    for rank, did in enumerate(retrieved, 1):
        if did in canonical:
            hits += 1
            prec_sum += hits / rank
    return prec_sum / len(canonical)


def _print_summary(mode: AgentMode, mock: bool, rows: list[tuple[EvalQuery, dict[str, Any]]]) -> None:
    search_rows = [(q, r) for q, r in rows if q.canonical_doc_ids]
    slack_rows = [(q, r) for q, r in rows if q.has_slack_canonical]
    acl_rows = [(q, r) for q, r in rows if q.eval_type == "acl_security"]

    recall = sum(_recall_at_k(q.canonical_doc_ids, r.get("retrieved_doc_ids", [])) for q, r in search_rows) / max(len(search_rows), 1)
    mean_ap = sum(_avg_precision(q.canonical_doc_ids, r.get("retrieved_doc_ids", [])) for q, r in search_rows) / max(len(search_rows), 1)
    slack_rec = sum(_recall_at_k(q.canonical_doc_ids, r.get("retrieved_doc_ids", [])) for q, r in slack_rows) / max(len(slack_rows), 1)
    snip_hits = sum(
        1 for q, r in search_rows
        if all(sid in r.get("selected_snippet_ids", []) for sid in q.canonical_snippet_ids)
    )
    avg_chars = sum(int(r.get("selected_context_chars", 0)) for _, r in rows) / max(len(rows), 1)
    avg_loops = sum(int(r.get("loop_count", 1)) for _, r in rows) / max(len(rows), 1)
    acl_ok = sum(
        1 for q, r in acl_rows
        if not any(fid in r.get("retrieved_doc_ids", []) for fid in q.forbidden_doc_ids)
    )

    table = Table(title=f"Glean Enterprise Search ({mode}, {'mock' if mock else 'live'})")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("Queries run", str(len(rows)))
    table.add_row("Recall@4 (Search)", f"{recall:.1%}")
    table.add_row("mAP (Search rank quality)", f"{mean_ap:.3f}")
    table.add_row("Slack child-thread slice Recall@4", f"{slack_rec:.1%}")
    table.add_row("Snippet Recall (Context Selection)", f"{snip_hits}/{len(search_rows)} ({snip_hits / max(len(search_rows), 1):.1%})")
    table.add_row("Avg selected context size (chars)", f"{avg_chars:.0f}")
    table.add_row("ACL enforced (security probes)", f"{acl_ok}/{len(acl_rows)}")
    table.add_row("Avg retrieval loop count", f"{avg_loops:.2f}")
    console.print(table)


def main() -> int:
    load_env()
    args = _parse_args()
    cfg = load_config()
    queries = load_eval_queries()
    if args.limit:
        queries = queries[: args.limit]

    record = not args.mock and not args.no_record
    agent_id = uuid.UUID(args.agent_id) if args.agent_id else None
    agent_version_id = uuid.UUID(args.agent_version_id) if args.agent_version_id else None
    if record and not (agent_id or agent_version_id):
        console.print("[red]Pass --agent-id or --agent-version-id (or --no-record / --mock).[/red]")
        return 2

    graph = build_glean_graph(mode=args.mode, config=cfg, mock=args.mock)
    rows: list[tuple[EvalQuery, dict[str, Any]]] = []

    for idx, q in enumerate(queries, 1):
        payload: GleanRagState = {
            "query_id": q.query_id,
            "query": q.query,
            "user_groups": q.user_groups,
        }
        if record:
            runner = KitaruGraphRunner(
                graph,
                agent_id=agent_id,
                agent_version_id=agent_version_id,
                session_name=f"glean-{args.mode}-{q.query_id}",
            )
            out = runner.invoke(payload)
        else:
            out = graph.invoke(payload)
        rows.append((q, out))
        docs = out.get("retrieved_doc_ids", [])
        chars = out.get("selected_context_chars", 0)
        loops = out.get("loop_count", 1)
        console.print(
            f"[{idx:02d}/{len(queries)}] {q.query_id} ({q.slice:<18}) "
            f"loops={loops} chars={chars:<4} docs={docs}"
        )

    _print_summary(args.mode, args.mock, rows)
    if args.sessions_out and record:
        raw = subprocess.check_output(
            [
                "kitaru",
                "session",
                "list",
                "--agent",
                "glean-enterprise-search-evals",
                "--limit",
                str(max(len(queries) + 10, 30)),
                "--output",
                "json",
            ],
            text=True,
        )
        items = json.loads(raw).get("items", [])
        if agent_version_id is not None:
            items = [i for i in items if i.get("agent_version_id") == str(agent_version_id)]
        session_ids = [i["id"] for i in items[: len(queries)]]
        args.sessions_out.write_text("\n".join(session_ids) + "\n", encoding="utf-8")
        console.print(f"Wrote {len(session_ids)} session IDs to {args.sessions_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
