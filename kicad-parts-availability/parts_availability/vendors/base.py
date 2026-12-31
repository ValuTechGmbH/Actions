"""Interface every vendor implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal


class VendorError(Exception):
    """The vendor could not be queried."""


@dataclass
class PartInfo:
    stock: int
    mpn: str = ""
    description: str = ""
    category: str = ""
    #: Parts of the customer held by the vendor, None if not known.
    own_stock: int | None = None
    #: Price tiers as (minimum quantity, unit price), sorted by quantity.
    prices: tuple[tuple[int, Decimal], ...] = ()

    def unit_price(self, quantity: int) -> Decimal | None:
        """Returns the unit price when buying this quantity, None if there is no price."""
        if not self.prices:
            return None
        # Below the first tier, its price is the best estimate.
        return next((price for start, price in reversed(self.prices) if start <= quantity), self.prices[0][1])


class Vendor(ABC):
    id: str
    name: str
    #: Symbol properties that may hold the order number, in order of precedence.
    fields: tuple[str, ...]
    #: Currency of the prices.
    currency: str

    @abstractmethod
    def __init__(self, env: Mapping[str, str]) -> None:
        """Reads the credentials from the environment. Must not fail if they are missing."""

    @abstractmethod
    def normalize(self, text: str) -> str | None:
        """Returns the canonical order number, or None if the text is not a valid one."""

    @abstractmethod
    def url(self, number: str) -> str:
        """Returns the product page of a part."""

    @abstractmethod
    def lookup(self, numbers: Iterable[str]) -> dict[str, PartInfo]:
        """Queries the parts. Parts unknown to the vendor are left out of the result.

        Raises VendorError if the vendor cannot be queried or gives an unusable answer.
        """

    def own_parts(self) -> dict[str, PartInfo] | None:
        """Returns the parts of the customer held by the vendor, with the quantity in own_stock.

        None if the vendor does not offer this. Raises VendorError like lookup.
        """
        return None
