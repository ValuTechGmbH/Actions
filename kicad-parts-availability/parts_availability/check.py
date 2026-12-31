"""Matches the components of a project with the stock of the vendors."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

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

    @property
    def unit_price(self) -> Decimal | None:
        return self.info.unit_price(self.needed) if self.info else None

    @property
    def price(self) -> Decimal | None:
        """Price of the needed quantity."""
        return None if self.unit_price is None else self.unit_price * self.needed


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

    def totals(self) -> dict[str, Decimal]:
        """Price of all parts by currency. Parts without a price are not included."""
        totals: dict[str, Decimal] = {}
        for part in self.parts:
            if part.price is not None:
                totals[part.vendor.currency] = totals.get(part.vendor.currency, Decimal(0)) + part.price
        return totals

    def with_status(self, *statuses: str) -> list[Part]:
        return [part for part in self.parts if part.status in statuses]


def check(
    project: str, components: list[Component], vendors: list[Vendor], board_quantity: int, own_stock: bool = True
) -> Result:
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
        own_parts = None
        if own_stock:
            try:
                own_parts = vendor.own_parts()
            except VendorError as error:
                # The report is still useful without, and can only understate the availability.
                result.warnings.append(f"{vendor.name}: my stock could not be queried: {error}")
        for part in parts:
            part.info = infos.get(part.number)
            if own_parts is not None:
                own = own_parts.get(part.number)
                # Parts sent in by the customer are not necessarily in the public library.
                part.info = part.info or own
                if part.info:
                    part.info.own_stock = own.own_stock if own else 0
            part.status = _status(part)
    return result


def _status(part: Part) -> str:
    if part.info is None:
        return NOT_FOUND
    # One of the two has to cover the need alone, as they cannot always be combined in an order.
    stock = max(part.info.stock, part.info.own_stock or 0)
    if stock <= 0:
        return OUT_OF_STOCK
    return AVAILABLE if stock >= part.needed else INSUFFICIENT
