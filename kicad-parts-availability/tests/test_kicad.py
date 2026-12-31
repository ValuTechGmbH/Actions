import json
import tempfile
import unittest
from pathlib import Path

from parts_availability.kicad import KicadError, find_project, parse_sexpr, read_components

SAMPLE = Path(__file__).parent.parent / "sample-project"


def symbol(uuid, reference, extra="", properties=None):
    texts = {"Reference": reference, "Value": "v", **(properties or {})}
    lines = " ".join(f'(property "{name}" "{text}" (at 0 0 0))' for name, text in texts.items())
    return f'(symbol (lib_id "Device:R") {extra} (uuid "{uuid}") {lines})'


class ProjectTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name, content, uuid="root"):
        (self.folder / name).write_text(f'(kicad_sch (version 20250114) (uuid "{uuid}") {content})', encoding="utf-8")

    def project(self, settings=None):
        path = self.folder / "p.kicad_pro"
        path.write_text(json.dumps(settings or {}))
        return path

    def read(self, content):
        self.write("p.kicad_sch", content)
        return read_components(self.project())


class ReadComponentsTest(ProjectTest):
    def test_sample_project(self):
        components = {c.reference: c for c in read_components(find_project(SAMPLE))}
        self.assertEqual(
            list(components), ["C1", "C2", "C3", "C4", "D101", "D201", "J1", "R1", "R101", "R201", "TP1", "U1"]
        )
        self.assertEqual(components["R201"].properties["JLCPCB Part #"], "C25804")
        self.assertEqual(components["U1"].footprint, "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
        self.assertEqual([r for r, c in components.items() if c.dnp], ["C4"])
        self.assertEqual([r for r, c in components.items() if not c.in_bom], ["TP1"])

    def test_units_are_merged(self):
        components = self.read(symbol("a", "U1") + symbol("b", "U1", properties={"LCSC": "C1"}))
        self.assertEqual(len(components), 1)
        self.assertEqual(components[0].properties["LCSC"], "C1")

    def test_unannotated_symbols_are_kept_apart(self):
        self.assertEqual(len(self.read(symbol("a", "R?") + symbol("b", "R?"))), 2)

    def test_power_symbols_are_ignored(self):
        self.assertEqual(self.read(symbol("a", "#PWR01")), [])

    def test_escaped_and_empty_texts(self):
        (component,) = self.read(symbol("a", "R1", properties={"Value": r"a \"b\" (c\\d", "LCSC": "~"}))
        self.assertEqual(component.value, 'a "b" (c\\d')
        self.assertEqual(component.properties["LCSC"], "")

    def test_flags_are_inherited_from_the_sheet(self):
        self.write("child.kicad_sch", symbol("a", "R1"), uuid="child")
        (component,) = self.read(
            '(sheet (uuid "s") (dnp yes) (in_bom no) (property "Sheetfile" "child.kicad_sch" (at 0 0 0)))'
        )
        self.assertTrue(component.dnp)
        self.assertFalse(component.in_bom)

    def test_several_top_level_sheets(self):
        self.write("a.kicad_sch", symbol("a", "R1"), uuid="a")
        self.write("b.kicad_sch", symbol("b", "R2"), uuid="b")
        project = self.project(
            {"schematic": {"top_level_sheets": [{"filename": "a.kicad_sch"}, {"filename": "b.kicad_sch"}]}}
        )
        self.assertEqual([c.reference for c in read_components(project)], ["R1", "R2"])

    def test_recursive_sheet(self):
        with self.assertRaisesRegex(KicadError, "contains itself"):
            self.read('(sheet (uuid "s") (property "Sheetfile" "p.kicad_sch" (at 0 0 0)))')

    def test_missing_schematic(self):
        with self.assertRaisesRegex(KicadError, "does not exist"):
            read_components(self.project())

    def test_malformed_file(self):
        for text in ("", "(a", "a)", "(a) (b)"):
            with self.subTest(text), self.assertRaises(KicadError):
                parse_sexpr(text)


class FindProjectTest(ProjectTest):
    def test_folder_and_file(self):
        project = self.project()
        self.assertEqual(find_project(self.folder), project)
        self.assertEqual(find_project(project), project)

    def test_no_or_several_projects(self):
        with self.assertRaisesRegex(KicadError, "no .kicad_pro"):
            find_project(self.folder)
        self.project()
        (self.folder / "q.kicad_pro").write_text("{}")
        with self.assertRaisesRegex(KicadError, "several projects"):
            find_project(self.folder)
