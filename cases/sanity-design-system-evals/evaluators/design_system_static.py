# /// script
# requires-python = ">=3.11"
# dependencies = ["tree-sitter>=0.23.0", "tree-sitter-typescript>=0.23.0"]
# ///
"""Deterministic Sanity UI design-system evaluator using tree-sitter TSX AST parsing.

Grades generated TSX against the case's synthetic Sanity UI component specification:
- spec_conformant (valid TSX syntax, @sanity/ui imports, zero unsupported props or invalid enum values)
- hallucinated_prop_count
- a11y_violation_count & a11y_clean
- inline_style_count & no_inline_styles
- is_responsive (valid responsive array props e.g. columns={[1, 2, 3]}, direction={['column', 'row']})
- placeholder_replaced (verifies MCP chunk checklists replaced placeholder copy)
- lint_rounds_used & no_fixes_needed (checks whether first lint check passed or zero lint fixes were needed)
"""

from __future__ import annotations

import json
import re
from typing import Any

import tree_sitter_typescript as ts_typescript
from kitaru.task.evaluator import EvaluationResult, SessionView
from tree_sitter import Language, Node, Parser

DESCRIPTION = (
    "Sanity UI deterministic TSX AST evaluator: checks syntax & synthetic schema conformance, "
    "hallucinated props/enums, accessibility violations, inline style count, responsive array props, "
    "placeholder leaks, and lint repair rounds."
)

TSX_PARSER = Parser(Language(ts_typescript.language_tsx()))

VALID_TONES = ("default", "transparent", "primary", "positive", "caution", "critical")
VALID_MODES = ("default", "ghost", "bleed")
VALID_ALIGN = ("flex-start", "center", "flex-end", "stretch", "baseline")
VALID_JUSTIFY = ("flex-start", "center", "flex-end", "space-between", "space-around", "space-evenly")
VALID_DIRECTION = ("row", "column", "row-reverse", "column-reverse")

GLOBAL_ALLOWED_PROPS = frozenset(
    {
        "key",
        "ref",
        "id",
        "className",
        "style",
        "children",
        "role",
        "title",
        "tabIndex",
        "hidden",
        "data-testid",
        "aria-label",
        "aria-labelledby",
        "aria-describedby",
        "aria-controls",
        "aria-expanded",
        "aria-current",
        "aria-hidden",
        "aria-live",
    }
)

RESPONSIVE_PROP_NAMES = frozenset(
    {"columns", "direction", "padding", "paddingX", "paddingY", "gap", "gapX", "gapY", "space", "width", "size", "fontSize"}
)

ALLOWED_PROPS_BY_COMPONENT: dict[str, set[str]] = {
    "Button": {"text", "tone", "mode", "icon", "type", "disabled", "onClick", "padding", "fontSize", "space"},
    "Link": {"href", "target", "rel", "muted", "size"},
    "Card": {"padding", "radius", "border", "borderBottom", "borderTop", "shadow", "tone", "sizing", "overflow"},
    "Box": {"padding", "paddingX", "paddingY", "margin", "flex", "width"},
    "Flex": {"direction", "align", "justify", "gap", "padding", "wrap", "flex"},
    "Stack": {"space", "padding"},
    "Grid": {"columns", "gap", "gapX", "gapY", "padding"},
    "Heading": {"as", "size", "align", "muted"},
    "Text": {"size", "muted", "weight", "align", "as"},
    "Label": {"size", "muted", "htmlFor", "as"},
    "Badge": {"tone", "mode", "fontSize", "padding", "radius"},
    "Code": {"language", "size", "weight"},
    "TextInput": {"value", "placeholder", "type", "onChange", "disabled", "readOnly", "fontSize", "padding"},
    "TextArea": {"value", "placeholder", "rows", "onChange", "disabled", "fontSize", "padding"},
    "Select": {"value", "onChange", "disabled", "fontSize", "padding"},
    "Switch": {"checked", "onChange", "disabled"},
    "Dialog": {"header", "onClose", "width", "zOffset", "footer"},
    "TabList": {"space"},
    "Tab": {"label", "selected", "onClick", "tone"},
    "TabPanel": set(),
}

FORBIDDEN_PROPS_BY_COMPONENT: dict[str, set[str]] = {
    "Button": {"variant", "color", "size", "fullWidth", "href", "isLoading", "isDisabled"},
    "Link": {"to", "variant", "color", "tone"},
    "Card": {"onClick", "variant", "elevation", "bg", "backgroundColor", "p"},
    "Box": {"onClick", "p", "m", "px", "py", "bg", "sx"},
    "Flex": {"spacing", "flexDirection", "alignItems", "justifyContent", "p"},
    "Stack": {"gap", "spacing", "direction"},
    "Grid": {"cols", "spacing", "templateColumns"},
    "Heading": {"level", "variant", "color"},
    "Text": {"variant", "color", "fontSize"},
    "Label": {"variant", "color", "for"},
    "Badge": {"variant", "color", "status"},
    "Code": {"variant", "color"},
    "TextInput": {"label", "helperText", "isDisabled", "variant", "size"},
    "TextArea": {"label", "helperText", "isDisabled", "variant"},
    "Select": {"options", "label", "isDisabled", "variant"},
    "Switch": {"isChecked", "label", "isDisabled", "color"},
    "Dialog": {"open", "isOpen", "title", "onDismiss", "size"},
    "TabList": {"activeKey", "value", "onChange"},
    "Tab": {"value", "active", "isSelected", "title"},
    "TabPanel": {"value", "active"},
}

ENUM_VALIDATORS: dict[tuple[str, str], tuple[str, ...]] = {
    ("Button", "tone"): VALID_TONES,
    ("Button", "mode"): VALID_MODES,
    ("Button", "type"): ("button", "submit", "reset"),
    ("Link", "target"): ("_self", "_blank"),
    ("Card", "tone"): VALID_TONES,
    ("Card", "sizing"): ("border", "content"),
    ("Card", "overflow"): ("hidden", "auto", "visible"),
    ("Flex", "direction"): VALID_DIRECTION,
    ("Flex", "align"): VALID_ALIGN,
    ("Flex", "justify"): VALID_JUSTIFY,
    ("Flex", "wrap"): ("wrap", "nowrap", "wrap-reverse"),
    ("Heading", "as"): ("h1", "h2", "h3", "h4", "h5", "h6"),
    ("Heading", "align"): ("left", "center", "right"),
    ("Text", "weight"): ("regular", "medium", "semibold", "bold"),
    ("Text", "align"): ("left", "center", "right"),
    ("Text", "as"): ("p", "span", "div"),
    ("Label", "as"): ("label", "span", "div"),
    ("Badge", "tone"): VALID_TONES,
    ("Badge", "mode"): ("default", "outline"),
    ("Code", "weight"): ("regular", "medium", "semibold", "bold"),
    ("TextInput", "type"): ("text", "url", "email", "search"),
    ("Tab", "tone"): VALID_TONES,
}

CHUNK_PLACEHOLDERS = (
    "No documents yet",
    "Create document",
    "Template Title",
    "Placeholder description",
    "Section Title",
    "Field Label",
    "Search items...",
    "Confirm action",
    "Are you sure you want to proceed?",
    "Tab One",
    "Tab Two",
    "Primary Action",
    "All Items",
)

_CODE_FENCE_RE = re.compile(r"```([a-zA-Z0-9_-]*)\s*\n(.*?)```", re.DOTALL)


def _flatten(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("output", "result", "text", "content"):
            if isinstance(value.get(key), str):
                return str(value[key])
    return json.dumps(value, default=str)


def _extract_tsx(raw: str) -> str:
    matches = list(_CODE_FENCE_RE.finditer(raw))
    for m in matches:
        if "@sanity/ui" in m.group(2):
            return m.group(2).strip()
    for m in matches:
        if m.group(1).lower() in {"tsx", "jsx", "typescript", "ts"}:
            return m.group(2).strip()
    if matches:
        return matches[0].group(2).strip()
    return raw.strip()


def _text(node: Node, src: bytes) -> str:
    return src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _strip_quotes(raw: str) -> str | None:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in {'"', "'", "`"}:
        return s[1:-1]
    return None


def _collect_string_literals(node: Node, src: bytes) -> list[str]:
    if node.type == "string":
        val = _strip_quotes(_text(node, src))
        return [val] if val is not None else []
    if node.type == "ternary_expression":
        consequence = node.child_by_field_name("consequence")
        alternative = node.child_by_field_name("alternative")
        out: list[str] = []
        if consequence is not None:
            out.extend(_collect_string_literals(consequence, src))
        if alternative is not None:
            out.extend(_collect_string_literals(alternative, src))
        return out
    if node.type == "array":
        out = []
        for child in node.named_children:
            out.extend(_collect_string_literals(child, src))
        return out
    if node.type in {"jsx_expression", "parenthesized_expression"}:
        out = []
        for child in node.named_children:
            out.extend(_collect_string_literals(child, src))
        return out
    return []


def _is_multi_item_array(val_node: Node | None) -> bool:
    if val_node is None:
        return False
    if val_node.type == "jsx_expression":
        for child in val_node.named_children:
            if child.type == "array" and len(child.named_children) >= 2:
                return True
    return False


def _walk(node: Node) -> list[Node]:
    out: list[Node] = []
    stack = [node]
    while stack:
        cur = stack.pop()
        out.append(cur)
        stack.extend(reversed(cur.children))
    return out


def _inspect_lint_nodes(session: SessionView) -> tuple[int, bool | None]:
    """Return (lint_call_count, first_lint_passed)."""
    lint_nodes = [
        node
        for node in session.nodes
        if (node.tool_name or node.name or "").strip() == "lint_sanity_ui_tsx"
    ]
    if not lint_nodes:
        return 0, None
    first_out = lint_nodes[0].outputs
    first_ok: bool | None = None
    if isinstance(first_out, dict):
        payload = first_out.get("result") if isinstance(first_out.get("result"), dict) else first_out
        if isinstance(payload, dict) and isinstance(payload.get("ok"), bool):
            first_ok = payload["ok"]
    elif isinstance(first_out, str):
        try:
            parsed = json.loads(first_out)
            if isinstance(parsed, dict) and isinstance(parsed.get("ok"), bool):
                first_ok = parsed["ok"]
        except json.JSONDecodeError:
            pass
    return len(lint_nodes), first_ok


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    del params
    raw_output = _flatten(session.session.outputs)
    code = _extract_tsx(raw_output)
    lint_rounds, first_lint_ok = _inspect_lint_nodes(session)

    spec_errors: list[str] = []
    hallucinated_props: list[str] = []
    a11y_violations: list[str] = []
    placeholder_leaks: list[str] = []
    used_components: set[str] = set()
    inline_style_count = 0
    valid_responsive_found = False

    if not code or "<" not in code:
        spec_errors.append("No TSX component code found.")
        a11y_violations.append("No renderable JSX markup present.")
    else:
        src = code.encode("utf-8")
        tree = TSX_PARSER.parse(src)
        if tree.root_node.has_error:
            spec_errors.append("TSX syntax error or mismatched JSX tag detected by tree-sitter parser.")

        nodes = _walk(tree.root_node)

        imported_names: set[str] = set()
        for node in nodes:
            if node.type != "import_statement":
                continue
            source_node = node.child_by_field_name("source")
            if source_node is None or _strip_quotes(_text(source_node, src)) != "@sanity/ui":
                continue
            if _text(node, src).lstrip().startswith("import type "):
                continue
            for child in _walk(node):
                if child.type == "import_specifier":
                    if _text(child, src).lstrip().startswith("type "):
                        continue
                    name_node = child.child_by_field_name("name")
                    if name_node is not None:
                        imported_names.add(_text(name_node, src).strip())

        if not imported_names:
            spec_errors.append("Missing `import { ... } from '@sanity/ui'`.")
        for imp in sorted(imported_names):
            if imp not in ALLOWED_PROPS_BY_COMPONENT:
                spec_errors.append(f"Unknown `@sanity/ui` import `{imp}`.")

        for node in nodes:
            if node.type not in {"jsx_opening_element", "jsx_self_closing_element"}:
                continue
            name_node = node.child_by_field_name("name")
            if name_node is None:
                continue
            tag_name = _text(name_node, src).strip()

            attrs: dict[str, Node | None] = {}
            for child in node.named_children:
                if child.type == "jsx_attribute":
                    prop_name_node = child.children[0] if child.children else None
                    if prop_name_node is None:
                        continue
                    pname = _text(prop_name_node, src).strip()
                    pval_node = child.children[2] if len(child.children) >= 3 else None
                    attrs[pname] = pval_node

            if "style" in attrs:
                inline_style_count += 1

            if tag_name == "img":
                if "alt" not in attrs:
                    a11y_violations.append("<img> missing alt text.")
                continue

            if tag_name not in ALLOWED_PROPS_BY_COMPONENT:
                continue

            used_components.add(tag_name)
            if imported_names and tag_name not in imported_names:
                spec_errors.append(f"Component `<{tag_name}>` used without importing from `@sanity/ui`.")

            forbidden = FORBIDDEN_PROPS_BY_COMPONENT.get(tag_name, set())
            allowed = (ALLOWED_PROPS_BY_COMPONENT[tag_name] | GLOBAL_ALLOWED_PROPS) - forbidden

            for pname, pval_node in attrs.items():
                if pname not in allowed:
                    msg = f"<{tag_name}> unsupported prop `{pname}`"
                    hallucinated_props.append(msg)
                    spec_errors.append(msg)
                    continue

                enum_allowed = ENUM_VALIDATORS.get((tag_name, pname))
                prop_enum_ok = True
                if enum_allowed is not None and pval_node is not None:
                    for lit in _collect_string_literals(pval_node, src):
                        if lit not in enum_allowed:
                            prop_enum_ok = False
                            msg = f"<{tag_name}> invalid {pname}='{lit}'"
                            hallucinated_props.append(msg)
                            spec_errors.append(msg)

                if pname in RESPONSIVE_PROP_NAMES and _is_multi_item_array(pval_node) and prop_enum_ok:
                    valid_responsive_found = True

            if tag_name == "Button":
                if "href" in attrs:
                    a11y_violations.append("<Button href=...> used for navigation instead of <Link>.")
                if (
                    "onClick" in attrs
                    and attrs["onClick"] is not None
                    and re.search(r"location\.href|navigate\(|router\.push|window\.open", _text(attrs["onClick"], src))
                ):
                    a11y_violations.append("<Button onClick> navigates instead of using <Link>.")
                has_visible_text = "text" in attrs
                has_icon_child = False
                if node.type == "jsx_opening_element" and node.parent is not None and node.parent.type == "jsx_element":
                    for sibling in node.parent.children:
                        if sibling.type == "jsx_text" and _text(sibling, src).strip():
                            has_visible_text = True
                        elif sibling.type in {"jsx_element", "jsx_self_closing_element"}:
                            has_icon_child = True
                        elif sibling.type == "jsx_expression" and not _text(sibling, src).strip().startswith("{/*"):
                            if _collect_string_literals(sibling, src):
                                has_visible_text = True
                            else:
                                has_icon_child = True
                is_icon_only = ("icon" in attrs or has_icon_child) and not has_visible_text
                if is_icon_only and "aria-label" not in attrs and "aria-labelledby" not in attrs:
                    a11y_violations.append("Icon-only <Button> missing aria-label.")

            if tag_name in {"Card", "Box"} and "onClick" in attrs:
                a11y_violations.append(f"Clickable <{tag_name} onClick> breaks keyboard accessibility.")
            if tag_name in {"TextInput", "TextArea", "Select", "Switch"} and (
                "aria-label" not in attrs and "aria-labelledby" not in attrs
            ):
                a11y_violations.append(f"<{tag_name}> missing aria-label.")
            if tag_name == "Dialog":
                if "id" not in attrs:
                    spec_errors.append("<Dialog> missing required `id`.")
                if "header" not in attrs:
                    a11y_violations.append("<Dialog> missing accessible `header`.")
            if tag_name == "Tab" and ("id" not in attrs or "aria-controls" not in attrs):
                a11y_violations.append("<Tab> missing `id` or `aria-controls`.")
            if tag_name == "TabPanel" and ("id" not in attrs or "aria-labelledby" not in attrs):
                a11y_violations.append("<TabPanel> missing `id` or `aria-labelledby`.")

        for ph in CHUNK_PLACEHOLDERS:
            if ph in code:
                placeholder_leaks.append(ph)

    has_components = len(used_components) > 0
    spec_conformant = len(spec_errors) == 0 and has_components
    a11y_clean = len(a11y_violations) == 0 and has_components
    no_inline_styles = inline_style_count == 0 and has_components
    is_responsive = valid_responsive_found and has_components
    placeholder_replaced = len(placeholder_leaks) == 0 and has_components
    no_fixes_needed = (
        spec_conformant
        and a11y_clean
        and (lint_rounds == 0 or (lint_rounds == 1 and first_lint_ok is True))
    )

    return [
        EvaluationResult(
            name="spec_conformant",
            score=spec_conformant,
            passed=spec_conformant,
            explanation=(
                f"Valid TSX conforming to synthetic Sanity UI spec ({len(used_components)} component(s))."
                if spec_conformant
                else "; ".join(spec_errors[:5])
            ),
        ),
        EvaluationResult(
            name="hallucinated_prop_count",
            score=float(len(hallucinated_props)),
            passed=len(hallucinated_props) == 0 and has_components,
            explanation=(
                "Zero unsupported props or invalid enum values."
                if (not hallucinated_props and has_components)
                else ("; ".join(hallucinated_props[:5]) if hallucinated_props else "No Sanity UI components found.")
            ),
        ),
        EvaluationResult(
            name="a11y_violation_count",
            score=float(len(a11y_violations)),
            passed=a11y_clean,
            explanation=(
                "Zero deterministic accessibility violations."
                if a11y_clean
                else "; ".join(a11y_violations[:5])
            ),
        ),
        EvaluationResult(
            name="a11y_clean",
            score=a11y_clean,
            passed=a11y_clean,
            explanation="Clean accessibility check." if a11y_clean else f"{len(a11y_violations)} a11y issue(s).",
        ),
        EvaluationResult(
            name="inline_style_count",
            score=float(inline_style_count),
            passed=no_inline_styles,
            explanation=(
                "Zero inline style attributes."
                if no_inline_styles
                else (
                    f"Found {inline_style_count} inline style attribute(s) instead of Sanity UI layout props."
                    if has_components
                    else "No Sanity UI components found."
                )
            ),
        ),
        EvaluationResult(
            name="no_inline_styles",
            score=no_inline_styles,
            passed=no_inline_styles,
            explanation="Used Sanity UI spacing/layout props exclusively." if no_inline_styles else f"{inline_style_count} inline style(s) found.",
        ),
        EvaluationResult(
            name="is_responsive",
            score=is_responsive,
            passed=is_responsive,
            explanation=(
                "Uses valid Sanity UI responsive array props."
                if is_responsive
                else "No valid responsive array props (e.g. columns={[1, 2, 3]}, direction={['column', 'row']}, padding={[3, 4]}) detected."
            ),
        ),
        EvaluationResult(
            name="placeholder_replaced",
            score=placeholder_replaced,
            passed=placeholder_replaced,
            explanation=(
                "All copy tailored to task (zero chunk placeholder leaks)."
                if placeholder_replaced
                else (
                    f"Unreplaced chunk placeholder(s): {', '.join(placeholder_leaks[:4])}"
                    if placeholder_leaks
                    else "No Sanity UI components found."
                )
            ),
        ),
        EvaluationResult(
            name="lint_rounds_used",
            score=float(lint_rounds),
            passed=lint_rounds <= 2,
            explanation=f"Invoked lint_sanity_ui_tsx {lint_rounds} time(s).",
        ),
        EvaluationResult(
            name="no_fixes_needed",
            score=no_fixes_needed,
            passed=no_fixes_needed,
            explanation=(
                "Passed spec and a11y checks on first attempt without needing lint-driven repairs."
                if no_fixes_needed
                else f"Needed lint repair or failed checks (spec_conformant={spec_conformant}, a11y_clean={a11y_clean}, lint_rounds={lint_rounds}, first_lint_ok={first_lint_ok})."
            ),
        ),
    ]
