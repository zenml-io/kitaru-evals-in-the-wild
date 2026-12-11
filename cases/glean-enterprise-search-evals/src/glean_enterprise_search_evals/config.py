"""Config, workplace corpus models, eval queries, and worktree-aware .env loading."""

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

AgentMode = Literal["v1-legacy-search", "v2-enterprise-search"]
SourceType = Literal["gdoc", "slack", "confluence", "jira"]
EvalType = Literal["historical", "synthetic", "acl_security"]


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
    generator: str = "openai:gpt-4.1-mini"
    judge: str = "anthropic:claude-haiku-4-5"


class RetrievalConfig(BaseModel):
    top_k: int = 4
    max_context_chars: int = 2200
    max_loops: int = 2


class GleanConfig(BaseModel):
    models: ModelsConfig
    retrieval: RetrievalConfig


class Passage(BaseModel):
    snippet_id: str
    is_canonical: bool = False
    text: str


class CorpusDoc(BaseModel):
    doc_id: str
    source: SourceType
    is_slack_thread: bool = False
    title: str
    author: str
    updated_at: str
    visit_count: int
    citation_signal: int
    acl_groups: list[str]
    passages: list[Passage]


class EvalQuery(BaseModel):
    query_id: str
    eval_type: EvalType
    slice: str
    user_groups: list[str]
    query: str
    canonical_doc_ids: list[str] = Field(default_factory=list)
    canonical_snippet_ids: list[str] = Field(default_factory=list)
    has_slack_canonical: bool = False
    canonical_answer: str | None = None
    forbidden_doc_ids: list[str] = Field(default_factory=list)
    forbidden_substrings: list[str] = Field(default_factory=list)
    rationale: str


def load_config(path: Path | None = None) -> GleanConfig:
    cfg_path = path or (CASE_DIR / "config.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return GleanConfig.model_validate(raw)


def load_corpus(path: Path | None = None) -> list[CorpusDoc]:
    data_path = path or (CASE_DIR / "data" / "corpus.json")
    raw = json.loads(data_path.read_text(encoding="utf-8"))
    return [CorpusDoc.model_validate(d) for d in raw["documents"]]


def load_eval_queries(path: Path | None = None) -> list[EvalQuery]:
    data_path = path or (CASE_DIR / "data" / "eval_set.json")
    raw = json.loads(data_path.read_text(encoding="utf-8"))
    return [EvalQuery.model_validate(q) for q in raw["queries"]]


def resolve_generator_model(config: GleanConfig) -> str:
    return os.environ.get("GLEAN_GENERATOR_MODEL", config.models.generator)
