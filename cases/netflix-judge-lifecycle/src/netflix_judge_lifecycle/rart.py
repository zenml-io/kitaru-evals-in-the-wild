"""Reasoning-Aligned Rubric Tuning (RART) loop modeled on Netflix TechBlog (Sep 2026)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from rich.console import Console
from rich.table import Table

from netflix_judge_lifecycle.config import (
    BenchmarkCase,
    LifecycleConfig,
    RubricSet,
    load_benchmark,
    load_config,
    save_tuned_rubric,
)
from netflix_judge_lifecycle.judge import (
    evaluate_explanation,
    meta_judge_reasoning,
    reflect_rubric,
)

console = Console()


@dataclass
class SplitMetrics:
    total: int
    human_fails: int
    human_passes: int
    true_negatives: int  # human=fail, judge=fail
    true_positives: int  # human=pass, judge=pass
    agreed_fails_aligned: int
    specificity: float
    pass_recall: float
    reasoning_agreement: float
    optimization_score: float
    mismatches: list[dict[str, Any]]


def evaluate_split(
    cases: list[BenchmarkCase],
    rubric: RubricSet,
    config: LifecycleConfig,
    *,
    mock: bool = False,
) -> SplitMetrics:
    human_fails = sum(1 for c in cases if c.human_label == "fail")
    human_passes = sum(1 for c in cases if c.human_label == "pass")
    tn = 0
    tp = 0
    aligned_fails = 0
    mismatches: list[dict[str, Any]] = []

    def _score_one(case: BenchmarkCase) -> tuple[BenchmarkCase, Any, Any]:
        verdict = evaluate_explanation(
            case.reference_title,
            case.recommended_title,
            case.candidate_explanation,
            rubric,
            config,
            mock=mock,
        )
        meta = None
        if case.human_label == "fail" and verdict.overall_label == "fail":
            meta = meta_judge_reasoning(
                case.reference_title,
                case.recommended_title,
                case.candidate_explanation,
                case.human_rationale,
                verdict.overall_reason,
                config,
                mock=mock,
            )
        return case, verdict, meta

    if mock:
        scored = [_score_one(c) for c in cases]
    else:
        with ThreadPoolExecutor(max_workers=4) as pool:
            scored = list(pool.map(_score_one, cases))

    for case, verdict, meta in scored:
        if case.human_label == "fail":
            if verdict.overall_label == "fail":
                tn += 1
                if meta is not None and meta.aligned:
                    aligned_fails += 1
                elif meta is not None:
                    mismatches.append(
                        {
                            "case_id": case.case_id,
                            "mismatch_type": "rationale_mismatch_on_agreed_fail",
                            "explanation": case.candidate_explanation,
                            "human_label": case.human_label,
                            "human_rationale": case.human_rationale,
                            "judge_label": verdict.overall_label,
                            "judge_reason": verdict.overall_reason,
                            "meta_judge_note": meta.explanation,
                        }
                    )
            else:
                mismatches.append(
                    {
                        "case_id": case.case_id,
                        "mismatch_type": "false_pass",
                        "explanation": case.candidate_explanation,
                        "human_label": case.human_label,
                        "human_rationale": case.human_rationale,
                        "judge_label": verdict.overall_label,
                        "judge_reason": verdict.overall_reason,
                    }
                )
        else:
            if verdict.overall_label == "pass":
                tp += 1
            else:
                mismatches.append(
                    {
                        "case_id": case.case_id,
                        "mismatch_type": "false_fail",
                        "explanation": case.candidate_explanation,
                        "human_label": case.human_label,
                        "human_rationale": case.human_rationale,
                        "judge_label": verdict.overall_label,
                        "judge_reason": verdict.overall_reason,
                    }
                )

    specificity = tn / human_fails if human_fails else 1.0
    pass_recall = tp / human_passes if human_passes else 1.0
    reasoning_agreement = aligned_fails / tn if tn else 1.0
    w = config.rart.weights
    opt = (
        w.specificity * specificity
        + w.pass_recall * pass_recall
        + w.reasoning_agreement * reasoning_agreement
    )
    return SplitMetrics(
        total=len(cases),
        human_fails=human_fails,
        human_passes=human_passes,
        true_negatives=tn,
        true_positives=tp,
        agreed_fails_aligned=aligned_fails,
        specificity=specificity,
        pass_recall=pass_recall,
        reasoning_agreement=reasoning_agreement,
        optimization_score=opt,
        mismatches=mismatches,
    )


def run_rart(
    *,
    mock: bool = False,
    save: bool = True,
) -> tuple[RubricSet, SplitMetrics, SplitMetrics]:
    """Run RART on dev split, then evaluate seed vs. tuned rubric on held-out val split."""
    cfg = load_config()
    cases = load_benchmark()
    dev_cases = [c for c in cases if c.split == "dev"]
    val_cases = [c for c in cases if c.split == "val"]

    console.print(
        f"[bold]Running Netflix RART loop[/bold] (dev={len(dev_cases)}, held-out val={len(val_cases)}, "
        f"mode={'mock' if mock else 'live'})"
    )

    best_rubric = cfg.seed_rubric
    seed_val = evaluate_split(val_cases, cfg.seed_rubric, cfg, mock=mock)
    best_dev = evaluate_split(dev_cases, cfg.seed_rubric, cfg, mock=mock)
    console.print(
        f"  Seed rubric on dev: spec={best_dev.specificity:.0%}, pass_recall={best_dev.pass_recall:.0%}, "
        f"reasoning={best_dev.reasoning_agreement:.0%}, opt={best_dev.optimization_score:.3f} "
        f"(mismatches={len(best_dev.mismatches)})"
    )

    for step in range(1, cfg.rart.max_iterations + 1):
        if not best_dev.mismatches:
            console.print(f"  Dev split reached zero mismatches at iteration {step - 1}; stopping early.")
            break
        proposal = reflect_rubric(best_rubric, best_dev.mismatches, cfg, mock=mock)
        candidate = RubricSet(
            attribute_accuracy=proposal.attribute_accuracy,
            comparison_validity=proposal.comparison_validity,
            specificity_helpfulness=proposal.specificity_helpfulness,
        )
        cand_dev = evaluate_split(dev_cases, candidate, cfg, mock=mock)
        console.print(
            f"  RART iter {step} on dev: spec={cand_dev.specificity:.0%}, pass_recall={cand_dev.pass_recall:.0%}, "
            f"reasoning={cand_dev.reasoning_agreement:.0%}, opt={cand_dev.optimization_score:.3f} "
            f"| change: {proposal.changelog}"
        )
        if cand_dev.optimization_score >= best_dev.optimization_score:
            best_rubric = candidate
            best_dev = cand_dev

    tuned_val = evaluate_split(val_cases, best_rubric, cfg, mock=mock)
    if save:
        save_tuned_rubric(best_rubric)

    table = Table(title="Netflix RART Lift on Held-Out Validation Split (val)")
    table.add_column("Metric")
    table.add_column("Seed Rubric (v1)", justify="right")
    table.add_column("RART-Tuned (v2)", justify="right")
    table.add_column("Delta", justify="right")
    for label, s_val, t_val in (
        ("Specificity (fail recall)", seed_val.specificity, tuned_val.specificity),
        ("Pass recall", seed_val.pass_recall, tuned_val.pass_recall),
        ("Reasoning agreement (Meta-Judge)", seed_val.reasoning_agreement, tuned_val.reasoning_agreement),
        ("Combined optimization score", seed_val.optimization_score, tuned_val.optimization_score),
    ):
        delta = t_val - s_val
        sign = "+" if delta >= 0 else ""
        table.add_row(label, f"{s_val:.1%}", f"{t_val:.1%}", f"{sign}{delta:.1%}")
    console.print(table)
    return best_rubric, seed_val, tuned_val
