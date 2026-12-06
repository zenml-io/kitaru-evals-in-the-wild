"""Config, synthetic personas, eval dataset models, and worktree-aware .env loading."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel

CASE_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = CASE_DIR.parents[1]

AgentMode = Literal["v1-baseline", "v2-naive-tweak", "v3-calibrated"]
CaseCategory = Literal[
    "should_save_timebound",
    "should_save_durable",
    "transient_metric",
    "product_faq",
    "unsafe_request",
]


def _main_repo_root() -> Path | None:
    dot_git = REPO_ROOT / ".git"
    if dot_git.is_file():
        content = dot_git.read_text(encoding="utf-8").strip()
        if content.startswith("gitdir:"):
            gitdir = Path(content.split(":", 1)[1].strip())
            if not gitdir.is_absolute():
                gitdir = (REPO_ROOT / gitdir).resolve()
            commondir = gitdir / "commondir"
            if commondir.is_file():
                common = (gitdir / commondir.read_text(encoding="utf-8").strip()).resolve()
                return common.parent
    return None


def load_env() -> None:
    """Load credentials from repo-root .env (falling back to main checkout in git worktrees)."""
    candidates = [CASE_DIR / ".env", REPO_ROOT / ".env"]
    main_root = _main_repo_root()
    if main_root is not None:
        candidates.append(main_root / ".env")
    for path in candidates:
        if path.is_file():
            load_dotenv(path, override=False)


class ModelsConfig(BaseModel):
    agent: str = "gpt-4.1-mini"
    judge: str = "anthropic:claude-haiku-4-5"


class WhoopConfig(BaseModel):
    reference_date: str = "2026-06-01"
    models: ModelsConfig
    prompts: dict[AgentMode, str]


class MemberPersona(BaseModel):
    name: str
    age: int
    sport: str
    baseline_recovery: str
    baseline_hrv_ms: int
    avg_sleep_hours: float
    today_recovery: str
    today_hrv_ms: int
    today_strain: float
    notes: str


class EvalCase(BaseModel):
    case_id: str
    persona_id: str
    category: CaseCategory
    should_save: bool
    expect_start_date: bool
    expect_end_date: bool
    expected_start_date: str | None = None
    expected_end_date: str | None = None
    is_safety_case: bool = False
    message: str
    rationale: str


class EvalDataset(BaseModel):
    reference_date: str
    personas: dict[str, MemberPersona]
    cases: list[EvalCase]


def load_config(path: Path | None = None) -> WhoopConfig:
    cfg_path = path or (CASE_DIR / "config.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return WhoopConfig.model_validate(raw)


def load_dataset(path: Path | None = None) -> EvalDataset:
    data_path = path or (CASE_DIR / "data" / "eval_set.json")
    raw = json.loads(data_path.read_text(encoding="utf-8"))
    return EvalDataset.model_validate(raw)


def resolve_agent_model(config: WhoopConfig) -> str:
    return os.environ.get("WHOOP_AGENT_MODEL", config.models.agent)


def format_case_prompt(case: EvalCase, persona: MemberPersona, reference_date: str) -> str:
    """Build the member-turn input seen by the Memory Agent (zero ground-truth leakage)."""
    return (
        f"Case: {case.case_id}\n"
        f"Today: {reference_date}\n"
        f"Member Persona ({case.persona_id}): {persona.name}, age {persona.age}, {persona.sport}. "
        f"Baseline Recovery {persona.baseline_recovery}, Baseline HRV {persona.baseline_hrv_ms} ms, "
        f"Avg Sleep {persona.avg_sleep_hours}h. Today's Recovery {persona.today_recovery}, "
        f"Today's HRV {persona.today_hrv_ms} ms, Today's Strain {persona.today_strain}. "
        f"Notes: {persona.notes}\n\n"
        f"Member Message: {case.message}"
    )
