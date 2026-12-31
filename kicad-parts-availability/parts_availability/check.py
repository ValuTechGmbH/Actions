"""Matches the components of a project with the stock of the vendors."""

from __future__ import annotations

from dataclasses import dataclass, field

from .kicad import Component
from .vendors import PartInfo, Vendor, VendorError

AVAILABLE = "available"
INSUFFICIENT = "insufficient"
OUT_OF_STOCK = "out_of_stock"
NOT_FOUND = "not_found"
ERROR = "error"

UNAVAILABLE = (NOT_FOUND, OUT_OF_STOCK, INSUFFICIENT)


@dataclass
class Part:
    """One order number at one vendor, with all components using it."""

    vendor: Vendor
    number: str
    components: list[Component]
    needed: int
    status: str = ERROR
    info: PartInfo | None = None


@dataclass
class Unchecked:
    component: Component
    reason: str


@dataclass
class Result:
    project: str
    board_quantity: int
    parts: list[Part] = field(default_factory=list)
    #: Components that should be ordered, but have no usable order number.
    unchecked: list[Unchecked] = field(default_factory=list)
    #: Components that are deliberately not ordered.
    skipped: list[Unchecked] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def with_status(self, *statuses: str) -> list[Part]:
        return [part for part in self.parts if part.status in statuses]


def check(project: str, components: list[Component], vendors: list[Vendor], board_quantity: int) -> Result:
    result = Result(project, board_quantity)
    used: dict[tuple[str, str], Part] = {}

    for component in components:
        if not component.in_bom:
            result.skipped.append(Unchecked(component, "Excluded from BOM"))
            continue
        if component.dnp:
            result.skipped.append(Unchecked(component, "Do not populate (DNP)"))
            continue

        found = False
        invalid = []
        for vendor in vendors:
            numbers = {}
            for name in vendor.fields:
                text = component.properties.get(name, "").strip()
                if not text:
                    continue
                number = vendor.normalize(text)
                if number:
                    numbers.setdefault(number, name)
                else:
                    invalid.append(f'"{name}" = "{text}"')
            if not numbers:
                continue
            found = True
            number = next(iter(numbers))
            if len(numbers) > 1:
                listing = ", ".join(f"{name} = {value}" for value, name in numbers.items())
                result.warnings.append(
                    f"{component.reference} has conflicting {vendor.name} numbers ({listing}), using {number}"
                )
            part = used.setdefault((vendor.id, number), Part(vendor, number, [], 0))
            part.components.append(component)
            part.needed += board_quantity
        if found:
            result.warnings += [f"{component.reference} has an invalid order number: {text}" for text in invalid]
        else:
            reason = f"Invalid order number: {', '.join(invalid)}" if invalid else "Missing order number"
            result.unchecked.append(Unchecked(component, reason))

    result.parts = list(used.values())
    for vendor in vendors:
        parts = [part for part in result.parts if part.vendor is vendor]
        if not parts:
            continue
        try:
            infos = vendor.lookup([part.number for part in parts])
        except VendorError as error:
            result.errors.append(f"{vendor.name}: {error}")
            continue
        for part in parts:
            part.info = infos.get(part.number)
            part.status = _status(part)
    return result


def _status(part: Part) -> str:
    if part.info is None:
        return NOT_FOUND
    if part.info.stock <= 0:
        return OUT_OF_STOCK
    return AVAILABLE if part.info.stock >= part.needed else INSUFFICIENT
