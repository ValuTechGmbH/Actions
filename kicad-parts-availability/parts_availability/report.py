"""Renders the result as Markdown (job summary), HTML, CSV and JSON."""

from __future__ import annotations

import csv
import html
import io
import json
import re

from .check import AVAILABLE, ERROR, INSUFFICIENT, NOT_FOUND, OUT_OF_STOCK, UNAVAILABLE, Part, Result, Unchecked

LABELS = {
    AVAILABLE: "✅ Available",
    INSUFFICIENT: "⚠️ Not enough stock",
    OUT_OF_STOCK: "❌ Out of stock",
    NOT_FOUND: "❓ Unknown part number",
    ERROR: "🚫 Check failed",
}
# Problems first.
_ORDER = (ERROR, NOT_FOUND, OUT_OF_STOCK, INSUFFICIENT, AVAILABLE)

_PART_HEADERS = ["Status", "Part", "MPN", "References", "Value", "Needed", "JLC Stock", "My Stock", "Library", "Vendor"]
_OTHER_HEADERS = ["Reference", "Value", "Footprint", "Reason"]


def _sorted_parts(result: Result) -> list[Part]:
    return sorted(result.parts, key=lambda part: _ORDER.index(part.status))


def _part_row(part: Part) -> list[str]:
    info = part.info
    return [
        LABELS[part.status],
        part.number,
        info.mpn if info else "",
        ", ".join(c.reference for c in part.components),
        ", ".join(dict.fromkeys(c.value for c in part.components)),
        str(part.needed),
        str(info.stock) if info else "",
        str(info.own_stock) if info and info.own_stock is not None else "",
        info.category if info else "",
        part.vendor.name,
    ]


def _other_row(item: Unchecked) -> list[str]:
    return [item.component.reference, item.component.value, item.component.footprint, item.reason]


def _counts(result: Result) -> list[tuple[str, int]]:
    counts = [
        (LABELS[AVAILABLE], len(result.with_status(AVAILABLE))),
        ("❌ Unavailable", len(result.with_status(*UNAVAILABLE))),
        (LABELS[ERROR], len(result.with_status(ERROR))),
        ("➖ Unchecked components", len(result.unchecked)),
    ]
    return [(label, count) for label, count in counts if count or label != LABELS[ERROR]]


def _boards(result: Result) -> str:
    return f"{result.board_quantity} board{'s' if result.board_quantity != 1 else ''}"


# Markdown


def _md(text: str) -> str:
    # Schematic texts must not be able to break the table or inject markup.
    text = html.escape(re.sub(r"\s+", " ", text), quote=False)
    return re.sub(r"([\\`*_\[\]|~#@])", lambda m: f"&#{ord(m[1])};", text)


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = [headers, ["---"] * len(headers), *rows]
    return "\n".join("| " + " | ".join(line) + " |" for line in lines)


def markdown(result: Result) -> str:
    blocks = [
        f"## Parts availability: {_md(result.project)}",
        " · ".join(f"{label}: **{count}**" for label, count in _counts(result)) + f" · for {_boards(result)}",
    ]
    if result.errors:
        blocks.append("> [!CAUTION]\n" + "\n".join(f"> {_md(text)}  " for text in result.errors))
    if result.warnings:
        blocks.append("> [!WARNING]\n" + "\n".join(f"> {_md(text)}  " for text in result.warnings))
    if result.parts:
        rows = []
        for part in _sorted_parts(result):
            row = [_md(cell) for cell in _part_row(part)]
            row[1] = f"[{part.number}]({part.vendor.url(part.number)})"
            rows.append(row)
        blocks += ["### Checked parts", _md_table(_PART_HEADERS, rows)]
    if result.unchecked:
        rows = [[_md(cell) for cell in _other_row(item)] for item in result.unchecked]
        blocks += ["### Unchecked components", _md_table(_OTHER_HEADERS, rows)]
    if result.skipped:
        rows = [[_md(cell) for cell in _other_row(item)] for item in result.skipped]
        blocks += [
            f"<details><summary>Skipped components, DNP or not in BOM ({len(result.skipped)})</summary>",
            _md_table(_OTHER_HEADERS, rows),
            "</details>",
        ]
    return "\n\n".join(blocks) + "\n"


# HTML

_STYLE = """
body { font: 14px/1.5 system-ui, sans-serif; margin: 2rem; color: #1f2328; }
table { border-collapse: collapse; margin-bottom: 2rem; }
th, td { border: 1px solid #d1d9e0; padding: .35rem .6rem; text-align: left; vertical-align: top; }
th { background: #f6f8fa; }
.unavailable { background: #ffebe9; }
.insufficient { background: #fff8c5; }
.error { color: #b42318; }
"""


def _html_table(headers: list[str], rows: list[tuple[str, list[str]]]) -> str:
    head = "".join(f"<th>{html.escape(text)}</th>" for text in headers)
    body = "\n".join(
        f'<tr class="{style}">' + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>" for style, cells in rows
    )
    return f"<table>\n<thead><tr>{head}</tr></thead>\n<tbody>\n{body}\n</tbody>\n</table>"


def html_page(result: Result) -> str:
    title = html.escape(f"Parts availability: {result.project}")
    counts = " · ".join(f"{label}: <b>{count}</b>" for label, count in _counts(result))
    blocks = [f"<h1>{title}</h1>", f"<p>{counts} · for {_boards(result)}</p>"]
    blocks += [f'<p class="error"><b>Error:</b> {html.escape(text)}</p>' for text in result.errors]
    blocks += [f"<p><b>Warning:</b> {html.escape(text)}</p>" for text in result.warnings]
    if result.parts:
        rows = []
        for part in _sorted_parts(result):
            cells = [html.escape(cell) for cell in _part_row(part)]
            cells[1] = f'<a href="{html.escape(part.vendor.url(part.number))}">{html.escape(part.number)}</a>'
            style = {INSUFFICIENT: "insufficient", AVAILABLE: "", ERROR: ""}.get(part.status, "unavailable")
            rows.append((style, cells))
        blocks += ["<h2>Checked parts</h2>", _html_table(_PART_HEADERS, rows)]
    for heading, items in (
        ("Unchecked components", result.unchecked),
        ("Skipped components, DNP or not in BOM", result.skipped),
    ):
        if items:
            rows = [("", [html.escape(cell) for cell in _other_row(item)]) for item in items]
            blocks += [f"<h2>{heading}</h2>", _html_table(_OTHER_HEADERS, rows)]
    content = "\n".join(blocks)
    return (
        f'<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>{title}</title>\n'
        f"<style>{_STYLE}</style>\n</head>\n<body>\n{content}\n</body>\n</html>\n"
    )


# Machine-readable


def _records(result: Result) -> list[dict]:
    records = []
    for part in _sorted_parts(result):
        info = part.info
        records.append(
            {
                "status": part.status,
                "vendor": part.vendor.id,
                "part_number": part.number,
                "mpn": info.mpn if info else "",
                "description": info.description if info else "",
                "library": info.category if info else "",
                "references": [c.reference for c in part.components],
                "value": ", ".join(dict.fromkeys(c.value for c in part.components)),
                "footprint": ", ".join(dict.fromkeys(c.footprint for c in part.components)),
                "needed": part.needed,
                "stock": info.stock if info else None,
                "own_stock": info.own_stock if info else None,
                "reason": "",
            }
        )
    for status, items in (("unchecked", result.unchecked), ("skipped", result.skipped)):
        for item in items:
            records.append(
                {
                    "status": status,
                    "vendor": "",
                    "part_number": "",
                    "mpn": "",
                    "description": "",
                    "library": "",
                    "references": [item.component.reference],
                    "value": item.component.value,
                    "footprint": item.component.footprint,
                    "needed": None,
                    "stock": None,
                    "own_stock": None,
                    "reason": item.reason,
                }
            )
    return records


def csv_text(result: Result) -> str:
    records = _records(result)
    if not records:
        return ""
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(records[0]), lineterminator="\n")
    writer.writeheader()
    for record in records:
        writer.writerow({**record, "references": ", ".join(record["references"])})
    return output.getvalue()


def json_text(result: Result) -> str:
    document = {
        "project": result.project,
        "board_quantity": result.board_quantity,
        "errors": result.errors,
        "warnings": result.warnings,
        "items": _records(result),
    }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"
