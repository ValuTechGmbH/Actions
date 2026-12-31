"""Registry of the supported vendors."""

from .base import PartInfo, Vendor, VendorError
from .jlcpcb import JlcpcbVendor

VENDORS: dict[str, type[Vendor]] = {vendor.id: vendor for vendor in (JlcpcbVendor,)}

__all__ = ["VENDORS", "PartInfo", "Vendor", "VendorError"]
