"""Tree-sitter TSX AST linter for the synthetic Sanity UI component schema."""

from __future__ import annotations

import re
from typing import Any

import tree_sitter_typescript as ts_typescript
from tree_sitter import Language, Node, Parser

from sanity_design_system_evals.schema import (
    COMPONENT_DOCS,
    VALID_ALIGN,
    VALID_DIRECTION,
    VALID_JUSTIFY,
    VALID_MODES,
    VALID_TONES,
)

TSX_PARSER = Parser(Language(ts_typescript.language_tsx()))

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


def extract_tsx_code(raw: str) -> str:
    """Return the fenced code block importing `@sanity/ui` (falling back to first TSX block or raw text)."""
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
    """Collect literal string values inside expressions (strings, arrays, ternaries)."""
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


def lint_sanity_tsx(raw_output: str, *, require_responsive: bool = True) -> dict[str, Any]:
    """Deterministically validate TSX against the synthetic Sanity UI schema using tree-sitter."""
    code = extract_tsx_code(raw_output)
    spec_errors: list[str] = []
    hallucinated_props: list[str] = []
    a11y_violations: list[str] = []
    placeholder_leaks: list[str] = []

    if not code or "<" not in code:
        return {
            "ok": False,
            "spec_conformant": False,
            "used_components": [],
            "spec_errors": ["No TSX component code found."],
            "hallucinated_props": [],
            "a11y_violations": ["No renderable JSX markup present."],
            "inline_style_count": 0,
            "is_responsive": False,
            "responsiveness_warnings": ["No TSX component found."],
            "placeholder_leaks": [],
        }

    src = code.encode("utf-8")
    tree = TSX_PARSER.parse(src)
    if tree.root_node.has_error:
        spec_errors.append("TSX syntax error or mismatched JSX tag detected by tree-sitter parser.")

    nodes = _walk(tree.root_node)

    # 1. Inspect `@sanity/ui` imports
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
        if imp not in COMPONENT_DOCS:
            spec_errors.append(f"Unknown `@sanity/ui` import `{imp}`.")

    # 2. Inspect JSX elements via AST (comments and strings are automatically ignored)
    used_components: set[str] = set()
    inline_style_count = 0
    valid_responsive_found = False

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
                a11y_violations.append("<img> element is missing an `alt` attribute.")
            continue

        if tag_name not in COMPONENT_DOCS:
            continue

        used_components.add(tag_name)
        if imported_names and tag_name not in imported_names:
            spec_errors.append(f"Component `<{tag_name}>` used without importing from `@sanity/ui`.")

        spec = COMPONENT_DOCS[tag_name]
        forbidden = set(spec.get("forbidden_props", []))
        allowed = (set(spec["allowed_props"].keys()) | GLOBAL_ALLOWED_PROPS) - forbidden

        for pname, pval_node in attrs.items():
            if pname not in allowed:
                msg = f"<{tag_name}> has unsupported prop `{pname}`"
                hallucinated_props.append(msg)
                spec_errors.append(msg)
                continue

            enum_allowed = ENUM_VALIDATORS.get((tag_name, pname))
            prop_enum_ok = True
            if enum_allowed is not None and pval_node is not None:
                literals = _collect_string_literals(pval_node, src)
                for lit in literals:
                    if lit not in enum_allowed:
                        prop_enum_ok = False
                        msg = f"<{tag_name}> invalid {pname}='{lit}' (allowed: {', '.join(enum_allowed)})"
                        hallucinated_props.append(msg)
                        spec_errors.append(msg)

            if pname in RESPONSIVE_PROP_NAMES and _is_multi_item_array(pval_node) and prop_enum_ok:
                valid_responsive_found = True

        # Component-specific required props & accessibility checks
        if tag_name == "Button":
            if "href" in attrs:
                a11y_violations.append("<Button href=...> used for navigation; use <Link href=...> instead.")
            if "onClick" in attrs and attrs["onClick"] is not None:
                oc_text = _text(attrs["onClick"], src)
                if re.search(r"location\.href|navigate\(|router\.push|window\.open", oc_text):
                    a11y_violations.append("<Button onClick> performs page navigation; use <Link href=...> instead.")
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
                a11y_violations.append("Icon-only <Button> is missing `aria-label`.")

        if tag_name in {"Card", "Box"} and "onClick" in attrs:
            a11y_violations.append(f"Clickable <{tag_name} onClick> breaks keyboard/a11y semantics; use <Button> or <Link>.")

        if tag_name in {"TextInput", "TextArea", "Select", "Switch"} and (
            "aria-label" not in attrs and "aria-labelledby" not in attrs
        ):
            a11y_violations.append(f"<{tag_name}> is missing `aria-label` or `aria-labelledby`.")

        if tag_name == "Dialog":
            if "id" not in attrs:
                spec_errors.append("<Dialog> is missing required `id` prop.")
            if "header" not in attrs:
                a11y_violations.append("<Dialog> is missing required accessible `header` prop.")

        if tag_name == "Tab" and ("id" not in attrs or "aria-controls" not in attrs):
            a11y_violations.append("<Tab> must declare both `id` and `aria-controls`.")

        if tag_name == "TabPanel" and ("id" not in attrs or "aria-labelledby" not in attrs):
            a11y_violations.append("<TabPanel> must declare both `id` and `aria-labelledby`.")

    # 3. Unreplaced chunk placeholder check
    for ph in CHUNK_PLACEHOLDERS:
        if ph in code:
            placeholder_leaks.append(f"Unreplaced chunk placeholder: '{ph}'")

    has_components = len(used_components) > 0
    spec_conformant = len(spec_errors) == 0 and has_components
    is_responsive = valid_responsive_found and has_components
    responsiveness_warnings = (
        ["No valid Sanity UI responsive array props found (e.g. columns={[1, 2, 3]}, direction={['column', 'row']}, padding={[3, 4]})."]
        if (require_responsive and not is_responsive)
        else []
    )
    ok = (
        spec_conformant
        and len(a11y_violations) == 0
        and inline_style_count == 0
        and len(responsiveness_warnings) == 0
        and len(placeholder_leaks) == 0
    )

    return {
        "ok": ok,
        "spec_conformant": spec_conformant,
        "used_components": sorted(used_components),
        "spec_errors": spec_errors,
        "hallucinated_props": hallucinated_props,
        "a11y_violations": a11y_violations,
        "inline_style_count": inline_style_count,
        "is_responsive": is_responsive,
        "responsiveness_warnings": responsiveness_warnings,
        "placeholder_leaks": placeholder_leaks,
    }
