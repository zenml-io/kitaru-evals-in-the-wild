"""Sanity UI structured JSON documentation schema (`kind: 'use-cases'`) and MCP code chunks (`kind: 'chunk'`)."""

from __future__ import annotations

from typing import Any

# Synthetic Sanity UI component specification modeled on Sanity's published JSON schema examples
# (`button-use-case.json` and `empty-state.json`), shared by v2/v3 docs tools and deterministic linting.
VALID_TONES = ("default", "transparent", "primary", "positive", "caution", "critical")
VALID_MODES = ("default", "ghost", "bleed")
VALID_ALIGN = ("flex-start", "center", "flex-end", "stretch", "baseline")
VALID_JUSTIFY = ("flex-start", "center", "flex-end", "space-between", "space-around", "space-evenly")
VALID_DIRECTION = ("row", "column", "row-reverse", "column-reverse")

COMPONENT_DOCS: dict[str, dict[str, Any]] = {
    "Button": {
        "component": "Button",
        "kind": "use-cases",
        "purpose": "Buttons trigger immediate actions within a surface.",
        "allowed_props": {
            "text": "string (visible label)",
            "tone": list(VALID_TONES),
            "mode": list(VALID_MODES),
            "icon": "ReactNode (when text is omitted, MUST include aria-label)",
            "type": ["button", "submit", "reset"],
            "disabled": "boolean",
            "onClick": "() => void",
            "padding": "number | number[] (0-7)",
            "fontSize": "number | number[] (0-4)",
            "space": "number | number[] (0-7)",
            "aria-label": "string (required for icon-only buttons)",
        },
        "forbidden_props": ["variant", "color", "size", "fullWidth", "href", "isLoading", "isDisabled"],
        "items": [
            {
                "description": "When the user needs to trigger an action such as submitting a form or confirming a change.",
                "stance": "recommended",
            },
            {
                "description": "When the action navigates to a different page.",
                "stance": "discouraged",
                "alternative": {
                    "identifier": "Link",
                    "rationale": "Links carry native navigation semantics.",
                },
            },
            {
                "description": "Rendering an icon-only Button without aria-label.",
                "stance": "discouraged",
                "alternative": {
                    "identifier": "aria-label",
                    "rationale": "Screen readers require an accessible name when visible text is omitted.",
                },
            },
        ],
    },
    "Link": {
        "component": "Link",
        "kind": "use-cases",
        "purpose": "Links navigate between views, routes, or external documentation.",
        "allowed_props": {
            "href": "string (required target URL or path)",
            "target": ["_self", "_blank"],
            "rel": "string",
            "muted": "boolean",
            "size": "number | number[] (0-4)",
            "aria-label": "string",
        },
        "forbidden_props": ["to", "variant", "color", "tone"],
        "items": [
            {
                "description": "When the user navigates to another route or documentation page.",
                "stance": "recommended",
            }
        ],
    },
    "Card": {
        "component": "Card",
        "kind": "use-cases",
        "purpose": "Cards define themed surfaces with padding, border, radius, and tone.",
        "allowed_props": {
            "padding": "number | number[] (0-7, use array like [3, 4] for responsive padding)",
            "radius": "number (0-6)",
            "border": "boolean",
            "borderBottom": "boolean",
            "borderTop": "boolean",
            "shadow": "number (0-5)",
            "tone": list(VALID_TONES),
            "sizing": ["border", "content"],
            "overflow": ["hidden", "auto", "visible"],
        },
        "forbidden_props": ["onClick", "variant", "elevation", "bg", "backgroundColor", "p"],
        "items": [
            {
                "description": "Surface container for panels, banners, and list items.",
                "stance": "recommended",
            },
            {
                "description": "Attaching onClick directly to Card instead of a Button or Link inside it.",
                "stance": "discouraged",
                "alternative": {
                    "identifier": "Button",
                    "rationale": "Clickable divs/cards break keyboard focus and screen-reader semantics.",
                },
            },
        ],
    },
    "Box": {
        "component": "Box",
        "kind": "use-cases",
        "purpose": "Generic spacing and sizing layout primitive.",
        "allowed_props": {
            "padding": "number | number[] (0-7)",
            "paddingX": "number | number[] (0-7)",
            "paddingY": "number | number[] (0-7)",
            "margin": "number | number[] (0-7)",
            "flex": "number | string",
            "width": "number | string | (number | string)[]",
        },
        "forbidden_props": ["onClick", "p", "m", "px", "py", "bg", "sx"],
        "items": [
            {"description": "Use Box layout props instead of inline style={{...}}.", "stance": "recommended"}
        ],
    },
    "Flex": {
        "component": "Flex",
        "kind": "use-cases",
        "purpose": "Flexbox container supporting responsive direction, alignment, justify, and gap.",
        "allowed_props": {
            "direction": "row | column | array of those (e.g. ['column', 'row'] for responsive layouts)",
            "align": list(VALID_ALIGN),
            "justify": list(VALID_JUSTIFY),
            "gap": "number | number[] (0-7)",
            "padding": "number | number[] (0-7)",
            "wrap": ["wrap", "nowrap", "wrap-reverse"],
            "flex": "number | string",
        },
        "forbidden_props": ["spacing", "flexDirection", "alignItems", "justifyContent", "p"],
        "items": [
            {
                "description": "Use direction={['column', 'row']} so toolbars and headers adapt across mobile and desktop.",
                "stance": "recommended",
            }
        ],
    },
    "Stack": {
        "component": "Stack",
        "kind": "use-cases",
        "purpose": "Vertical layout container that distributes uniform spacing between children.",
        "allowed_props": {
            "space": "number | number[] (0-7)",
            "padding": "number | number[] (0-7)",
        },
        "forbidden_props": ["gap", "spacing", "direction"],
        "items": [
            {
                "description": "Use `space` (NOT `gap` or `spacing`) on Stack.",
                "stance": "recommended",
            }
        ],
    },
    "Grid": {
        "component": "Grid",
        "kind": "use-cases",
        "purpose": "Responsive CSS Grid container.",
        "allowed_props": {
            "columns": "number | number[] (use [1, 2, 3] for mobile -> tablet -> desktop)",
            "gap": "number | number[] (0-7)",
            "gapX": "number | number[] (0-7)",
            "gapY": "number | number[] (0-7)",
            "padding": "number | number[] (0-7)",
        },
        "forbidden_props": ["cols", "spacing", "templateColumns"],
        "items": [
            {
                "description": "Always use responsive array syntax `columns={[1, 2, 3]}` for multi-card grids.",
                "stance": "recommended",
            }
        ],
    },
    "Heading": {
        "component": "Heading",
        "kind": "use-cases",
        "purpose": "Semantic heading typography.",
        "allowed_props": {
            "as": ["h1", "h2", "h3", "h4", "h5", "h6"],
            "size": "number | number[] (0-5)",
            "align": ["left", "center", "right"],
            "muted": "boolean",
        },
        "forbidden_props": ["level", "variant", "color"],
        "items": [{"description": "Use `as='h2'` and numeric `size` (0-5).", "stance": "recommended"}],
    },
    "Text": {
        "component": "Text",
        "kind": "use-cases",
        "purpose": "Body copy and secondary muted descriptions.",
        "allowed_props": {
            "size": "number | number[] (0-4)",
            "muted": "boolean",
            "weight": ["regular", "medium", "semibold", "bold"],
            "align": ["left", "center", "right"],
            "as": ["p", "span", "div"],
        },
        "forbidden_props": ["variant", "color", "fontSize"],
        "items": [{"description": "Use `muted` boolean instead of inline color styles.", "stance": "recommended"}],
    },
    "Label": {
        "component": "Label",
        "kind": "use-cases",
        "purpose": "Uppercase compact label for form fields and metadata sections.",
        "allowed_props": {
            "size": "number | number[] (0-4)",
            "muted": "boolean",
            "htmlFor": "string",
            "as": ["label", "span", "div"],
        },
        "forbidden_props": ["variant", "color", "for"],
        "items": [{"description": "Pair `as='label' htmlFor='...'` with form inputs.", "stance": "recommended"}],
    },
    "Badge": {
        "component": "Badge",
        "kind": "use-cases",
        "purpose": "Compact status indicator.",
        "allowed_props": {
            "tone": list(VALID_TONES),
            "mode": ["default", "outline"],
            "fontSize": "number (0-4)",
            "padding": "number (0-4)",
            "radius": "number (0-6)",
        },
        "forbidden_props": ["variant", "color", "status"],
        "items": [
            {
                "description": "Use valid Sanity tones: default, primary, positive, caution, critical (NEVER success, warning, danger, error, info).",
                "stance": "recommended",
            }
        ],
    },
    "Code": {
        "component": "Code",
        "kind": "use-cases",
        "purpose": "Monospace snippet block for JSON, GROQ, or schema code.",
        "allowed_props": {
            "language": "string",
            "size": "number (0-4)",
            "weight": ["regular", "medium", "semibold", "bold"],
        },
        "forbidden_props": ["variant", "color"],
        "items": [{"description": "Display JSON or GROQ inside `<Code language='json'>`.", "stance": "recommended"}],
    },
    "TextInput": {
        "component": "TextInput",
        "kind": "use-cases",
        "purpose": "Single-line text input.",
        "allowed_props": {
            "id": "string",
            "value": "string",
            "placeholder": "string",
            "type": ["text", "url", "email", "search"],
            "onChange": "(event) => void",
            "disabled": "boolean",
            "readOnly": "boolean",
            "aria-label": "string (required for screen readers)",
            "fontSize": "number (0-4)",
            "padding": "number (0-5)",
        },
        "forbidden_props": ["label", "helperText", "isDisabled", "variant", "size"],
        "items": [{"description": "Always include `aria-label` (and pair with `<Label as='label' htmlFor=...>`).", "stance": "recommended"}],
    },
    "TextArea": {
        "component": "TextArea",
        "kind": "use-cases",
        "purpose": "Multi-line text input.",
        "allowed_props": {
            "id": "string",
            "value": "string",
            "placeholder": "string",
            "rows": "number",
            "onChange": "(event) => void",
            "disabled": "boolean",
            "aria-label": "string (required for screen readers)",
            "fontSize": "number (0-4)",
            "padding": "number (0-5)",
        },
        "forbidden_props": ["label", "helperText", "isDisabled", "variant"],
        "items": [{"description": "Always include `aria-label`.", "stance": "recommended"}],
    },
    "Select": {
        "component": "Select",
        "kind": "use-cases",
        "purpose": "Native accessible select dropdown.",
        "allowed_props": {
            "id": "string",
            "value": "string",
            "onChange": "(event) => void",
            "disabled": "boolean",
            "aria-label": "string (required for screen readers)",
            "fontSize": "number (0-4)",
            "padding": "number (0-5)",
        },
        "forbidden_props": ["options", "label", "isDisabled", "variant"],
        "items": [{"description": "Render `<option>` children inside `<Select aria-label='...'>`.", "stance": "recommended"}],
    },
    "Switch": {
        "component": "Switch",
        "kind": "use-cases",
        "purpose": "Boolean toggle switch.",
        "allowed_props": {
            "id": "string",
            "checked": "boolean",
            "onChange": "(event) => void",
            "disabled": "boolean",
            "aria-label": "string (required for screen readers)",
        },
        "forbidden_props": ["isChecked", "label", "isDisabled", "color"],
        "items": [{"description": "Use `checked` (NOT `isChecked`) and always provide `aria-label`.", "stance": "recommended"}],
    },
    "Dialog": {
        "component": "Dialog",
        "kind": "use-cases",
        "purpose": "Accessible modal dialog with header, body, and footer actions.",
        "allowed_props": {
            "id": "string (required unique dialog id)",
            "header": "string (required accessible title)",
            "onClose": "() => void",
            "width": "number | number[] (0-4)",
            "zOffset": "number",
            "footer": "ReactNode",
        },
        "forbidden_props": ["open", "isOpen", "title", "onDismiss", "size"],
        "items": [
            {
                "description": "Always pass `id`, `header`, and `onClose` (NEVER `isOpen` or `title`).",
                "stance": "recommended",
            }
        ],
    },
    "TabList": {
        "component": "TabList",
        "kind": "use-cases",
        "purpose": "Container for Tab triggers.",
        "allowed_props": {"space": "number | number[] (0-5)"},
        "forbidden_props": ["activeKey", "value", "onChange"],
        "items": [{"description": "Wrap `<Tab>` items inside `<TabList space={2}>`.", "stance": "recommended"}],
    },
    "Tab": {
        "component": "Tab",
        "kind": "use-cases",
        "purpose": "Single tab button linked to a TabPanel via aria-controls.",
        "allowed_props": {
            "id": "string (required)",
            "aria-controls": "string (required matching TabPanel id)",
            "label": "string (visible tab text)",
            "selected": "boolean",
            "onClick": "() => void",
            "tone": list(VALID_TONES),
        },
        "forbidden_props": ["value", "active", "isSelected", "title"],
        "items": [{"description": "Always set `id`, `aria-controls`, `label`, and `selected`.", "stance": "recommended"}],
    },
    "TabPanel": {
        "component": "TabPanel",
        "kind": "use-cases",
        "purpose": "Content region linked to its Tab via aria-labelledby.",
        "allowed_props": {
            "id": "string (required matching Tab aria-controls)",
            "aria-labelledby": "string (required matching Tab id)",
            "hidden": "boolean",
        },
        "forbidden_props": ["value", "active"],
        "items": [{"description": "Always set `id` and `aria-labelledby`.", "stance": "recommended"}],
    },
}

# Reusable MCP Chunks matching PJ Onori's exact `empty-state.json` schema.
DESIGN_CHUNKS: dict[str, dict[str, Any]] = {
    "empty-state": {
        "kind": "chunk",
        "identifier": "empty-state",
        "name": "Empty state",
        "description": "A centered message with an action for when a list has nothing to show.",
        "code": {
            "language": "tsx",
            "code": (
                '<Card padding={[4, 5, 6]} radius={2} border>\n'
                '  <Flex align="center" direction="column" gap={3} padding={[3, 4, 6]}>\n'
                '    <Text muted>No documents yet</Text>\n'
                '    <Button text="Create document" tone="primary" />\n'
                '  </Flex>\n'
                '</Card>'
            ),
        },
        "documentBlocks": [
            {
                "kind": "use-cases",
                "items": [
                    {
                        "description": "Fill an empty list or search result instead of rendering nothing.",
                        "stance": "recommended",
                    }
                ],
            }
        ],
        "agentDocumentBlocks": [
            {
                "kind": "checklist",
                "items": [
                    {
                        "label": "Replace the placeholder message ('No documents yet') and button label ('Create document') with copy for the actual context.",
                        "level": "must",
                    }
                ],
            }
        ],
    },
    "navigation-header": {
        "kind": "chunk",
        "identifier": "navigation-header",
        "name": "Navigation header bar",
        "description": "Responsive top bar pairing semantic Link navigation with immediate Button actions.",
        "code": {
            "language": "tsx",
            "code": (
                '<Card padding={[3, 4]} borderBottom>\n'
                '  <Flex direction={["column", "row"]} align="center" justify="space-between" gap={3}>\n'
                '    <Flex align="center" gap={4}>\n'
                '      <Link href="/items">All Items</Link>\n'
                '      <Link href="/assets">Assets</Link>\n'
                '    </Flex>\n'
                '    <Flex align="center" gap={2}>\n'
                '      <Button text="Primary Action" tone="primary" />\n'
                '      <Button icon={<span>⚙</span>} mode="ghost" aria-label="Open settings" />\n'
                '    </Flex>\n'
                '  </Flex>\n'
                '</Card>'
            ),
        },
        "documentBlocks": [
            {
                "kind": "use-cases",
                "items": [
                    {
                        "description": "Use Link for route navigation and Button strictly for immediate actions.",
                        "stance": "recommended",
                    }
                ],
            }
        ],
        "agentDocumentBlocks": [
            {
                "kind": "checklist",
                "items": [
                    {
                        "label": "Replace placeholder href paths, link labels, and button text with exact routes and actions requested.",
                        "level": "must",
                    },
                    {
                        "label": "Keep aria-label on every icon-only Button.",
                        "level": "must",
                    },
                ],
            }
        ],
    },
    "responsive-card-grid": {
        "kind": "chunk",
        "identifier": "responsive-card-grid",
        "name": "Responsive card grid",
        "description": "1/2/3-column responsive card grid with headings, status badges, and per-card actions.",
        "code": {
            "language": "tsx",
            "code": (
                '<Grid columns={[1, 2, 3]} gap={[3, 4]} padding={[3, 4]}>\n'
                '  <Card padding={[3, 4]} radius={2} border>\n'
                '    <Stack space={3}>\n'
                '      <Flex align="center" justify="space-between" gap={2}>\n'
                '        <Heading as="h3" size={1}>Template Title</Heading>\n'
                '        <Badge tone="positive">Ready</Badge>\n'
                '      </Flex>\n'
                '      <Text size={1} muted>Placeholder description</Text>\n'
                '      <Button text="Select" tone="primary" mode="ghost" />\n'
                '    </Stack>\n'
                '  </Card>\n'
                '</Grid>'
            ),
        },
        "documentBlocks": [
            {
                "kind": "use-cases",
                "items": [
                    {"description": "Display 3+ uniform cards that reflow from 1 to 3 columns.", "stance": "recommended"}
                ],
            }
        ],
        "agentDocumentBlocks": [
            {
                "kind": "checklist",
                "items": [
                    {
                        "label": "Replace 'Template Title' and 'Placeholder description' with real domain cards requested by the task.",
                        "level": "must",
                    },
                    {
                        "label": "Keep columns={[1, 2, 3]} and use only valid Sanity Badge tones (default/primary/positive/caution/critical).",
                        "level": "must",
                    },
                ],
            }
        ],
    },
    "settings-form-section": {
        "kind": "chunk",
        "identifier": "settings-form-section",
        "name": "Accessible settings form section",
        "description": "Responsive card form with labeled TextInput, Select, Switch, and primary submit Button.",
        "code": {
            "language": "tsx",
            "code": (
                '<Card padding={[3, 4, 5]} radius={2} border>\n'
                '  <Stack space={4}>\n'
                '    <Heading as="h2" size={2}>Section Title</Heading>\n'
                '    <Stack space={2}>\n'
                '      <Label as="label" htmlFor="field-id">Field Label</Label>\n'
                '      <TextInput id="field-id" aria-label="Field Label" placeholder="Enter value" />\n'
                '    </Stack>\n'
                '    <Flex direction={["column", "row"]} align="center" justify="space-between" gap={3}>\n'
                '      <Switch id="toggle-id" aria-label="Enable feature" checked={true} />\n'
                '      <Button type="submit" text="Save" tone="primary" />\n'
                '    </Flex>\n'
                '  </Stack>\n'
                '</Card>'
            ),
        },
        "documentBlocks": [
            {
                "kind": "use-cases",
                "items": [
                    {"description": "Group related configuration fields with explicit accessible labels.", "stance": "recommended"}
                ],
            }
        ],
        "agentDocumentBlocks": [
            {
                "kind": "checklist",
                "items": [
                    {
                        "label": "Replace 'Section Title' and 'Field Label' with the exact settings requested.",
                        "level": "must",
                    },
                    {
                        "label": "Keep aria-label on every TextInput, TextArea, Select, and Switch.",
                        "level": "must",
                    },
                ],
            }
        ],
    },
    "filter-toolbar": {
        "kind": "chunk",
        "identifier": "filter-toolbar",
        "name": "Responsive filter and icon-action toolbar",
        "description": "Search input, filter Select, primary action Button, and accessible icon-only utility buttons.",
        "code": {
            "language": "tsx",
            "code": (
                '<Card padding={[3, 4]} radius={2} border>\n'
                '  <Flex direction={["column", "row"]} align="center" justify="space-between" gap={3}>\n'
                '    <Flex direction={["column", "row"]} align="center" gap={2} flex={1}>\n'
                '      <TextInput aria-label="Search documents" placeholder="Search items..." />\n'
                '      <Select aria-label="Filter status">\n'
                '        <option value="all">All</option>\n'
                '      </Select>\n'
                '    </Flex>\n'
                '    <Flex align="center" gap={2}>\n'
                '      <Button text="Create" tone="primary" />\n'
                '      <Button icon={<span>↻</span>} mode="ghost" aria-label="Refresh list" />\n'
                '    </Flex>\n'
                '  </Flex>\n'
                '</Card>'
            ),
        },
        "documentBlocks": [
            {
                "kind": "use-cases",
                "items": [
                    {"description": "Toolbar above document lists or asset galleries.", "stance": "recommended"}
                ],
            }
        ],
        "agentDocumentBlocks": [
            {
                "kind": "checklist",
                "items": [
                    {
                        "label": "Replace 'Search items...' and filter options with the task's domain wording.",
                        "level": "must",
                    }
                ],
            }
        ],
    },
    "confirmation-dialog": {
        "kind": "chunk",
        "identifier": "confirmation-dialog",
        "name": "Destructive confirmation dialog",
        "description": "Sanity UI Dialog with id, header, warning text, Cancel bleed button, and critical confirm button.",
        "code": {
            "language": "tsx",
            "code": (
                '<Dialog id="confirm-dialog" header="Confirm action" width={[1, 1, 2]} onClose={() => {}}>\n'
                '  <Box padding={[3, 4]}>\n'
                '    <Stack space={4}>\n'
                '      <Text>Are you sure you want to proceed?</Text>\n'
                '      <Flex direction={["column", "row"]} justify="flex-end" gap={2}>\n'
                '        <Button text="Cancel" mode="bleed" />\n'
                '        <Button text="Confirm" tone="critical" />\n'
                '      </Flex>\n'
                '    </Stack>\n'
                '  </Box>\n'
                '</Dialog>'
            ),
        },
        "documentBlocks": [
            {
                "kind": "use-cases",
                "items": [
                    {"description": "Confirm irreversible operations like deleting a dataset or unpublishing.", "stance": "recommended"}
                ],
            }
        ],
        "agentDocumentBlocks": [
            {
                "kind": "checklist",
                "items": [
                    {
                        "label": "Replace 'Confirm action' and 'Are you sure you want to proceed?' with specific impact messaging.",
                        "level": "must",
                    },
                    {
                        "label": "Use tone='critical' or tone='caution' (never tone='danger').",
                        "level": "must",
                    },
                ],
            }
        ],
    },
    "tabbed-inspector": {
        "kind": "chunk",
        "identifier": "tabbed-inspector",
        "name": "Tabbed inspector panel",
        "description": "Accessible TabList, Tab, and TabPanel wiring with responsive padding and Code display.",
        "code": {
            "language": "tsx",
            "code": (
                '<Card padding={[3, 4]} radius={2} border>\n'
                '  <Stack space={4}>\n'
                '    <TabList space={2}>\n'
                '      <Tab id="tab-one" aria-controls="panel-one" label="Tab One" selected={true} />\n'
                '      <Tab id="tab-two" aria-controls="panel-two" label="Tab Two" selected={false} />\n'
                '    </TabList>\n'
                '    <TabPanel id="panel-one" aria-labelledby="tab-one">\n'
                '      <Text>Primary content</Text>\n'
                '    </TabPanel>\n'
                '    <TabPanel id="panel-two" aria-labelledby="tab-two" hidden>\n'
                '      <Code language="json">{`{"status": "ok"}`}</Code>\n'
                '    </TabPanel>\n'
                '  </Stack>\n'
                '</Card>'
            ),
        },
        "documentBlocks": [
            {
                "kind": "use-cases",
                "items": [
                    {"description": "Switch between multiple document or query views without losing state.", "stance": "recommended"}
                ],
            }
        ],
        "agentDocumentBlocks": [
            {
                "kind": "checklist",
                "items": [
                    {
                        "label": "Replace 'Tab One' and 'Tab Two' with the exact tab names and content requested.",
                        "level": "must",
                    }
                ],
            }
        ],
    },
}
