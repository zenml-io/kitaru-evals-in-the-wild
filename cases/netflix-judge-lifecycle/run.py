"""CLI runner for the Netflix Human-Grounded LLM-as-a-Judge Kitaru reproduction."""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import uuid
from pathlib import Path

from kitaru_pydantic_ai import KitaruAgent
from rich.console import Console
from rich.table import Table

from netflix_judge_lifecycle.agent import (
    AgentDeps,
    AgentMode,
    build_agent,
    format_pair_prompt,
)
from netflix_judge_lifecycle.config import (
    CASE_DIR,
    load_active_rubric,
    load_benchmark,
    load_config,
    load_env,
    load_pairs,
)
from netflix_judge_lifecycle.rart import run_rart

console = Console()


def sync_rubric_into_evaluator(rubric_dict: dict[str, str], version_tag: str = "v2-rart-tuned") -> Path:
    """Write the RART-tuned rubric into evaluators/judge_netflix.py as a versioned deployable artifact."""
    eval_path = CASE_DIR / "evaluators" / "judge_netflix.py"
    text = eval_path.read_text(encoding="utf-8")
    block = (
        f'RUBRIC_VERSION = "{version_tag}"\n'
        "ACTIVE_RUBRIC: dict[str, str] = {\n"
        f'    "attribute_accuracy": {rubric_dict["attribute_accuracy"]!r},\n'
        f'    "comparison_validity": {rubric_dict["comparison_validity"]!r},\n'
        f'    "specificity_helpfulness": {rubric_dict["specificity_helpfulness"]!r},\n'
        "}"
    )
    updated, count = re.subn(
        r'RUBRIC_VERSION = ".*?"\nACTIVE_RUBRIC: dict\[str, str\] = \{.*?\}',
        lambda _: block,
        text,
        count=1,
        flags=re.DOTALL,
    )
    if count != 1:
        raise RuntimeError("Could not locate ACTIVE_RUBRIC block in evaluators/judge_netflix.py")
    eval_path.write_text(updated, encoding="utf-8")
    return eval_path


async def _record_benchmark_sessions(
    agent_id: uuid.UUID,
    agent_version_id: uuid.UUID | None,
    split: str | None,
) -> list[str]:
    from kitaru.api_models.v1.session import (
        SessionCreateRequest,
        SessionOrigin,
        SessionStatus,
    )
    from kitaru.client import KitaruAPIClient

    cases = load_benchmark()
    if split:
        cases = [c for c in cases if c.split == split]

    session_ids: list[str] = []
    async with KitaruAPIClient() as client:
        for case in cases:
            created = await client.sessions.create(
                SessionCreateRequest(
                    agent_id=agent_id,
                    agent_version_id=agent_version_id,
                    origin=SessionOrigin.IMPORTED,
                    status=SessionStatus.COMPLETED,
                    name=f"netflix-benchmark-{case.split}-{case.case_id}",
                    external_id=case.case_id,
                    output_text_selector="/explanation",
                    inputs={
                        "case_id": case.case_id,
                        "reference_title": case.reference_title.model_dump(),
                        "recommended_title": case.recommended_title.model_dump(),
                    },
                    outputs={
                        "status": "served",
                        "explanation": case.candidate_explanation,
                        "revision_count": 0,
                    },
                    metadata={
                        "split": case.split,
                        "failure_type": case.failure_type,
                        "human_label": case.human_label,
                        "human_rationale": case.human_rationale,
                    },
                    imported_from="netflix-benchmark-json",
                )
            )
            session_ids.append(str(created.id))
            console.print(
                f"  Recorded [{case.split}] {case.case_id:<36} human={case.human_label:<4} -> {created.id}"
            )
    return session_ids


def run_generate(
    *,
    mode: AgentMode,
    limit: int | None,
    mock: bool,
    record: bool,
    agent_id: uuid.UUID | None,
    agent_version_id: uuid.UUID | None,
) -> None:
    cfg = load_config()
    rubric = load_active_rubric(cfg, use_tuned=True)
    pairs = load_pairs()[:limit] if limit else load_pairs()
    agent = build_agent(mode=mode, config=cfg, mock=mock)

    served = 0
    dropped = 0
    total_revisions = 0

    for idx, pair in enumerate(pairs, 1):
        deps = AgentDeps(config=cfg, rubric=rubric, mock=mock, max_retries=cfg.revision.max_retries)
        prompt = format_pair_prompt(pair)
        if record:
            wrapped = KitaruAgent(
                agent,
                agent_id=agent_id,
                agent_version_id=agent_version_id,
                session_name=f"netflix-{mode}-{pair.pair_id}",
            )
            result = wrapped.run_sync(prompt, deps=deps)
        else:
            result = agent.run_sync(prompt, deps=deps)

        out = result.output
        if out.status == "served":
            served += 1
        else:
            dropped += 1
        total_revisions += out.revision_count
        tag = "[green]SERVED[/green]" if out.status == "served" else "[yellow]DROPPED[/yellow]"
        preview = (out.explanation or "<dropped>")[:78]
        console.print(
            f"[{idx:02d}/{len(pairs):02d}] {pair.pair_id:<38} rev={out.revision_count} {tag}  {preview}"
        )

    table = Table(title=f"Netflix Explainer ({mode}, {'mock' if mock else 'live'})")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("Pairs run", str(len(pairs)))
    table.add_row("Served", f"{served}/{len(pairs)} ({served / len(pairs):.0%})")
    table.add_row("Dropped (gated)", f"{dropped}/{len(pairs)} ({dropped / len(pairs):.0%})")
    table.add_row("Avg revisions", f"{total_revisions / max(len(pairs), 1):.2f}")
    console.print(table)


def main() -> None:
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    load_env()
    parser = argparse.ArgumentParser(description="Netflix LLM-as-a-Judge Lifecycle CLI.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rart = sub.add_parser("rart", help="Run RART rubric tuning on dev split and verify lift on held-out val split.")
    p_rart.add_argument("--mock", action="store_true")
    p_rart.add_argument("--sync-evaluator", action="store_true", help="Write tuned rubric into evaluators/judge_netflix.py.")

    p_bench = sub.add_parser("benchmark", help="Record human-labeled benchmark sessions (dev/val) to Kitaru.")
    p_bench.add_argument("--agent-id", required=True)
    p_bench.add_argument("--agent-version-id", default=None)
    p_bench.add_argument("--split", choices=["dev", "val"], default=None)

    p_gen = sub.add_parser("generate", help="Run recommendation-explanation agent over data/pairs.json.")
    p_gen.add_argument("--mode", choices=["single-shot", "judge-gated-revise"], default="single-shot")
    p_gen.add_argument("--limit", type=int, default=None)
    p_gen.add_argument("--mock", action="store_true")
    p_gen.add_argument("--no-record", action="store_true")
    p_gen.add_argument("--agent-id", default=os.environ.get("KITARU_AGENT_ID"))
    p_gen.add_argument("--agent-version-id", default=os.environ.get("KITARU_AGENT_VERSION_ID"))

    args = parser.parse_args()

    if args.cmd == "rart":
        rubric, _, _ = run_rart(mock=args.mock, save=not args.mock)
        if args.sync_evaluator:
            path = sync_rubric_into_evaluator(rubric.model_dump())
            console.print(f"[green]Synced tuned rubric into {path}[/green]")
        return

    if args.cmd == "benchmark":
        ids = asyncio.run(
            _record_benchmark_sessions(
                uuid.UUID(args.agent_id),
                uuid.UUID(args.agent_version_id) if args.agent_version_id else None,
                args.split,
            )
        )
        console.print(f"[green]Recorded {len(ids)} benchmark sessions.[/green]")
        return

    record = not args.no_record
    agent_id = uuid.UUID(args.agent_id) if args.agent_id else None
    agent_version_id = uuid.UUID(args.agent_version_id) if args.agent_version_id else None
    if record and agent_id is None and agent_version_id is None:
        raise SystemExit("Pass --agent-version-id (or --agent-id) to record to Kitaru, or --no-record for local dry run.")
    run_generate(
        mode=args.mode,
        limit=args.limit,
        mock=args.mock,
        record=record,
        agent_id=agent_id,
        agent_version_id=agent_version_id,
    )


if __name__ == "__main__":
    main()
