"""Reads the components of a KiCad project directly from its schematic files.

No KiCad installation is needed. Supports the s-expression schematic format; sheets that are used
several times are resolved through the instance data written by KiCad 7 and newer.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)', re.DOTALL)
_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t"}


class KicadError(Exception):
    """The project could not be read."""


@dataclass
class Component:
    reference: str
    value: str
    footprint: str
    properties: dict[str, str] = field(default_factory=dict)
    dnp: bool = False
    in_bom: bool = True


def parse_sexpr(text: str) -> list:
    """Parses one s-expression into nested lists of strings."""
    root: list = []
    stack = [root]
    for match in _TOKEN.finditer(text):
        quoted, paren, atom = match.groups()
        if paren == "(":
            node: list = []
            stack[-1].append(node)
            stack.append(node)
        elif paren == ")":
            stack.pop()
            if not stack:
                raise KicadError("unbalanced parentheses")
        elif atom is not None:
            stack[-1].append(atom)
        else:
            stack[-1].append(_ESCAPE.sub(lambda m: _ESCAPES.get(m[1], m[1]), quoted))
    if len(stack) != 1 or len(root) != 1 or not isinstance(root[0], list):
        raise KicadError("not a valid KiCad file")
    return root[0]


def _children(node: list, name: str) -> list[list]:
    return [child for child in node if isinstance(child, list) and child and child[0] == name]


def _value(node: list, name: str, default: str = "") -> str:
    for child in _children(node, name):
        # KiCad 7 and older also write flags as a bare "(dnp)".
        return child[1] if len(child) > 1 else "yes"
    return default


def _properties(node: list) -> dict[str, str]:
    result = {}
    for prop in _children(node, "property"):
        # Private properties are written as (property private "name" "value" ...).
        strings = [item for item in prop[1:] if isinstance(item, str)]
        if strings[:1] == ["private"] and len(strings) > 2:
            strings = strings[1:]
        if len(strings) >= 2:
            # Older KiCad versions write "~" for an empty text.
            result[strings[0]] = "" if strings[1] == "~" else strings[1]
    return result


def find_project(path: Path) -> Path:
    """Returns the .kicad_pro file for a project folder or file."""
    if path.is_file() and path.suffix == ".kicad_pro":
        return path
    if not path.is_dir():
        raise KicadError(f"'{path}' is neither a folder nor a .kicad_pro file")
    projects = sorted(path.glob("*.kicad_pro"))
    if not projects:
        raise KicadError(f"no .kicad_pro file found in '{path}'")
    if len(projects) > 1:
        names = ", ".join(p.name for p in projects)
        raise KicadError(f"several projects found in '{path}' ({names}); pass the path of the .kicad_pro file")
    return projects[0]


def _root_schematics(project: Path) -> list[Path]:
    # KiCad 10 projects can have several top-level sheets.
    try:
        settings = json.loads(project.read_text(encoding="utf-8"))
    except ValueError as error:
        raise KicadError(f"'{project}' is not valid JSON: {error}") from error
    sheets = (settings.get("schematic") or {}).get("top_level_sheets") or []
    names = [sheet["filename"] for sheet in sheets if sheet.get("filename")]
    return [project.parent / name for name in names] or [project.with_suffix(".kicad_sch")]


def read_components(project: Path) -> list[Component]:
    """Returns all components of the project, one entry per reference designator."""
    files: dict[Path, list] = {}
    components: dict[str, Component] = {}

    def load(path: Path) -> list:
        path = path.resolve()
        if path not in files:
            try:
                tree = parse_sexpr(path.read_text(encoding="utf-8"))
            except FileNotFoundError as error:
                raise KicadError(f"schematic '{path}' does not exist") from error
            except (KicadError, UnicodeDecodeError) as error:
                raise KicadError(f"cannot read schematic '{path}': {error}") from error
            if tree[:1] != ["kicad_sch"]:
                raise KicadError(f"'{path}' is not a KiCad schematic")
            files[path] = tree
        return files[path]

    def visit(path: Path, sheet_path: str, ancestors: tuple[Path, ...], dnp: bool, in_bom: bool) -> None:
        if path.resolve() in ancestors:
            raise KicadError(f"sheet '{path}' contains itself")
        tree = load(path)
        sheet_path = sheet_path or "/" + _value(tree, "uuid")

        for symbol in _children(tree, "symbol"):
            properties = _properties(symbol)
            reference = _reference(symbol, sheet_path) or properties.get("Reference", "")
            if reference.startswith("#"):  # power symbols and flags
                continue
            component = Component(
                reference=reference,
                value=properties.get("Value", ""),
                footprint=properties.get("Footprint", ""),
                properties=properties,
                dnp=dnp or _value(symbol, "dnp", "no") == "yes",
                in_bom=in_bom and _value(symbol, "in_bom", "yes") == "yes",
            )
            # The units of a multi-unit symbol share a reference and count as one component.
            # Symbols that are not annotated yet ("R?") are all separate components.
            key = reference
            if not reference or reference.endswith("?"):
                key = f"{reference} {sheet_path}/{_value(symbol, 'uuid')}"
            known = components.setdefault(key, component)
            if known is not component:
                for name, text in properties.items():
                    if text and not known.properties.get(name):
                        known.properties[name] = text

        for sheet in _children(tree, "sheet"):
            properties = _properties(sheet)
            name = properties.get("Sheetfile") or properties.get("Sheet file")
            if not name:
                raise KicadError(f"a sheet in '{path}' has no file name")
            visit(
                path.parent / name,
                f"{sheet_path}/{_value(sheet, 'uuid')}",
                (*ancestors, path.resolve()),
                dnp or _value(sheet, "dnp", "no") == "yes",
                in_bom and _value(sheet, "in_bom", "yes") == "yes",
            )

    for root in _root_schematics(project):
        visit(root, "", (), False, True)
    return sorted(components.values(), key=lambda c: natural_key(c.reference))


def _reference(symbol: list, sheet_path: str) -> str:
    for instances in _children(symbol, "instances"):
        for project in _children(instances, "project"):
            for path in _children(project, "path"):
                if path[1] == sheet_path:
                    return _value(path, "reference")
    return ""


def natural_key(text: str) -> list:
    """Sort key that puts R2 before R10."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.findall(r"[0-9]+|[^0-9]+", text)]
