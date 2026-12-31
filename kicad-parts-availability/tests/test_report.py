import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from parts_availability import __main__ as main
from parts_availability import report
from parts_availability.check import check
from parts_availability.kicad import Component
from parts_availability.vendors import PartInfo, VendorError
from parts_availability.vendors.jlcpcb import JlcpcbVendor

SAMPLE = Path(__file__).parent.parent / "sample-project"
STOCK = {"C6186": 1000, "C14663": 3, "C25804": 0, "C2286": 50}


def component(reference, value="v", **fields):
    return Component(reference, value, "f", {name.replace("_", " "): text for name, text in fields.items()})


class CheckTest(unittest.TestCase):
    def check(self, components, stock, quantity=1):
        vendor = JlcpcbVendor({})
        with mock.patch.object(vendor, "lookup", return_value={n: PartInfo(s) for n, s in stock.items()}):
            return check("p", components, [vendor], quantity)

    def test_status_depends_on_quantity(self):
        parts = [component("R1", LCSC="C1"), component("R2", LCSC="c1"), component("R3", JLCPCB="C2")]
        for quantity, status in ((1, "available"), (5, "available"), (6, "insufficient")):
            result = self.check(parts, {"C1": 10, "C2": 0}, quantity)
            self.assertEqual([(p.number, p.status) for p in result.parts], [("C1", status), ("C2", "out_of_stock")])
            self.assertEqual(result.parts[0].needed, 2 * quantity)

    def test_conflicting_fields(self):
        result = self.check([component("R1", JLCPCB="C2", LCSC="C1")], {"C1": 1})
        self.assertEqual([p.number for p in result.parts], ["C1"])
        self.assertIn("conflicting", result.warnings[0])

    def test_invalid_field_next_to_valid_one(self):
        result = self.check([component("R1", JLCPCB="C2", LCSC="TBD")], {"C2": 1})
        self.assertEqual([p.number for p in result.parts], ["C2"])
        self.assertIn("TBD", result.warnings[0])
        self.assertEqual(result.unchecked, [])

    def test_schematic_texts_cannot_inject_markup(self):
        text = "<img src=x>|`a`\n[b](c)"
        result = self.check([component("R1", value=text)], {})
        markdown = report.markdown(result)
        row = next(line for line in markdown.splitlines() if "R1" in line)
        self.assertEqual(row.count("|"), 5)
        self.assertNotIn("<img", markdown)
        self.assertNotIn("[b](c)", markdown)
        self.assertNotIn("<img", report.html_page(result))


class MainTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_action(self, stock=STOCK, error=None, **env):
        infos = {number: PartInfo(count, mpn="MPN") for number, count in stock.items()}
        env = {
            "INPUT_PROJECT_PATH": str(SAMPLE),
            "INPUT_REPORT_DIR": str(self.folder / "report"),
            "GITHUB_STEP_SUMMARY": str(self.folder / "summary.md"),
            "GITHUB_OUTPUT": str(self.folder / "output"),
            **env,
        }
        self.log = io.StringIO()
        lookup = mock.patch.object(JlcpcbVendor, "lookup", return_value=infos, side_effect=error)
        with lookup, mock.patch.dict("os.environ", env, clear=True), contextlib.redirect_stdout(self.log):
            return main.main()

    def test_sample_report(self):
        self.assertEqual(self.run_action(INPUT_BOARD_QUANTITY="2"), 0)
        output = dict(line.split("=", 1) for line in (self.folder / "output").read_text().splitlines())
        self.assertEqual(
            (output["available-count"], output["unavailable-count"], output["unchecked-count"]), ("2", "3", "2")
        )
        document = json.loads((self.folder / "report/parts-availability.json").read_text())
        self.assertEqual(
            [(item["status"], *item["references"]) for item in document["items"]],
            [
                ("not_found", "R1"),
                ("out_of_stock", "R101", "R201"),
                ("insufficient", "C1", "C2"),
                ("available", "D101", "D201"),
                ("available", "U1"),
                ("unchecked", "C3"),
                ("unchecked", "J1"),
                ("skipped", "C4"),
                ("skipped", "TP1"),
            ],
        )
        with open(self.folder / "report/parts-availability.csv", encoding="utf-8-sig", newline="") as file:
            self.assertEqual(len(list(csv.DictReader(file))), 9)
        self.assertIn("C25804", (self.folder / "report/parts-availability.html").read_text())
        self.assertIn("Out of stock", (self.folder / "summary.md").read_text())

    def test_fail_on(self):
        plenty = dict.fromkeys(["C6186", "C14663", "C25804", "C2286", "C999999999"], 1000)
        for fail_on, stock, code in (
            ("none", STOCK, 0),
            ("unavailable", STOCK, 1),
            ("unavailable", plenty, 0),
            ("any", plenty, 1),
        ):
            with self.subTest(fail_on=fail_on, stock=stock):
                self.assertEqual(self.run_action(stock, INPUT_FAIL_ON=fail_on), code)

    def test_vendor_error_still_writes_the_report(self):
        self.assertEqual(self.run_action(error=VendorError("HTTP 401")), 1)
        self.assertIn("HTTP 401", (self.folder / "summary.md").read_text())
        self.assertIn("report-path=", (self.folder / "output").read_text())
        self.assertIn("Check failed", (self.folder / "report/parts-availability.html").read_text())

    def test_invalid_inputs(self):
        for name, text in (
            ("INPUT_PROJECT_PATH", ""),
            ("INPUT_PROJECT_PATH", "missing"),
            ("INPUT_BOARD_QUANTITY", "0"),
            ("INPUT_FAIL_ON", "always"),
            ("INPUT_VENDORS", "acme"),
        ):
            with self.subTest(name=name, text=text):
                self.assertEqual(self.run_action(**{name: text}), 1)
                self.assertIn("::error", self.log.getvalue())
