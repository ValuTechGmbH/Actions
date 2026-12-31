"""LCSC / JLCPCB, through the JLCPCB Components API (https://api.jlcpcb.com/docs/start)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import string
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation

from .base import PartInfo, Vendor, VendorError

_HOST = "https://open.jlcpcb.com"
_DETAIL_PATH = "/overseas/openapi/component/getComponentDetailByCode"
_PRIVATE_PATH = "/overseas/openapi/component/getPrivateComponentLibrary"
_BATCH_SIZE = 500
_PAGE_SIZE = 100
# Parts bought from JLCPCB, ordered through global sourcing, and sent in by the customer. The fourth quantity,
# idleStock, is left out because these parts are offered for resale.
_OWN_QUANTITIES = ("jlcpcbParts", "globalSourcingParts", "consignedParts")
_ATTEMPTS = 3
_TIMEOUT = 60
_LIBRARY_TYPES = {"base": "Basic", "expand": "Extended", "preferred": "Preferred"}


class JlcpcbVendor(Vendor):
    id = "jlcpcb"
    name = "LCSC / JLCPCB"
    fields = ("LCSC Part #", "LCSC", "JLCPCB", "JLCPCB Part #")
    currency = "USD"

    def __init__(self, env: Mapping[str, str]) -> None:
        self._credentials = {
            name: env.get(name, "").strip() for name in ("JLCPCB_APP_ID", "JLCPCB_ACCESS_KEY", "JLCPCB_SECRET_KEY")
        }

    def normalize(self, text: str) -> str | None:
        number = text.strip().upper()
        return number if re.fullmatch(r"C[0-9]+", number) else None

    def url(self, number: str) -> str:
        return f"https://jlcpcb.com/partdetail/{number}"

    def _check_credentials(self) -> None:
        missing = [name for name, value in self._credentials.items() if not value]
        if missing:
            inputs = ", ".join(name.lower().replace("_", "-") for name in missing)
            raise VendorError(f"missing credentials, set the action input(s) {inputs}")

    def lookup(self, numbers: Iterable[str]) -> dict[str, PartInfo]:
        self._check_credentials()
        numbers = list(numbers)
        result = {}
        for start in range(0, len(numbers), _BATCH_SIZE):
            data = self._post(_DETAIL_PATH, {"componentCodes": numbers[start : start + _BATCH_SIZE]})
            if isinstance(data, dict):
                data = data.get("componentDetailResponseVOList")
            if data is None:
                data = []
            if not isinstance(data, list):
                raise VendorError("unexpected response format")
            for detail in data:
                if isinstance(detail, dict) and detail.get("componentCode"):
                    result[str(detail["componentCode"]).upper()] = _part_info(detail)
        return result

    def own_parts(self) -> dict[str, PartInfo]:
        self._check_credentials()
        result: dict[str, PartInfo] = {}
        page = 1
        while True:
            # The documentation calls the page "pageNum", but the server only honors "currentPage".
            rows = self._post(_PRIVATE_PATH, {"currentPage": page, "pageSize": _PAGE_SIZE})
            if isinstance(rows, dict):
                rows = rows.get("list")
            if rows is None:
                rows = []
            if not isinstance(rows, list):
                raise VendorError("unexpected response format")
            # There is no total, and requests beyond the end repeat the last page.
            new = {
                str(row["componentCode"]).upper(): _own_part(row)
                for row in rows
                if isinstance(row, dict) and row.get("componentCode")
            }
            if new.keys() <= result.keys():
                return result
            result.update(new)
            page += 1

    def _post(self, path: str, payload: dict) -> object:
        # The signature covers the exact bytes that are sent.
        body = json.dumps(payload, separators=(",", ":"))
        for attempt in range(1, _ATTEMPTS + 1):
            request = urllib.request.Request(
                _HOST + path,
                data=body.encode(),
                method="POST",
                headers={
                    "Authorization": self._authorization(path, body),
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": "parts-availability-action",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
                    return _unwrap(response.read(), response.headers.get("J-Trace-ID"))
            except urllib.error.HTTPError as error:
                retry = error.code == 429 or error.code >= 500
                message = _http_error(error)
            except OSError as error:  # includes URLError and timeouts
                retry = True
                message = f"connection failed: {getattr(error, 'reason', error)}"
            if not retry or attempt == _ATTEMPTS:
                raise VendorError(message)
            time.sleep(2**attempt)
        raise AssertionError("unreachable")

    def _authorization(self, path: str, body: str) -> str:
        nonce = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(32))
        timestamp = str(int(time.time()))
        signature = sign(self._credentials["JLCPCB_SECRET_KEY"], "POST", path, timestamp, nonce, body)
        return (
            f'JOP appid="{self._credentials["JLCPCB_APP_ID"]}",'
            f'accesskey="{self._credentials["JLCPCB_ACCESS_KEY"]}",'
            f'nonce="{nonce}",timestamp="{timestamp}",signature="{signature}"'
        )


def sign(secret_key: str, method: str, path: str, timestamp: str, nonce: str, body: str) -> str:
    """See https://api.jlcpcb.com/docs/api-request-signature."""
    message = f"{method}\n{path}\n{timestamp}\n{nonce}\n{body}\n"
    return base64.b64encode(hmac.new(secret_key.encode(), message.encode(), hashlib.sha256).digest()).decode()


def _part_info(detail: dict) -> PartInfo:
    code = detail["componentCode"]
    try:
        stock = int(detail["stockCount"])
    except (KeyError, TypeError, ValueError) as error:
        # Never report a part as out of stock just because the answer is incomplete.
        raise VendorError(f"response contains no stock count for {code}") from error
    library_type = str(detail.get("libraryType") or "")
    return PartInfo(
        stock=stock,
        mpn=str(detail.get("componentModel") or ""),
        description=str(detail.get("description") or ""),
        category=_LIBRARY_TYPES.get(library_type.lower(), library_type),
        prices=_prices(detail),
    )


def _prices(detail: dict) -> tuple[tuple[int, Decimal], ...]:
    try:
        tiers = [(int(tier["startQuantity"]), Decimal(str(tier["unitPrice"]))) for tier in detail["priceRanges"] or []]
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return ()  # shown as part without price
    return tuple(sorted(tier for tier in tiers if tier[1] > 0))


def _own_part(row: dict) -> PartInfo:
    try:
        # KeyError if the format changed, rather than reporting no stock.
        quantity = sum(int(row[name] or 0) for name in _OWN_QUANTITIES)
    except (KeyError, TypeError, ValueError) as error:
        raise VendorError(f"response contains no usable quantities for {row['componentCode']}") from error
    return PartInfo(stock=0, mpn=str(row.get("componentModel") or ""), own_stock=quantity)


def _unwrap(raw: bytes, trace_id: str | None) -> object:
    """Returns the payload. HTTP 200 alone does not mean that the request succeeded."""
    try:
        envelope = json.loads(raw)
    except ValueError as error:
        raise VendorError(_with_trace("response is not valid JSON", trace_id)) from error
    if not isinstance(envelope, dict) or envelope.get("code") != 200:
        raise VendorError(_with_trace(_error_text(envelope) or "unexpected response format", trace_id))
    return envelope.get("data")


def _http_error(error: urllib.error.HTTPError) -> str:
    try:
        detail = _error_text(json.loads(error.read()))
    except (OSError, ValueError):
        detail = ""
    message = f"HTTP {error.code}" + (f", {detail}" if detail else "")
    if error.code in (400, 401, 403):
        message += (
            ". Check the credentials, that the app has access to the Components API,"
            " and that its IP whitelist allows this runner"
        )
    return _with_trace(message, error.headers.get("J-Trace-ID"))


def _error_text(envelope: object) -> str:
    if not isinstance(envelope, dict):
        return ""
    text = envelope.get("message") or envelope.get("msg") or ""
    return f"error {envelope.get('code')}: {text}" if text or envelope.get("code") else ""


def _with_trace(message: str, trace_id: str | None) -> str:
    return f"{message} (J-Trace-ID {trace_id})" if trace_id else message
