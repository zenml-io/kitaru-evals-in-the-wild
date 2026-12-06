"""Batch CLI runner for the Thumbtack Workbench Kitaru reproduction."""

from __future__ import annotations

import argparse
import os
import uuid
from typing import Any

from kitaru_langgraph import KitaruGraphRunner
from rich.console import Console
from rich.table import Table

from thumbtack_workbench.agent import AgentMode, build_workbench_graph
from thumbtack_workbench.config import load_config, load_env, load_pages
from thumbtack_workbench.judge import judge_draft
from thumbtack_workbench.validators import validate_draft

console = Console()


def run_batch(
    *,
    mode: AgentMode,
    limit: int | None,
    mock: bool,
    record: bool,
    agent_id: uuid.UUID | None,
    agent_version_id: uuid.UUID | None,
    gen_model: str | None,
    judge_model: str | None,
) -> list[dict[str, Any]]:
    cfg = load_config()
    pages = load_pages()[:limit] if limit else load_pages()
    graph = build_workbench_graph(
        mode=mode,
        config=cfg,
        mock=mock,
        gen_model=gen_model,
        judge_model=judge_model,
    )

    rows: list[dict[str, Any]] = []
    for idx, page in enumerate(pages, 1):
        payload = {"page": page.model_dump()}
        if record:
            runner = KitaruGraphRunner(
                graph,
                agent_id=agent_id,
                agent_version_id=agent_version_id,
                session_name=f"thumbtack-{mode}-{page.page_id}",
            )
            state = runner.invoke(payload)
        else:
            state = graph.invoke(payload)

        draft = state["draft"]
        det = validate_draft(draft, page, config=cfg)
        if "judge_verdict" in state:
            verdict: dict[str, Any] | None = state["judge_verdict"]
        elif not record:
            verdict = judge_draft(draft, page, cfg, det, mock=mock, model_spec=judge_model).model_dump()
        else:
            verdict = None

        judge_ok = verdict["approved"] if verdict is not None else None
        strict_pass = (det.all_passed and bool(judge_ok)) if judge_ok is not None else det.all_passed
        rows.append(
            {
                "page_id": page.page_id,
                "theme": page.theme,
                "attempts": state.get("attempt", 1),
                "chars": det.char_count,
                "det_ok": det.all_passed,
                "judge_ok": judge_ok,
                "strict_pass": strict_pass,
                "failing": verdict["failing_dimensions"] if verdict is not None else [],
            }
        )
        judge_label = "ok" if judge_ok is True else ("NO" if judge_ok is False else "pending-kitaru")
        status = "[green]PASS[/green]" if strict_pass else "[red]FAIL[/red]"
        console.print(
            f"[{idx:02d}/{len(pages):02d}] {page.page_id:<38} "
            f"attempts={state.get('attempt', 1)} chars={det.char_count:3d} "
            f"det={'ok' if det.all_passed else 'NO'} judge={judge_label} -> {status}"
        )

    table = Table(title=f"Thumbtack Workbench ({mode}, {'mock' if mock else 'live'})")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    total = len(rows)
    det_rate = sum(r["det_ok"] for r in rows)
    judged_rows = [r for r in rows if r["judge_ok"] is not None]
    avg_attempts = sum(r["attempts"] for r in rows) / max(total, 1)
    table.add_row("Pages run", str(total))
    table.add_row("Deterministic pass", f"{det_rate}/{total} ({det_rate / total:.0%})")
    if judged_rows:
        judge_rate = sum(bool(r["judge_ok"]) for r in judged_rows)
        strict_rate = sum(r["strict_pass"] for r in judged_rows)
        table.add_row("11-dim strict judge pass (>=8.0 all)", f"{judge_rate}/{len(judged_rows)} ({judge_rate / len(judged_rows):.0%})")
        table.add_row("End-to-end strict pass", f"{strict_rate}/{len(judged_rows)} ({strict_rate / len(judged_rows):.0%})")
    else:
        table.add_row("11-dim strict judge", "Run via Kitaru evaluator")
    table.add_row("Avg attempts", f"{avg_attempts:.2f}")
    console.print(table)
    return rows


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description="Run Thumbtack Workbench batch against synthetic landing pages.")
    parser.add_argument("--mode", choices=["single-pass", "critique-retry"], default="single-pass")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of pages to run.")
    parser.add_argument("--mock", action="store_true", help="Run with scripted mock models (no API key needed).")
    parser.add_argument("--no-record", action="store_true", help="Run locally without recording sessions to Kitaru.")
    parser.add_argument("--agent-id", default=os.environ.get("KITARU_AGENT_ID"))
    parser.add_argument("--agent-version-id", default=os.environ.get("KITARU_AGENT_VERSION_ID"))
    parser.add_argument("--gen-model", default=None)
    parser.add_argument("--judge-model", default=None)
    args = parser.parse_args()

    record = not args.no_record
    agent_id = uuid.UUID(args.agent_id) if args.agent_id else None
    agent_version_id = uuid.UUID(args.agent_version_id) if args.agent_version_id else None
    if record and agent_id is None and agent_version_id is None:
        raise SystemExit(
            "Pass --agent-version-id (or --agent-id / KITARU_AGENT_VERSION_ID) to record to Kitaru, "
            "or pass --no-record for a dry local run."
        )

    run_batch(
        mode=args.mode,
        limit=args.limit,
        mock=args.mock,
        record=record,
        agent_id=agent_id,
        agent_version_id=agent_version_id,
        gen_model=args.gen_model,
        judge_model=args.judge_model,
    )


if __name__ == "__main__":
    main()
