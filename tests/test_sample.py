"""Проверки сценария сборки без запуска платформы."""

import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import sample


class Sample(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_links_comments_and_form_title(self):
        paths = []
        ns = 'xmlns:xr="urn:xr" xmlns:xsi="urn:xsi" xmlns:v8="urn:v8" xmlns:xs="urn:xs"'
        for kind in ("CommonAttribute", "Constant"):
            paths.append(self.write(f"{kind}s/{kind}_Base.xml",
                                    f"<{kind} {ns}><Properties><Comment/><ChoiceParameterLinks/>"
                                    f"<LinkByType/></Properties></{kind}>"))
        field = self.write("ExternalDataSources/A/Cubes/B/DimensionTables/C.xml",
                           f"<Field {ns}><Properties><Comment/><ChoiceParameterLinks/></Properties></Field>")
        form = self.write("DataProcessors/A/Forms/B.xml",
                          f"<Form {ns}><Properties><Comment/><ExtendedPresentation/></Properties></Form>")
        body = self.write("DataProcessors/A/Forms/B/Ext/Form.xml", "<Form><Comment/></Form>")
        explicit = self.write("Catalogs/A.xml", "<Catalog><Properties><Comment/>\n"
                              "<BinaryDataStorageLocationUse>Use</BinaryDataStorageLocationUse>\n"
                              "<BinaryDataStorageLocationUseField/>\n</Properties></Catalog>")
        sample.fill_examples(self.root)
        for path in [*paths, field, form, explicit]:
            self.assertEqual(ET.parse(path).findtext(".//Comment"), "Образец")
        for path in [*paths, field]:
            xml = ET.parse(path)
            ref = "Constant.Константа_UpdateDBCfg"
            self.assertEqual(xml.findtext(".//ChoiceParameterLinks//{*}DataPath"), ref)
            self.assertEqual(xml.findtext(".//LinkByType/{*}DataPath"), ref if path in paths else None)
        self.assertEqual(ET.parse(form).findtext(".//ExtendedPresentation//{*}content"), "Образец")
        self.assertEqual(body.read_text(), "<Form><Comment/></Form>")
        self.assertEqual(ET.parse(explicit).findtext(".//BinaryDataStorageLocationUse"), "Use")

    @patch("sample.native")
    @patch("sample.form_controls")
    @patch("xgen.cf.container._parse_container", return_value={"id.0": b"A"})
    @patch("xgen.cf.detect_format", return_value=(None, 0))
    @patch("xgen.cf.parse_file")
    def test_control_bodies(self, parse, detect, container, controls, native):
        for i, (bare, other, value, valid) in enumerate([
                (b"A", b"B", "false", True), (b"A", b"A", "", True),
                (b"B", b"C", "false", False), (b"A", b"A", "false", False)]):
            with self.subTest(case=i):
                root = self.write(f"{i}/sample.cf", "").parent
                controls.return_value = [("InputField", "Flag", "auto", value, "id.0")]
                parse.side_effect = [{"id.0": body} for body in (b"A", bare, other)]
                if valid:
                    sample.prove(root, None, [])
                else:
                    with self.assertRaisesRegex(RuntimeError, "InputField.Flag"):
                        sample.prove(root, None, [])

    def test_unequal_exports_stop_before_counting(self):
        self.write("native/a.xml", "A")
        self.write("again/a.xml", "B")
        with self.assertRaisesRegex(RuntimeError, "Выгрузки различаются"):
            sample.check(self.root, [self.root])

    def test_archives_keep_small_trees_and_bodies(self):
        self.write("src/_manifest.json", "{}")
        for side in ("src", "native"):
            self.write(f"{side}/Ext/Модуль.bsl", "Текст")
            self.write(f"small/00/{side}/Configuration.xml", "<Configuration/>")
        sample.pack(self.root, [self.root, self.root / "small/00"])
        for side in ("src", "native"):
            with tarfile.open(self.root / (side + ".tar.gz")) as archive:
                self.assertEqual(archive.getnames(), [f"{side}/Ext/Модуль.bsl",
                                                       f"small/00/{side}/Configuration.xml"])
                self.assertEqual(archive.extractfile(archive.getnames()[0]).read().decode(), "Текст")

    @patch("sample.native")
    def test_extension_is_loaded_in_second_database(self, native):
        first, second = self.root / "first", self.root / "second"
        sample.cycle(self.root, (first, second), self.root / "data", "Дополнение")
        calls = [c.args for c in native.call_args_list]
        self.assertEqual([c[3] for c in calls], ["import", "export", "save", "load", "export"])
        self.assertEqual([c[1] for c in calls], [first] * 3 + [second] * 2)
        self.assertEqual(calls[2][4], self.root / "sample.cfe")
        self.assertEqual(calls[3][4], calls[2][4])
        self.assertTrue(all(c[5] == "Дополнение" for c in calls))
