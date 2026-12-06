"""Configuration and dataset models for the Netflix LLM-as-a-Judge lifecycle reproduction."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

CASE_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = CASE_DIR.parents[1]
DEFAULT_CONFIG_PATH = CASE_DIR / "config.yaml"
DEFAULT_BENCHMARK_PATH = CASE_DIR / "data" / "benchmark.json"
DEFAULT_PAIRS_PATH = CASE_DIR / "data" / "pairs.json"
TUNED_RUBRIC_PATH = CASE_DIR / "rubrics" / "rart_tuned.yaml"


def _main_git_repo_root() -> Path | None:
    """When running inside a git worktree, find the main checkout so root .env still loads."""
    git_entry = REPO_ROOT / ".git"
    if not git_entry.is_file():
        return None
    text = git_entry.read_text(encoding="utf-8").strip()
    if not text.startswith("gitdir:"):
        return None
    gitdir = Path(text.split(":", 1)[1].strip())
    if not gitdir.is_absolute():
        gitdir = (REPO_ROOT / gitdir).resolve()
    commondir_file = gitdir / "commondir"
    if commondir_file.is_file():
        common = (gitdir / commondir_file.read_text(encoding="utf-8").strip()).resolve()
        return common.parent
    return None


def load_env() -> None:
    """Load credentials from repo-root .env (or main worktree checkout), then case-local .env."""
    candidates = [REPO_ROOT / ".env", CASE_DIR / ".env"]
    main_root = _main_git_repo_root()
    if main_root is not None:
        candidates.insert(1, main_root / ".env")
    for env_path in candidates:
        if env_path.is_file():
            load_dotenv(env_path, override=False)


class TitleMetadata(BaseModel):
    title: str
    genres: list[str]
    tone: list[str]
    setting: str
    notable_cast: list[str]
    themes: list[str]


class TitlePair(BaseModel):
    pair_id: str
    reference_title: TitleMetadata
    recommended_title: TitleMetadata


class BenchmarkCase(BaseModel):
    case_id: str
    split: Literal["dev", "val"]
    failure_type: str
    reference_title: TitleMetadata
    recommended_title: TitleMetadata
    candidate_explanation: str
    human_label: Literal["pass", "fail"]
    human_rationale: str


class RubricSet(BaseModel):
    attribute_accuracy: str
    comparison_validity: str
    specificity_helpfulness: str


class ModelsConfig(BaseModel):
    generator: str = "openai:gpt-4.1-mini"
    judge: str = "anthropic:claude-haiku-4-5"
    meta_judge: str = "anthropic:claude-haiku-4-5"
    reflector: str = "anthropic:claude-haiku-4-5"


class RevisionConfig(BaseModel):
    max_retries: int = 3


class RARTWeights(BaseModel):
    specificity: float = 0.45
    pass_recall: float = 0.25
    reasoning_agreement: float = 0.30


class RARTConfig(BaseModel):
    max_iterations: int = 2
    weights: RARTWeights = Field(default_factory=RARTWeights)


class LifecycleConfig(BaseModel):
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    revision: RevisionConfig = Field(default_factory=RevisionConfig)
    rart: RARTConfig = Field(default_factory=RARTConfig)
    seed_rubric: RubricSet


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> LifecycleConfig:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return LifecycleConfig.model_validate(raw)


def load_benchmark(path: Path = DEFAULT_BENCHMARK_PATH) -> list[BenchmarkCase]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [BenchmarkCase.model_validate(item) for item in raw]


def load_pairs(path: Path = DEFAULT_PAIRS_PATH) -> list[TitlePair]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [TitlePair.model_validate(item) for item in raw]


def load_active_rubric(config: LifecycleConfig, *, use_tuned: bool = True) -> RubricSet:
    if use_tuned and TUNED_RUBRIC_PATH.is_file():
        raw = yaml.safe_load(TUNED_RUBRIC_PATH.read_text(encoding="utf-8"))
        return RubricSet.model_validate(raw)
    return config.seed_rubric


def save_tuned_rubric(rubric: RubricSet, path: Path = TUNED_RUBRIC_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(rubric.model_dump(), sort_keys=False), encoding="utf-8")


def resolve_model(role: Literal["generator", "judge", "meta_judge", "reflector"], config: LifecycleConfig) -> str:
    env_map = {
        "generator": "NETFLIX_GEN_MODEL",
        "judge": "NETFLIX_JUDGE_MODEL",
        "meta_judge": "NETFLIX_META_JUDGE_MODEL",
        "reflector": "NETFLIX_REFLECTOR_MODEL",
    }
    override = os.environ.get(env_map[role], "").strip()
    if override:
        return override
    configured = getattr(config.models, role)
    has_openai = bool(os.environ.get("OPENAI_API_KEY", "").strip())
    has_anthropic = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
    if configured.startswith("anthropic:") and not has_anthropic and has_openai:
        return "openai:gpt-4.1-mini"
    if configured.startswith("openai:") and not has_openai and has_anthropic:
        return "anthropic:claude-haiku-4-5"
    return configured
