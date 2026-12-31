import io
import json
import unittest
import urllib.error
from decimal import Decimal
from email.message import Message
from unittest import mock

from parts_availability.vendors import VendorError
from parts_availability.vendors.jlcpcb import JlcpcbVendor, sign

CREDENTIALS = {"JLCPCB_APP_ID": "app", "JLCPCB_ACCESS_KEY": "access", "JLCPCB_SECRET_KEY": "top-secret"}


class Response(io.BytesIO):
    headers = Message()


def answer(data, code=200):
    return Response(json.dumps({"code": code, "message": "text", "data": data}).encode())


def http_error(code):
    body = io.BytesIO(b'{"code": 401, "message": "application not exists"}')
    return urllib.error.HTTPError("url", code, "reason", Message(), body)


class JlcpcbTest(unittest.TestCase):
    def setUp(self):
        self.urlopen = self.patch("urllib.request.urlopen")
        self.sleep = self.patch("time.sleep")
        self.vendor = JlcpcbVendor(CREDENTIALS)

    def patch(self, target):
        patcher = mock.patch(target)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_documented_signature(self):
        # Example from https://api.jlcpcb.com/docs/api-request-signature
        signature = sign(
            "z0BWlikshimuyiwBsH1i2qwnzMb3j3kA",
            "POST",
            "/order/v1/createOrder",
            "1625208260",
            "IZHEJYNIHYZIE8S0LLC0VWTPJVRRTO50",
            '{"goodsId":100,"quantity":52,"createdTime":"2024-03-21 10:03:20"}',
        )
        self.assertEqual(signature, "sygwKhKBkLwHVv0c7D+a/A7JTEJjGH/kLugFKh16918=")

    def test_normalize(self):
        self.assertEqual(self.vendor.normalize(" c25804 "), "C25804")
        for text in ("25804", "C", "C1,C2", "TBD"):
            self.assertIsNone(self.vendor.normalize(text))

    def test_lookup(self):
        details = [
            {"componentCode": "C1", "stockCount": 5, "componentModel": "M", "libraryType": "base"},
            {"componentCode": "C2", "stockCount": 0, "libraryType": "expand"},
        ]
        for data in (details, {"componentDetailResponseVOList": details}):
            self.urlopen.side_effect = [answer(data)]
            parts = self.vendor.lookup(["C1", "C2", "C3"])
            self.assertEqual(list(parts), ["C1", "C2"])
            self.assertEqual((parts["C1"].stock, parts["C1"].mpn, parts["C1"].category), (5, "M", "Basic"))
        request = self.urlopen.call_args.args[0]
        self.assertEqual(request.data, b'{"componentCodes":["C1","C2","C3"]}')
        self.assertRegex(
            request.get_header("Authorization"),
            r'^JOP appid="app",accesskey="access",nonce="[A-Za-z0-9]{32}",timestamp="\d+",signature="[^"]+"$',
        )

    def test_prices(self):
        tiers = [
            {"startQuantity": 10, "endQuantity": -1, "unitPrice": 0.0005},
            {"startQuantity": 2, "endQuantity": 9, "unitPrice": 1.5},
        ]
        details = [
            {"componentCode": "C1", "stockCount": 5, "priceRanges": tiers},
            {"componentCode": "C2", "stockCount": 5, "priceRanges": None},
            {"componentCode": "C3", "stockCount": 5, "priceRanges": [{"price": 1}]},
        ]
        self.urlopen.side_effect = [answer(details)]
        parts = self.vendor.lookup(["C1", "C2", "C3"])
        prices = [parts["C1"].unit_price(quantity) for quantity in (1, 2, 9, 10, 500)]
        self.assertEqual(prices, [Decimal(text) for text in ("1.5", "1.5", "1.5", "0.0005", "0.0005")])
        self.assertIsNone(parts["C2"].unit_price(1))
        self.assertIsNone(parts["C3"].unit_price(1))

    def test_batches(self):
        self.urlopen.side_effect = lambda *args, **kwargs: answer([])
        self.vendor.lookup([f"C{i}" for i in range(501)])
        self.assertEqual(self.urlopen.call_count, 2)

    def test_own_parts(self):
        def row(code, **quantities):
            empty = {"jlcpcbParts": 0, "globalSourcingParts": 0, "consignedParts": None, "idleStock": 0}
            return {"componentCode": code, "componentModel": "M", **empty, **quantities}

        first = [row("C1", jlcpcbParts=5, consignedParts=2, globalSourcingParts=1, idleStock=100), row("C2")]
        last = [row("C3", consignedParts=4)]
        # The server repeats the last page, an empty page ends the list as well.
        for end in (last, [], None):
            self.urlopen.side_effect = [answer(first), answer(last), answer(end)]
            parts = self.vendor.own_parts()
            self.assertEqual({n: p.own_stock for n, p in parts.items()}, {"C1": 8, "C2": 0, "C3": 4})
        pages = [json.loads(call.args[0].data)["currentPage"] for call in self.urlopen.call_args_list[-3:]]
        self.assertEqual(pages, [1, 2, 3])

    def test_own_parts_with_unknown_format(self):
        self.urlopen.side_effect = [answer([{"componentCode": "C1", "quantity": 3}])]
        with self.assertRaisesRegex(VendorError, "no usable quantities for C1"):
            self.vendor.own_parts()

    def test_missing_credentials(self):
        with self.assertRaisesRegex(VendorError, "jlcpcb-app-id, jlcpcb-access-key, jlcpcb-secret-key"):
            JlcpcbVendor({}).lookup(["C1"])
        self.urlopen.assert_not_called()

    def test_rejected_request_is_not_retried(self):
        self.urlopen.side_effect = [http_error(401)]
        with self.assertRaisesRegex(VendorError, "HTTP 401.*application not exists.*IP whitelist") as context:
            self.vendor.lookup(["C1"])
        self.assertNotIn("top-secret", str(context.exception))

    def test_temporary_errors_are_retried(self):
        self.urlopen.side_effect = [http_error(500), TimeoutError(), answer([{"componentCode": "C1", "stockCount": 1}])]
        self.assertEqual(self.vendor.lookup(["C1"])["C1"].stock, 1)

    def test_gives_up_after_three_attempts(self):
        self.urlopen.side_effect = urllib.error.URLError("no route")
        with self.assertRaisesRegex(VendorError, "no route"):
            self.vendor.lookup(["C1"])
        self.assertEqual(self.urlopen.call_count, 3)

    def test_unusable_answers(self):
        for response in (
            answer(None, code=1001),
            answer("text"),
            answer([{"componentCode": "C1"}]),
            Response(b"<html>"),
        ):
            self.urlopen.side_effect = [response]
            with self.assertRaises(VendorError):
                self.vendor.lookup(["C1"])
