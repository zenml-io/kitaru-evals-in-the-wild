# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Deterministic Sanity UI design-system evaluator (Build, A11y, Inline Styles, Responsiveness, Checklists).

Mirrors PJ Onori's Sanity design-system evaluation metrics:
- build_passed (valid @sanity/ui imports, zero hallucinated props or invalid enums)
- hallucinated_prop_count
- a11y_violation_count & a11y_clean
- inline_style_count & no_inline_styles
- is_responsive (Sanity UI responsive array props e.g. columns={[1, 2, 3]}, direction={['column', 'row']})
- placeholder_replaced (verifies MCP chunk checklists replaced placeholder copy)
- lint_rounds_used & no_fixes_needed (inspects lint_sanity_ui_tsx calls in Kitaru trace nodes)
"""

from __future__ import annotations

import json
import re
from typing import Any

from kitaru.task.evaluator import EvaluationResult, SessionView

DESCRIPTION = (
    "Sanity UI deterministic design-system evaluator: checks build validity, hallucinated props, "
    "accessibility violations, inline style count, responsive array props, placeholder leaks, and lint rounds."
)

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

_CODE_FENCE_RE = re.compile(r"```(?:tsx|typescript|jsx|ts)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_IMPORT_RE = re.compile(r"import\s*\{([^}]+)\}\s*from\s*['\"]@sanity/ui['\"]", re.DOTALL)
_TAG_RE = re.compile(
    r"<([A-Z][A-Za-z0-9]*)(\s+(?:[^<>\"'{]|\"[^\"]*\"|'[^']*'|\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})*)?(/?)>",
    re.DOTALL,
)
_IMG_RE = re.compile(r"<img\b([^>]*)>", re.DOTALL | re.IGNORECASE)
_STYLE_RE = re.compile(r"\bstyle\s*=\s*\{\{")
_RESPONSIVE_PROP_RE = re.compile(
    r"\b(?:columns|direction|padding|paddingX|paddingY|gap|gapX|gapY|space|width|size|fontSize)\s*=\s*\{\s*\[[^\]]+,[^\]]+\]\s*\}"
)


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
    m = _CODE_FENCE_RE.search(raw)
    return m.group(1).strip() if m else raw.strip()


def _parse_tag_props(attr_str: str) -> list[tuple[str, str | None, str | None]]:
    if not attr_str:
        return []
    attr_str = re.sub(r"/\*.*?\*/", " ", attr_str, flags=re.DOTALL)
    props: list[tuple[str, str | None, str | None]] = []
    pos = 0
    n = len(attr_str)
    while pos < n:
        while pos < n and attr_str[pos].isspace():
            pos += 1
        if pos >= n:
            break
        if attr_str[pos] == "{":
            depth = 0
            while pos < n:
                if attr_str[pos] == "{":
                    depth += 1
                elif attr_str[pos] == "}":
                    depth -= 1
                    if depth == 0:
                        pos += 1
                        break
                pos += 1
            continue
        m_name = re.match(r"([a-zA-Z_][a-zA-Z0-9_-]*)", attr_str[pos:])
        if not m_name:
            pos += 1
            continue
        name = m_name.group(1)
        pos += len(name)
        while pos < n and attr_str[pos].isspace():
            pos += 1
        if pos < n and attr_str[pos] == "=":
            pos += 1
            while pos < n and attr_str[pos].isspace():
                pos += 1
            if pos >= n:
                props.append((name, None, None))
                break
            ch = attr_str[pos]
            if ch in {'"', "'"}:
                end = attr_str.find(ch, pos + 1)
                if end == -1:
                    props.append((name, attr_str[pos + 1 :], None))
                    break
                props.append((name, attr_str[pos + 1 : end], None))
                pos = end + 1
            elif ch == "{":
                start = pos + 1
                depth = 0
                while pos < n:
                    if attr_str[pos] == "{":
                        depth += 1
                    elif attr_str[pos] == "}":
                        depth -= 1
                        if depth == 0:
                            props.append((name, None, attr_str[start:pos].strip()))
                            pos += 1
                            break
                    pos += 1
            else:
                props.append((name, None, None))
        else:
            props.append((name, None, "true"))
    return props


def _count_lint_calls(session: SessionView) -> int:
    count = 0
    for node in session.nodes:
        tname = (node.tool_name or node.name or "").strip()
        if tname == "lint_sanity_ui_tsx":
            count += 1
    return count


def evaluate(session: SessionView, **params: Any) -> list[EvaluationResult]:
    del params
    raw_output = _flatten(session.session.outputs)
    code = _extract_tsx(raw_output)
    lint_rounds = _count_lint_calls(session)

    build_errors: list[str] = []
    hallucinated_props: list[str] = []
    a11y_violations: list[str] = []
    placeholder_leaks: list[str] = []

    imported_names: set[str] = set()
    for m in _IMPORT_RE.finditer(code):
        for token in m.group(1).split(","):
            clean = token.strip().split(" as ")[0].strip()
            if clean:
                imported_names.add(clean)
    if not imported_names:
        build_errors.append("Missing `import { ... } from '@sanity/ui'`.")
    for imp in sorted(imported_names):
        if imp not in ALLOWED_PROPS_BY_COMPONENT:
            build_errors.append(f"Unknown `@sanity/ui` import `{imp}`.")

    used_components: set[str] = set()
    for m in _TAG_RE.finditer(code):
        comp = m.group(1)
        attr_str = m.group(2) or ""
        if comp not in ALLOWED_PROPS_BY_COMPONENT:
            continue
        used_components.add(comp)
        if imported_names and comp not in imported_names:
            build_errors.append(f"Component `<{comp}>` used without importing from `@sanity/ui`.")

        allowed = ALLOWED_PROPS_BY_COMPONENT[comp] | GLOBAL_ALLOWED_PROPS
        props = _parse_tag_props(attr_str)
        prop_map = {name: (sval, expr) for name, sval, expr in props}

        for pname, sval, expr in props:
            if pname not in allowed:
                msg = f"<{comp}> unsupported prop `{pname}`"
                hallucinated_props.append(msg)
                build_errors.append(msg)
                continue

            val = sval if sval is not None else (expr.strip("\"'") if expr and expr[0] in "\"'" and expr[-1] == expr[0] else None)
            if pname == "tone" and val is not None and val not in VALID_TONES:
                msg = f"<{comp}> invalid tone='{val}'"
                hallucinated_props.append(msg)
                build_errors.append(msg)
            if pname == "mode" and val is not None:
                valid_m = ("default", "outline") if comp == "Badge" else VALID_MODES
                if val not in valid_m:
                    msg = f"<{comp}> invalid mode='{val}'"
                    hallucinated_props.append(msg)
                    build_errors.append(msg)
            if pname == "align" and comp == "Flex" and val is not None and val not in VALID_ALIGN:
                msg = f"<Flex> invalid align='{val}'"
                hallucinated_props.append(msg)
                build_errors.append(msg)
            if pname == "justify" and comp == "Flex" and val is not None and val not in VALID_JUSTIFY:
                msg = f"<Flex> invalid justify='{val}'"
                hallucinated_props.append(msg)
                build_errors.append(msg)
            if pname == "direction" and comp == "Flex" and val is not None and val not in VALID_DIRECTION:
                msg = f"<Flex> invalid direction='{val}'"
                hallucinated_props.append(msg)
                build_errors.append(msg)

        if comp == "Button":
            if "href" in prop_map:
                a11y_violations.append("<Button href=...> used for navigation instead of <Link>.")
            if "icon" in prop_map and "text" not in prop_map and "aria-label" not in prop_map:
                a11y_violations.append("Icon-only <Button> missing aria-label.")
            if "onClick" in prop_map:
                _, oc_expr = prop_map["onClick"]
                if oc_expr and re.search(r"location\.href|navigate\(|router\.push|window\.open", oc_expr):
                    a11y_violations.append("<Button onClick> navigates instead of using <Link>.")
        if comp in {"Card", "Box"} and "onClick" in prop_map:
            a11y_violations.append(f"Clickable <{comp} onClick> breaks keyboard accessibility.")
        if comp in {"TextInput", "TextArea", "Select", "Switch"} and (
            "aria-label" not in prop_map and "aria-labelledby" not in prop_map
        ):
            a11y_violations.append(f"<{comp}> missing aria-label.")
        if comp == "Dialog":
            if "id" not in prop_map:
                build_errors.append("<Dialog> missing required `id`.")
            if "header" not in prop_map:
                a11y_violations.append("<Dialog> missing accessible `header`.")
        if comp == "Tab" and ("id" not in prop_map or "aria-controls" not in prop_map):
            a11y_violations.append("<Tab> missing `id` or `aria-controls`.")
        if comp == "TabPanel" and ("id" not in prop_map or "aria-labelledby" not in prop_map):
            a11y_violations.append("<TabPanel> missing `id` or `aria-labelledby`.")

    for img_m in _IMG_RE.finditer(code):
        if not re.search(r"\balt\s*=", img_m.group(1)):
            a11y_violations.append("<img> missing alt text.")

    inline_style_count = len(_STYLE_RE.findall(code))
    is_responsive = bool(_RESPONSIVE_PROP_RE.search(code))
    for ph in CHUNK_PLACEHOLDERS:
        if ph in code:
            placeholder_leaks.append(ph)

    build_passed = len(build_errors) == 0 and len(used_components) > 0
    a11y_clean = len(a11y_violations) == 0
    no_inline_styles = inline_style_count == 0
    placeholder_replaced = len(placeholder_leaks) == 0
    no_fixes_needed = build_passed and a11y_clean and lint_rounds <= 1

    return [
        EvaluationResult(
            name="build_passed",
            score=build_passed,
            passed=build_passed,
            explanation=(
                f"Valid @sanity/ui build using {len(used_components)} component(s)."
                if build_passed
                else "; ".join(build_errors[:5])
            ),
        ),
        EvaluationResult(
            name="hallucinated_prop_count",
            score=float(len(hallucinated_props)),
            passed=len(hallucinated_props) == 0,
            explanation=(
                "Zero hallucinated props or invalid enum values."
                if not hallucinated_props
                else "; ".join(hallucinated_props[:5])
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
                "Zero inline style={{...}} blocks."
                if no_inline_styles
                else f"Found {inline_style_count} inline style={{...}} block(s) instead of Sanity UI layout props."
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
                "Uses Sanity UI responsive array props."
                if is_responsive
                else "No responsive array props (e.g. columns={[1, 2, 3]}, direction={['column', 'row']}, padding={[3, 4]}) detected."
            ),
        ),
        EvaluationResult(
            name="placeholder_replaced",
            score=placeholder_replaced,
            passed=placeholder_replaced,
            explanation=(
                "All copy tailored to task (zero chunk placeholder leaks)."
                if placeholder_replaced
                else f"Unreplaced chunk placeholder(s): {', '.join(placeholder_leaks[:4])}"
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
                "Passed build and a11y checks with <= 1 lint check."
                if no_fixes_needed
                else f"Required extra repair or still failing (build_passed={build_passed}, a11y_clean={a11y_clean}, lint_rounds={lint_rounds})."
            ),
        ),
    ]
