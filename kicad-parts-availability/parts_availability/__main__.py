"""Entry point. Configured through environment variables, see action.yml."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from . import report
from .check import AVAILABLE, UNAVAILABLE, check
from .kicad import KicadError, find_project, read_components
from .vendors import VENDORS

# GitHub rejects job summaries larger than 1 MiB.
_SUMMARY_LIMIT = 1024 * 1024


class ConfigError(Exception):
    """An action input is invalid."""


def _annotate(level: str, message: str) -> None:
    message = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{level} title=Parts availability::{message}")


def _append(path: str | None, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as file:
            file.write(text)


def run(env: Mapping[str, str]) -> int:
    path = env.get("INPUT_PROJECT_PATH", "").strip()
    if not path:
        raise ConfigError("input project-path is required")
    fail_on = env.get("INPUT_FAIL_ON", "").strip() or "none"
    if fail_on not in ("none", "unavailable", "any"):
        raise ConfigError(f"input fail-on must be none, unavailable or any, not '{fail_on}'")
    quantity = env.get("INPUT_BOARD_QUANTITY", "").strip() or "1"
    if not quantity.isdecimal() or int(quantity) < 1:
        raise ConfigError(f"input board-quantity must be a positive whole number, not '{quantity}'")
    own_stock = env.get("INPUT_OWN_STOCK", "").strip().lower() or "true"
    if own_stock not in ("true", "false"):
        raise ConfigError(f"input own-stock must be true or false, not '{own_stock}'")
    names = [name.strip().lower() for name in (env.get("INPUT_VENDORS") or "jlcpcb").split(",") if name.strip()]
    unknown = [name for name in names if name not in VENDORS]
    if unknown or not names:
        raise ConfigError(f"input vendors must list one or more of: {', '.join(VENDORS)}")
    vendors = [VENDORS[name](env) for name in dict.fromkeys(names)]

    project = find_project(Path(path))
    result = check(project.stem, read_components(project), vendors, int(quantity), own_stock == "true")

    directory = Path(env.get("INPUT_REPORT_DIR") or "parts-availability-report")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "parts-availability.html").write_text(report.html_page(result), encoding="utf-8")
    # The BOM makes Excel recognize the file as UTF-8.
    (directory / "parts-availability.csv").write_text(report.csv_text(result), encoding="utf-8-sig")
    (directory / "parts-availability.json").write_text(report.json_text(result), encoding="utf-8")

    summary = report.markdown(result)
    if len(summary.encode()) > _SUMMARY_LIMIT:
        summary = "The parts availability report is too large to show here, see the artifact.\n"
    _append(env.get("GITHUB_STEP_SUMMARY"), summary)

    unavailable = result.with_status(*UNAVAILABLE)
    counts = {
        "available-count": len(result.with_status(AVAILABLE)),
        "unavailable-count": len(unavailable),
        "unchecked-count": len(result.unchecked),
    }
    outputs = {"report-path": directory, **counts}
    _append(env.get("GITHUB_OUTPUT"), "".join(f"{name}={value}\n" for name, value in outputs.items()))

    print(f"Report written to {directory}")
    print(", ".join(f"{name}: {value}" for name, value in counts.items()))
    for text in result.warnings:
        _annotate("warning", text)
    for text in result.errors:
        _annotate("error", text)

    failed = bool(result.errors)
    if unavailable:
        fatal = fail_on in ("unavailable", "any")
        numbers = ", ".join(part.number for part in unavailable)
        _annotate("error" if fatal else "warning", f"{len(unavailable)} part(s) unavailable: {numbers}")
        failed = failed or fatal
    if result.unchecked:
        fatal = fail_on == "any"
        references = ", ".join(item.component.reference for item in result.unchecked)
        _annotate(
            "error" if fatal else "warning",
            f"{len(result.unchecked)} component(s) without a usable order number: {references}",
        )
        failed = failed or fatal
    return 1 if failed else 0


def main() -> int:
    try:
        return run(os.environ)
    except (ConfigError, KicadError) as error:
        _annotate("error", str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
