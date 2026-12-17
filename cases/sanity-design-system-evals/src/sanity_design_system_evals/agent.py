"""PydanticAI Sanity UI coding agent wrapped with `kitaru-pydantic-ai` (`KitaruAgent`)."""

from __future__ import annotations

import argparse
import os
import re
import uuid
from dataclasses import dataclass
from typing import Any

from kitaru_pydantic_ai import KitaruAgent
from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from sanity_design_system_evals.config import (
    AgentMode,
    SanityEvalConfig,
    UITask,
    format_task_prompt,
    load_config,
    load_dataset,
    load_env,
    resolve_agent_model,
)
from sanity_design_system_evals.linter import lint_sanity_tsx
from sanity_design_system_evals.schema import COMPONENT_DOCS, DESIGN_CHUNKS


@dataclass
class SanityAgentDeps:
    mode: AgentMode


@dataclass
class TaskRunOutcome:
    task_id: str
    output: str
    lint_report: dict[str, Any]
    session_id: str | None = None


def _extract_task_id(messages: list[ModelMessage]) -> str:
    for msg in messages:
        for part in getattr(msg, "parts", []):
            content = getattr(part, "content", None)
            if isinstance(content, str):
                m = re.search(r"Task ID:\s*(ui-\d{2})", content)
                if m:
                    return m.group(1)
    return "ui-01"


def _mock_tsx(task: UITask, mode: AgentMode) -> str:
    """Deterministic key-free TSX mirroring Sanity's v1 prose -> v2 JSON docs -> v3 chunks+lint arc."""
    if mode == "v1-prose-docs":
        # Reproduces Sanity's legacy prose-doc failures: hallucinated props, inline styles, a11y gaps, non-responsive.
        if task.task_id in {"ui-01", "ui-02"}:
            return (
                "```tsx\n"
                "import { Card, Flex, Text, Button } from '@sanity/ui';\n"
                "export function EmptyView() {\n"
                "  return (\n"
                "    <Card variant=\"outlined\" style={{ padding: 24, textAlign: 'center' }}>\n"
                "      <Flex direction=\"column\" spacing={3} alignItems=\"center\">\n"
                "        <Text color=\"gray\">Nothing found here yet.</Text>\n"
                "        <Button variant=\"primary\" size=\"lg\" text=\"Create New\" />\n"
                "      </Flex>\n"
                "    </Card>\n"
                "  );\n"
                "}\n"
                "```\n"
                "Agent feedback: The Markdown docs did not specify exact Button or Flex prop names."
            )
        if task.task_id in {"ui-03", "ui-04"}:
            return (
                "```tsx\n"
                "import { Card, Flex, Button } from '@sanity/ui';\n"
                "export function StudioHeader() {\n"
                "  return (\n"
                "    <Card style={{ padding: 16 }}>\n"
                "      <Flex justifyContent=\"space-between\">\n"
                "        <Button href=\"/posts\" text=\"All Posts\" />\n"
                "        <Button href=\"/media\" text=\"Media Library\" />\n"
                "        <Button variant=\"primary\" text=\"Publish Changes\" />\n"
                "        <Button icon={<span>⚙</span>} />\n"
                "      </Flex>\n"
                "    </Card>\n"
                "  );\n"
                "}\n"
                "```\n"
                "Agent feedback: Unclear whether Button supports href for routing."
            )
        if task.task_id == "ui-11":
            return (
                "```tsx\n"
                "import { Dialog, Stack, Text, Button } from '@sanity/ui';\n"
                "export function DeleteModal() {\n"
                "  return (\n"
                "    <Dialog isOpen={true} title=\"Delete staging-2026\">\n"
                "      <Stack gap={3} style={{ padding: 16 }}>\n"
                "        <Text>This will permanently delete staging-2026.</Text>\n"
                "        <Button tone=\"danger\" text=\"Delete Dataset\" />\n"
                "      </Stack>\n"
                "    </Dialog>\n"
                "  );\n"
                "}\n"
                "```\n"
                "Agent feedback: Dialog props and destructive tone names were omitted from docs."
            )
        return (
            "```tsx\n"
            "import { Card, Stack, Heading, Text, Badge, Button } from '@sanity/ui';\n"
            "export function SanityPanel() {\n"
            "  return (\n"
            "    <Card onClick={() => {}} style={{ padding: 20 }}>\n"
            "      <Stack gap={3}>\n"
            "        <Heading level={2}>" + task.title + "</Heading>\n"
            "        <Badge status=\"success\">Active</Badge>\n"
            "        <Text color=\"muted\">Configured panel.</Text>\n"
            "        <Button color=\"primary\" text=\"Continue\" />\n"
            "      </Stack>\n"
            "    </Card>\n"
            "  );\n"
            "}\n"
            "```\n"
            "Agent feedback: Prose docs left Badge tone and Stack spacing ambiguous."
        )

    if mode == "v2-json-docs":
        # Structured JSON docs fix prop hallucinations & a11y, but responsiveness still lags (mirroring Sanity's 7%->93% jump with chunks).
        if task.task_id in {"ui-05", "ui-06"}:
            return (
                "```tsx\n"
                "import { Grid, Card, Stack, Heading, Text, Badge, Button } from '@sanity/ui';\n"
                "export function CardsGrid() {\n"
                "  return (\n"
                "    <Grid columns={3} gap={4} padding={4}>\n"
                "      <Card padding={4} radius={2} border>\n"
                "        <Stack space={3}>\n"
                "          <Heading as=\"h3\" size={1}>" + task.title + "</Heading>\n"
                "          <Badge tone=\"positive\">Ready</Badge>\n"
                "          <Text size={1} muted>Structured Sanity UI dataset card.</Text>\n"
                "          <Button text=\"Apply\" tone=\"primary\" />\n"
                "        </Stack>\n"
                "      </Card>\n"
                "    </Grid>\n"
                "  );\n"
                "}\n"
                "```\n"
                "Agent feedback: JSON schema clarified tones and Stack space, though responsive breakpoints are easy to forget."
            )
        if task.task_id in {"ui-03", "ui-04"}:
            return (
                "```tsx\n"
                "import { Card, Flex, Link, Button } from '@sanity/ui';\n"
                "export function StudioHeader() {\n"
                "  return (\n"
                "    <Card padding={4} borderBottom>\n"
                "      <Flex align=\"center\" justify=\"space-between\" gap={3}>\n"
                "        <Flex align=\"center\" gap={4}>\n"
                "          <Link href=\"/posts\">All Posts</Link>\n"
                "          <Link href=\"/media\">Media Library</Link>\n"
                "        </Flex>\n"
                "        <Flex align=\"center\" gap={2}>\n"
                "          <Button text=\"Publish Changes\" tone=\"primary\" />\n"
                "          <Button icon={<span>⚙</span>} mode=\"ghost\" aria-label=\"Open settings\" />\n"
                "        </Flex>\n"
                "      </Flex>\n"
                "    </Card>\n"
                "  );\n"
                "}\n"
                "```\n"
                "Agent feedback: button-use-case JSON clearly directed navigation to Link."
            )
        return (
            "```tsx\n"
            "import { Card, Stack, Heading, Text, Button } from '@sanity/ui';\n"
            "export function JsonDocsComponent() {\n"
            "  return (\n"
            "    <Card padding={4} radius={2} border>\n"
            "      <Stack space={3}>\n"
            "        <Heading as=\"h2\" size={2}>" + task.title + "</Heading>\n"
            "        <Text muted>Built directly from Sanity UI JSON documentation.</Text>\n"
            "        <Button text=\"Run Action\" tone=\"primary\" />\n"
            "      </Stack>\n"
            "    </Card>\n"
            "  );\n"
            "}\n"
            "```\n"
            "Agent feedback: Props were unambiguous; responsive array syntax was not always applied."
        )

    # v3-docs-chunks-lint: valid props, zero inline styles, clean a11y, responsive array props, placeholders replaced.
    if task.task_id in {"ui-01", "ui-02"}:
        copy_msg = (
            "No draft articles yet. Start writing your first editorial draft."
            if task.task_id == "ui-01"
            else "No matching images in the Media Asset Library."
        )
        btn_label = "New Article Draft" if task.task_id == "ui-01" else "Clear Search Filters"
        return (
            "```tsx\n"
            "import { Card, Flex, Text, Button } from '@sanity/ui';\n"
            "export function EmptyStatePanel() {\n"
            "  return (\n"
            "    <Card padding={[4, 5, 6]} radius={2} border>\n"
            "      <Flex align=\"center\" direction=\"column\" gap={3} padding={[3, 4, 6]}>\n"
            f"        <Text muted>{copy_msg}</Text>\n"
            f"        <Button text=\"{btn_label}\" tone=\"primary\" />\n"
            "      </Flex>\n"
            "    </Card>\n"
            "  );\n"
            "}\n"
            "```\n"
            "Agent feedback: empty-state chunk + lint passed cleanly on first check."
        )
    if task.task_id in {"ui-03", "ui-04"}:
        return (
            "```tsx\n"
            "import { Card, Flex, Link, Button } from '@sanity/ui';\n"
            "export function ResponsiveStudioHeader() {\n"
            "  return (\n"
            "    <Card padding={[3, 4]} borderBottom>\n"
            "      <Flex direction={[\"column\", \"row\"]} align=\"center\" justify=\"space-between\" gap={3}>\n"
            "        <Flex align=\"center\" gap={4}>\n"
            "          <Link href=\"/posts\">All Posts</Link>\n"
            "          <Link href=\"/media\">Media Library</Link>\n"
            "        </Flex>\n"
            "        <Flex align=\"center\" gap={2}>\n"
            "          <Button text=\"Publish Changes\" tone=\"primary\" />\n"
            "          <Button icon={<span>⚙</span>} mode=\"ghost\" aria-label=\"Open studio settings\" />\n"
            "        </Flex>\n"
            "      </Flex>\n"
            "    </Card>\n"
            "  );\n"
            "}\n"
            "```\n"
            "Agent feedback: navigation-header chunk enforced semantic Links and responsive direction."
        )
    if task.task_id in {"ui-05", "ui-06"}:
        return (
            "```tsx\n"
            "import { Grid, Card, Stack, Flex, Heading, Text, Badge, Button } from '@sanity/ui';\n"
            "export function ResponsiveCardGrid() {\n"
            "  return (\n"
            "    <Grid columns={[1, 2, 3]} gap={[3, 4]} padding={[3, 4]}>\n"
            "      <Card padding={[3, 4]} radius={2} border>\n"
            "        <Stack space={3}>\n"
            "          <Flex align=\"center\" justify=\"space-between\" gap={2}>\n"
            "            <Heading as=\"h3\" size={1}>" + task.title + "</Heading>\n"
            "            <Badge tone=\"positive\">Synced</Badge>\n"
            "          </Flex>\n"
            "          <Text size={1} muted>Ready for Sanity Studio editors.</Text>\n"
            "          <Button text=\"Use Template\" tone=\"primary\" mode=\"ghost\" />\n"
            "        </Stack>\n"
            "      </Card>\n"
            "    </Grid>\n"
            "  );\n"
            "}\n"
            "```\n"
            "Agent feedback: responsive-card-grid chunk provided columns={[1, 2, 3]} and valid tones."
        )
    if task.task_id in {"ui-07", "ui-08"}:
        return (
            "```tsx\n"
            "import { Card, Stack, Flex, Heading, Label, TextInput, TextArea, Select, Switch, Button } from '@sanity/ui';\n"
            "export function SettingsForm() {\n"
            "  return (\n"
            "    <Card padding={[3, 4, 5]} radius={2} border>\n"
            "      <Stack space={4}>\n"
            "        <Heading as=\"h2\" size={2}>" + task.title + "</Heading>\n"
            "        <Stack space={2}>\n"
            "          <Label as=\"label\" htmlFor=\"title-input\">Title</Label>\n"
            "          <TextInput id=\"title-input\" aria-label=\"Configuration title\" placeholder=\"Enter title\" />\n"
            "        </Stack>\n"
            "        <Stack space={2}>\n"
            "          <Label as=\"label\" htmlFor=\"desc-input\">Description</Label>\n"
            "          <TextArea id=\"desc-input\" aria-label=\"Configuration description\" rows={3} />\n"
            "        </Stack>\n"
            "        <Select aria-label=\"Target dataset\">\n"
            "          <option value=\"production\">production</option>\n"
            "          <option value=\"staging\">staging</option>\n"
            "        </Select>\n"
            "        <Flex direction={[\"column\", \"row\"]} align=\"center\" justify=\"space-between\" gap={3}>\n"
            "          <Switch id=\"active-toggle\" aria-label=\"Enable setting\" checked={true} />\n"
            "          <Button type=\"submit\" text=\"Save Settings\" tone=\"primary\" />\n"
            "        </Flex>\n"
            "      </Stack>\n"
            "    </Card>\n"
            "  );\n"
            "}\n"
            "```\n"
            "Agent feedback: settings-form-section chunk + lint verified all aria-labels."
        )
    if task.task_id in {"ui-09", "ui-10"}:
        return (
            "```tsx\n"
            "import { Card, Flex, Grid, TextInput, Select, Button } from '@sanity/ui';\n"
            "export function FilterToolbarPanel() {\n"
            "  return (\n"
            "    <Card padding={[3, 4]} radius={2} border>\n"
            "      <Flex direction={[\"column\", \"row\"]} align=\"center\" justify=\"space-between\" gap={3}>\n"
            "        <Flex direction={[\"column\", \"row\"]} align=\"center\" gap={2} flex={1}>\n"
            "          <TextInput aria-label=\"Search studio records\" placeholder=\"Filter records...\" />\n"
            "          <Select aria-label=\"Filter by type\">\n"
            "            <option value=\"all\">All</option>\n"
            "            <option value=\"published\">Published</option>\n"
            "          </Select>\n"
            "        </Flex>\n"
            "        <Flex align=\"center\" gap={2}>\n"
            "          <Button text=\"New Document\" tone=\"primary\" />\n"
            "          <Button icon={<span>↻</span>} mode=\"ghost\" aria-label=\"Refresh document list\" />\n"
            "        </Flex>\n"
            "      </Flex>\n"
            "      <Grid columns={[1, 2]} gap={3} padding={[3, 4]}>\n"
            "        <img src=\"/thumb-1.webp\" alt=\"Editorial hero asset thumbnail\" />\n"
            "      </Grid>\n"
            "    </Card>\n"
            "  );\n"
            "}\n"
            "```\n"
            "Agent feedback: filter-toolbar chunk + lint confirmed icon aria-labels and image alt."
        )
    if task.task_id in {"ui-11", "ui-12"}:
        return (
            "```tsx\n"
            "import { Dialog, Box, Stack, Text, Flex, Button } from '@sanity/ui';\n"
            "export function DestructiveDialog() {\n"
            "  return (\n"
            "    <Dialog id=\"destructive-confirm\" header=\"" + task.title + "\" width={[1, 1, 2]} onClose={() => {}}>\n"
            "      <Box padding={[3, 4]}>\n"
            "        <Stack space={4}>\n"
            "          <Text>This action cannot be undone and immediately affects live Sanity content.</Text>\n"
            "          <Flex direction={[\"column\", \"row\"]} justify=\"flex-end\" gap={2}>\n"
            "            <Button text=\"Cancel\" mode=\"bleed\" />\n"
            "            <Button text=\"Confirm Delete\" tone=\"critical\" />\n"
            "          </Flex>\n"
            "        </Stack>\n"
            "      </Box>\n"
            "    </Dialog>\n"
            "  );\n"
            "}\n"
            "```\n"
            "Agent feedback: confirmation-dialog chunk enforced id, header, and tone='critical'."
        )
    if task.task_id in {"ui-13", "ui-14"}:
        return (
            "```tsx\n"
            "import { Card, Stack, TabList, Tab, TabPanel, Code, Text, Button, Badge } from '@sanity/ui';\n"
            "export function InspectorTabs() {\n"
            "  return (\n"
            "    <Card padding={[3, 4]} radius={2} border>\n"
            "      <Stack space={4}>\n"
            "        <TabList space={2}>\n"
            "          <Tab id=\"query-tab\" aria-controls=\"query-panel\" label=\"Query\" selected={true} />\n"
            "          <Tab id=\"json-tab\" aria-controls=\"json-panel\" label=\"Raw JSON\" selected={false} />\n"
            "        </TabList>\n"
            "        <TabPanel id=\"query-panel\" aria-labelledby=\"query-tab\">\n"
            "          <Code language=\"groq\">{`*[_type == 'article'][0..9]`}</Code>\n"
            "          <Button text=\"Run Query\" tone=\"primary\" />\n"
            "          <Badge tone=\"positive\">Ready</Badge>\n"
            "        </TabPanel>\n"
            "        <TabPanel id=\"json-panel\" aria-labelledby=\"json-tab\" hidden>\n"
            "          <Text muted>Switch tab to inspect raw document JSON.</Text>\n"
            "        </TabPanel>\n"
            "      </Stack>\n"
            "    </Card>\n"
            "  );\n"
            "}\n"
            "```\n"
            "Agent feedback: tabbed-inspector chunk ensured Tab aria-controls matched TabPanel id."
        )
    return (
        "```tsx\n"
        "import { Card, Stack, Flex, Heading, Text, Badge, Select, Button, Link } from '@sanity/ui';\n"
        "export function InteractivePanel() {\n"
        "  return (\n"
        "    <Card padding={[3, 4]} radius={2} border>\n"
        "      <Stack space={3}>\n"
        "        <Flex direction={[\"column\", \"row\"]} align=\"center\" justify=\"space-between\" gap={2}>\n"
        "          <Heading as=\"h2\" size={2}>" + task.title + "</Heading>\n"
        "          <Link href=\"/docs/roles\">Role Permissions Docs</Link>\n"
        "        </Flex>\n"
        "        <Flex direction={[\"column\", \"row\"]} align=\"center\" justify=\"space-between\" gap={2}>\n"
        "          <Text>Collaborator role</Text>\n"
        "          <Badge tone=\"positive\">Verified</Badge>\n"
        "          <Select aria-label=\"Collaborator role\">\n"
        "            <option value=\"editor\">Editor</option>\n"
        "            <option value=\"viewer\">Viewer</option>\n"
        "          </Select>\n"
        "          <Button text=\"Apply\" tone=\"primary\" />\n"
        "        </Flex>\n"
        "      </Stack>\n"
        "    </Card>\n"
        "  );\n"
        "}\n"
        "```\n"
        "Agent feedback: JSON docs + lint verified semantic controls without clickable Card."
    )


def _make_mock_model(mode: AgentMode) -> FunctionModel:
    tasks_by_id = {t.task_id: t for t in load_dataset().tasks}

    def _respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del info
        tid = _extract_task_id(messages)
        task = tasks_by_id.get(tid) or next(iter(tasks_by_id.values()))
        tool_returns = [
            part
            for msg in messages
            for part in getattr(msg, "parts", [])
            if getattr(part, "part_kind", "") == "tool-return"
        ]
        if mode == "v2-json-docs" and not tool_returns:
            return ModelResponse(
                parts=[ToolCallPart(tool_name="lookup_component_docs", args={"component_name": "Button"})]
            )
        if mode == "v3-docs-chunks-lint":
            if len(tool_returns) == 0:
                chunk_id = task.recommended_chunk or "list"
                return ModelResponse(
                    parts=[ToolCallPart(tool_name="get_design_chunk", args={"chunk_id": chunk_id})]
                )
            if len(tool_returns) == 1:
                tsx = _mock_tsx(task, mode)
                return ModelResponse(
                    parts=[ToolCallPart(tool_name="lint_sanity_ui_tsx", args={"code": tsx})]
                )
        return ModelResponse(parts=[TextPart(content=_mock_tsx(task, mode))])

    return FunctionModel(_respond)


def build_agent(
    *,
    mode: AgentMode,
    config: SanityEvalConfig,
    mock: bool = False,
) -> Agent[SanityAgentDeps, str]:
    model: Any = _make_mock_model(mode) if mock else resolve_agent_model(config)
    agent: Agent[SanityAgentDeps, str] = Agent(
        model,
        name=f"sanity-ui-{mode}",
        deps_type=SanityAgentDeps,
        output_type=str,
        system_prompt=config.prompts[mode].strip(),
    )

    if mode in {"v2-json-docs", "v3-docs-chunks-lint"}:

        @agent.tool
        def lookup_component_docs(ctx: RunContext[SanityAgentDeps], component_name: str) -> dict[str, Any]:
            """Look up Sanity UI structured JSON docs (`kind: 'use-cases'`, allowed props, stances, and alternatives).

            Pass `'index'` to list all available component names, or a component name like `'Button'`, `'Dialog'`, `'Grid'`.
            """
            del ctx
            key = component_name.strip()
            if key.lower() == "index":
                return {"components": sorted(COMPONENT_DOCS.keys())}
            for name, doc in COMPONENT_DOCS.items():
                if name.lower() == key.lower():
                    return doc
            return {"found": False, "component_name": key, "available": sorted(COMPONENT_DOCS.keys())}

    if mode == "v3-docs-chunks-lint":

        @agent.tool
        def get_design_chunk(ctx: RunContext[SanityAgentDeps], chunk_id: str) -> dict[str, Any]:
            """Fetch a reusable Sanity UI code chunk (`kind: 'chunk'`) with use-cases and mandatory checklists.

            Pass `'list'` to see all chunk identifiers and descriptions, or a specific chunk ID (e.g. `'empty-state'`).
            """
            del ctx
            key = chunk_id.strip().lower()
            if key == "list":
                return {
                    "chunks": [
                        {"identifier": cid, "name": c["name"], "description": c["description"]}
                        for cid, c in DESIGN_CHUNKS.items()
                    ]
                }
            chunk = DESIGN_CHUNKS.get(key)
            if chunk is None:
                return {"found": False, "chunk_id": key, "available": sorted(DESIGN_CHUNKS.keys())}
            return chunk

        @agent.tool
        def lint_sanity_ui_tsx(ctx: RunContext[SanityAgentDeps], code: str) -> dict[str, Any]:
            """Deterministically lint Sanity UI TSX code for invalid props, a11y violations, inline styles, responsiveness, and chunk placeholders."""
            del ctx
            return lint_sanity_tsx(code, require_responsive=True)

    return agent


def run_task_case(
    task: UITask,
    *,
    mode: AgentMode,
    config: SanityEvalConfig,
    mock: bool = False,
    record: bool = True,
    agent_id: uuid.UUID | None = None,
    agent_version_id: uuid.UUID | None = None,
) -> TaskRunOutcome:
    agent = build_agent(mode=mode, config=config, mock=mock)
    deps = SanityAgentDeps(mode=mode)
    prompt = format_task_prompt(task)

    if not record:
        result = agent.run_sync(prompt, deps=deps)
        out_text = str(result.output or "").strip()
        return TaskRunOutcome(
            task_id=task.task_id,
            output=out_text,
            lint_report=lint_sanity_tsx(out_text, require_responsive=task.require_responsive),
        )

    wrapped = KitaruAgent(
        agent,
        agent_id=agent_id,
        agent_version_id=agent_version_id,
        session_name=f"sanity-{mode}-{task.task_id}",
    )
    result = wrapped.run_sync(prompt, deps=deps)
    out_text = str(result.output or "").strip()
    return TaskRunOutcome(
        task_id=task.task_id,
        output=out_text,
        lint_report=lint_sanity_tsx(out_text, require_responsive=task.require_responsive),
    )


def _optional_uuid(name: str) -> uuid.UUID | None:
    raw = os.environ.get(name, "").strip()
    return uuid.UUID(raw) if raw else None


def main() -> None:
    """Worker-compatible entrypoint (handles Kitaru replays and single-task runs)."""
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    load_env()
    parser = argparse.ArgumentParser(description="Run Sanity UI coding agent (PydanticAI + KitaruAgent).")
    parser.add_argument(
        "--mode",
        choices=["v1-prose-docs", "v2-json-docs", "v3-docs-chunks-lint"],
        default="v3-docs-chunks-lint",
    )
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--task-id", default=None)
    args = parser.parse_args()

    cfg = load_config()
    agent = build_agent(mode=args.mode, config=cfg, mock=args.mock)
    deps = SanityAgentDeps(mode=args.mode)

    if os.environ.get("KITARU_TASK_ID"):
        wrapped = KitaruAgent(agent)
        result = wrapped.run_sync("replay-placeholder", deps=deps)
        print(str(result.output or ""))
        return

    dataset = load_dataset()
    task = next((t for t in dataset.tasks if t.task_id == args.task_id), dataset.tasks[0])
    outcome = run_task_case(
        task,
        mode=args.mode,
        config=cfg,
        mock=args.mock,
        agent_id=_optional_uuid("KITARU_AGENT_ID"),
        agent_version_id=_optional_uuid("KITARU_AGENT_VERSION_ID"),
        record=bool(_optional_uuid("KITARU_AGENT_ID") or _optional_uuid("KITARU_AGENT_VERSION_ID")),
    )
    print(outcome.output)


if __name__ == "__main__":
    main()
