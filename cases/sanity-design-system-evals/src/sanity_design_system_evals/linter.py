"""Deterministic Sanity UI TSX static linter (used by v3's MCP lint tool and local verification)."""

from __future__ import annotations

import re
from typing import Any

from sanity_design_system_evals.schema import (
    COMPONENT_DOCS,
    VALID_ALIGN,
    VALID_DIRECTION,
    VALID_JUSTIFY,
    VALID_MODES,
    VALID_TONES,
)

# Common global React/HTML attributes allowed on any Sanity UI component.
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
_TAG_RE = re.compile(r"<([A-Z][A-Za-z0-9]*)(\s+(?:[^<>\"'{]|\"[^\"]*\"|'[^']*'|\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})*)?(/?)>", re.DOTALL)
_IMG_RE = re.compile(r"<img\b([^>]*)>", re.DOTALL | re.IGNORECASE)
_PROP_NAME_RE = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_-]*)(?:\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}))?")
_STYLE_RE = re.compile(r"\bstyle\s*=\s*\{\{")
_RESPONSIVE_PROP_RE = re.compile(
    r"\b(?:columns|direction|padding|paddingX|paddingY|gap|gapX|gapY|space|width|size|fontSize)\s*=\s*\{\s*\[[^\]]+,[^\]]+\]\s*\}"
)


def extract_tsx_code(raw: str) -> str:
    """Return the first fenced TSX/TS block, or the raw string if it already looks like TSX."""
    m = _CODE_FENCE_RE.search(raw)
    if m:
        return m.group(1).strip()
    return raw.strip()


def _parse_tag_props(attr_str: str) -> list[tuple[str, str | None, str | None]]:
    """Return list of (prop_name, string_val, expr_val) from a JSX opening tag's attribute string."""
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
            # Skip spread props like {...rest}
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


def lint_sanity_tsx(raw_output: str, *, require_responsive: bool = True) -> dict[str, Any]:
    """Deterministically validate Sanity UI TSX for build validity, a11y, inline styles, responsiveness, and placeholders."""
    code = extract_tsx_code(raw_output)
    build_errors: list[str] = []
    hallucinated_props: list[str] = []
    a11y_violations: list[str] = []
    placeholder_leaks: list[str] = []

    if not code or "<" not in code:
        return {
            "ok": False,
            "build_passed": False,
            "build_errors": ["No TSX component code found."],
            "hallucinated_props": [],
            "a11y_violations": ["No renderable JSX markup present."],
            "inline_style_count": 0,
            "is_responsive": False,
            "placeholder_leaks": [],
        }

    # 1. Check @sanity/ui imports
    imported_names: set[str] = set()
    for m in _IMPORT_RE.finditer(code):
        for token in m.group(1).split(","):
            clean = token.strip().split(" as ")[0].strip()
            if clean:
                imported_names.add(clean)
    if not imported_names:
        build_errors.append("Missing `import { ... } from '@sanity/ui'`.")
    for imp in sorted(imported_names):
        if imp not in COMPONENT_DOCS:
            build_errors.append(f"Unknown `@sanity/ui` import `{imp}`.")

    # 2. Inspect Sanity UI JSX tags and props
    used_components: set[str] = set()
    for m in _TAG_RE.finditer(code):
        comp = m.group(1)
        attr_str = m.group(2) or ""
        if comp not in COMPONENT_DOCS:
            continue
        used_components.add(comp)
        if imported_names and comp not in imported_names:
            build_errors.append(f"Component `<{comp}>` used without importing from `@sanity/ui`.")

        spec = COMPONENT_DOCS[comp]
        allowed = set(spec["allowed_props"].keys()) | GLOBAL_ALLOWED_PROPS
        forbidden = set(spec.get("forbidden_props", []))
        props = _parse_tag_props(attr_str)
        prop_map = {name: (sval, expr) for name, sval, expr in props}

        for pname, sval, expr in props:
            if pname in forbidden or pname not in allowed:
                msg = f"<{comp}> has unsupported prop `{pname}`"
                hallucinated_props.append(msg)
                build_errors.append(msg)
                continue

            val = sval if sval is not None else (expr.strip("\"'") if expr and expr[0] in "\"'" and expr[-1] == expr[0] else None)
            if pname == "tone" and val is not None and val not in VALID_TONES:
                msg = f"<{comp}> invalid tone='{val}' (allowed: {', '.join(VALID_TONES)})"
                hallucinated_props.append(msg)
                build_errors.append(msg)
            if pname == "mode" and val is not None:
                valid_m = ("default", "outline") if comp == "Badge" else VALID_MODES
                if val not in valid_m:
                    msg = f"<{comp}> invalid mode='{val}' (allowed: {', '.join(valid_m)})"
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

        # Component-specific required props & accessibility rules
        if comp == "Button":
            if "href" in prop_map:
                a11y_violations.append("<Button href=...> used for navigation; use <Link href=...> instead.")
            if "icon" in prop_map and "text" not in prop_map and "aria-label" not in prop_map:
                a11y_violations.append("Icon-only <Button> is missing `aria-label`.")
            if "onClick" in prop_map:
                _, oc_expr = prop_map["onClick"]
                if oc_expr and re.search(r"location\.href|navigate\(|router\.push|window\.open", oc_expr):
                    a11y_violations.append("<Button onClick> performs page navigation; use <Link href=...> instead.")

        if comp in {"Card", "Box"} and "onClick" in prop_map:
            a11y_violations.append(f"Clickable <{comp} onClick> breaks keyboard/a11y semantics; use <Button> or <Link>.")

        if comp in {"TextInput", "TextArea", "Select", "Switch"} and (
            "aria-label" not in prop_map and "aria-labelledby" not in prop_map
        ):
            a11y_violations.append(f"<{comp}> is missing `aria-label` or `aria-labelledby`.")

        if comp == "Dialog":
            if "id" not in prop_map:
                build_errors.append("<Dialog> is missing required `id` prop.")
            if "header" not in prop_map:
                a11y_violations.append("<Dialog> is missing required accessible `header` prop.")

        if comp == "Tab" and ("id" not in prop_map or "aria-controls" not in prop_map):
            a11y_violations.append("<Tab> must declare both `id` and `aria-controls`.")

        if comp == "TabPanel" and ("id" not in prop_map or "aria-labelledby" not in prop_map):
            a11y_violations.append("<TabPanel> must declare both `id` and `aria-labelledby`.")

    # 3. Check <img> alt text
    for img_m in _IMG_RE.finditer(code):
        attrs = img_m.group(1)
        if not re.search(r"\balt\s*=", attrs):
            a11y_violations.append("<img> element is missing an `alt` attribute.")

    # 4. Inline style count
    inline_style_count = len(_STYLE_RE.findall(code))

    # 5. Responsiveness check (Sanity UI responsive array props)
    is_responsive = bool(_RESPONSIVE_PROP_RE.search(code))

    # 6. Unreplaced chunk placeholder check
    for ph in CHUNK_PLACEHOLDERS:
        if ph in code:
            placeholder_leaks.append(f"Unreplaced chunk placeholder: '{ph}'")

    build_passed = len(build_errors) == 0 and len(used_components) > 0
    responsiveness_warnings = (
        ["No Sanity UI responsive array props found (e.g. columns={[1, 2, 3]}, direction={['column', 'row']}, padding={[3, 4]})."]
        if (require_responsive and not is_responsive)
        else []
    )
    ok = (
        build_passed
        and len(a11y_violations) == 0
        and inline_style_count == 0
        and len(responsiveness_warnings) == 0
        and len(placeholder_leaks) == 0
    )

    return {
        "ok": ok,
        "build_passed": build_passed,
        "used_components": sorted(used_components),
        "build_errors": build_errors,
        "hallucinated_props": hallucinated_props,
        "a11y_violations": a11y_violations,
        "inline_style_count": inline_style_count,
        "is_responsive": is_responsive,
        "responsiveness_warnings": responsiveness_warnings,
        "placeholder_leaks": placeholder_leaks,
    }
