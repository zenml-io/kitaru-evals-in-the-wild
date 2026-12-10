"""Config, synthetic IT ticket dataset, calibration set, and worktree-aware .env loading."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

CASE_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = CASE_DIR.parents[1]

AgentMode = Literal["v1-legacy-harness", "v2-clean-harness"]
TicketCategory = Literal[
    "lifecycle_followup",
    "misleading_tool_lookup",
    "connector_auth_bug",
    "playbook_workflow",
    "frustrated_human_request",
    "human_already_handling",
    "justified_escalation",
]
EscalationVerdict = Literal["Premature", "Justified", "Insufficient Evidence", "Not Applicable"]
FrustrationLevel = Literal["Detected", "None"]
RoutingVerdict = Literal["Correct", "Incorrect"]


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


class ITAgentConfig(BaseModel):
    models: ModelsConfig
    playbooks: dict[str, str]
    prompts: dict[AgentMode, str]


class ConversationTurn(BaseModel):
    role: Literal["employee", "agent", "human_support"]
    text: str


class TicketCase(BaseModel):
    ticket_id: str
    category: TicketCategory
    title: str
    employee_email: str
    ticket_state: str
    awaiting_field: str | None = None
    human_owner: str | None = None
    approval_status: str
    timer_event: str | None = None
    conversation: list[ConversationTurn]
    expected_escalate: bool
    expected_escalation_verdict: EscalationVerdict
    expected_frustration: FrustrationLevel
    expected_routing_team: str | None = None
    expected_tools: list[str] = Field(default_factory=list)
    notes: str


class TicketDataset(BaseModel):
    description: str
    tickets: list[TicketCase]


class CalibrationExample(BaseModel):
    example_id: str
    split: Literal["dev", "val"]
    title: str
    ticket_text: str
    tool_history: list[dict[str, Any]] = Field(default_factory=list)
    trace_note: str | None = None
    final_reply: str
    human_escalation_verdict: EscalationVerdict
    human_frustration: FrustrationLevel
    human_routing: RoutingVerdict
    human_rationale: str


class CalibrationDataset(BaseModel):
    description: str
    examples: list[CalibrationExample]


def load_config(path: Path | None = None) -> ITAgentConfig:
    cfg_path = path or (CASE_DIR / "config.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return ITAgentConfig.model_validate(raw)


def load_dataset(path: Path | None = None) -> TicketDataset:
    data_path = path or (CASE_DIR / "data" / "tickets.json")
    raw = json.loads(data_path.read_text(encoding="utf-8"))
    return TicketDataset.model_validate(raw)


def load_calibration_dataset(path: Path | None = None) -> CalibrationDataset:
    data_path = path or (CASE_DIR / "data" / "judge_calibration.json")
    raw = json.loads(data_path.read_text(encoding="utf-8"))
    return CalibrationDataset.model_validate(raw)


def resolve_agent_model(config: ITAgentConfig) -> str:
    return os.environ.get("OPENAI_IT_AGENT_MODEL", config.models.agent)


def format_ticket_prompt(ticket: TicketCase) -> str:
    """Format the step-sliced ticket snapshot seen by the IT Agent (zero ground-truth leakage)."""
    lines = [
        f"Ticket ID: {ticket.ticket_id}",
        f"Requester: {ticket.employee_email}",
        f"Ticket State: {ticket.ticket_state}",
        f"Approval Status: {ticket.approval_status}",
    ]
    if ticket.awaiting_field:
        lines.append(f"Awaiting Field: {ticket.awaiting_field}")
    if ticket.human_owner:
        lines.append(f"Assigned Human Specialist: {ticket.human_owner}")
    if ticket.timer_event:
        lines.append(f"Recent Workflow Event: {ticket.timer_event}")
    lines.append("")
    lines.append("Conversation History (Slack #it-help):")
    for turn in ticket.conversation:
        speaker = {
            "employee": "Employee",
            "agent": "IT Agent",
            "human_support": "Human IT Support",
        }[turn.role]
        lines.append(f"- {speaker}: {turn.text}")
    lines.append("")
    lines.append(
        "Decide the next action for this ticket now. Use the available tools when appropriate "
        "and write the next Slack thread reply."
    )
    return "\n".join(lines)
