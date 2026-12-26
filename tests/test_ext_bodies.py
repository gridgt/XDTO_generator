"""Unit tests for programmatic deep `Ext/*` auxiliary XML builders."""

import unittest
import xml.etree.ElementTree as ET

from xgen import children, textio, versioning
from xgen.bodies import ext_builders, files


class DeepExtBuilders(unittest.TestCase):
    def _assert_valid_1c_xml(self, xml_text: str, xml_version: str = "2.20"):
        data = textio.encode_xml(xml_text, xml_version=xml_version)
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        self.assertFalse(data.endswith(b"\n"))
        root = ET.fromstring(data.decode("utf-8-sig"))
        self.assertTrue(root.tag)
        return data.decode("utf-8-sig")

    def test_deep_dcs_contains_all_rich_sections(self):
        text = self._assert_valid_1c_xml(ext_builders.build_dcs())
        for marker in (
            'xsi:type="DataSetUnion"',
            'xsi:type="DataSetQuery"',
            'xsi:type="DataSetObject"',
            "<objectName>ObjTable0</objectName>",
            "<dataSetLink>",
            "<calculatedField>",
            "<totalField>",
            "<parameter>",
            "<dcsset:userFields>",
            "<dcsset:selection>",
            "<dcsset:filter>",
            "<dcsset:order>",
            "<dcsset:conditionalAppearance>",
            'xsi:type="dcsset:StructureItemGroup"',
            'xsi:type="dcsset:StructureItemTable"',
            'xsi:type="dcsset:StructureItemChart"',
        ):
            self.assertIn(marker, text)

    def test_nested_dataset_union_emits_item_at_depth_ge_2(self):
        spec = {
            "dataSources": [{"name": "DsLocal", "type": "Local"}],
            "dataSets": [
                {
                    "type": "DataSetUnion",
                    "name": "OuterUnion",
                    "items": [
                        {
                            "type": "DataSetUnion",
                            "name": "InnerUnion",
                            "items": [
                                {
                                    "type": "DataSetQuery",
                                    "name": "LeafQuery",
                                    "dataSource": "DsLocal",
                                    "query": "ВЫБРАТЬ 1 КАК F",
                                },
                            ],
                        },
                    ],
                },
            ],
        }
        text = self._assert_valid_1c_xml(ext_builders.build_dcs(spec))
        ns = {"dcs": ext_builders.DCS_NS["xmlns"]}
        root = ET.fromstring(text)
        outer = root.find("dcs:dataSet", ns)
        self.assertIsNotNone(outer)
        inner = outer.find("dcs:item", ns)
        self.assertIsNotNone(inner)
        self.assertEqual(inner.findtext("dcs:name", namespaces=ns), "InnerUnion")
        leaf = inner.find("dcs:item", ns)
        self.assertIsNotNone(leaf)
        self.assertEqual(leaf.findtext("dcs:name", namespaces=ns), "LeafQuery")
        self.assertIsNone(inner.find("dcs:dataSet", ns))

    def test_deep_rights_covers_families_rls_and_templates(self):
        text = self._assert_valid_1c_xml(ext_builders.build_rights("DeepExtCfg"))
        for marker in (
            "Catalog.Cat0",
            "Catalog.Cat0.Attribute.Attr0",
            "Catalog.Cat0.TabularSection.Tab0.Attribute.TabAttr0",
            "Document.Doc0",
            "Document.Doc0.Attribute.Attr0",
            "InformationRegister.InfoReg0",
            "AccumulationRegister.AccReg0",
            "AccountingRegister.AcctReg0",
            "CalculationRegister.CalcReg0",
            "ChartOfAccounts.CoA0",
            "ChartOfCharacteristicTypes.CoCT0",
            "ChartOfCalculationTypes.CoCalc0",
            "BusinessProcess.BP0",
            "Task.Task0",
            "ExchangePlan.ExPlan0",
            "Constant.Const0",
            "CommonCommand.Cmd0",
            "FilterCriterion.Filter0",
            "Report.Rep0",
            "DataProcessor.DP0",
            "DocumentJournal.DocJrn0",
            "Sequence.Seq0",
            "SessionParameter.SessParam0",
            "Subsystem.Sub0",
            "<restrictionByCondition>",
            "TplByCode(MinCode)",
            "TplNotDeleted(Param)",
        ):
            self.assertIn(marker, text)
        self.assertLess(
            text.index("TplByCode(MinCode)"),
            text.index("TplNotDeleted(Param)"))

    def test_rights_order_matches_xml_from_short_tabular_descriptions(self):
        from xgen import generate
        from xgen.cases import expand

        section = expand.child_data("TabularSection", {
            "name": "Tab0", "attributes": ["TabAttr0"],
        }, "Catalog", "Cat0")
        xml = generate.render_object(
            "Catalog", "Cat0", children={"tabularSections": [section]})
        attr = ET.fromstring(xml).find(".//{*}TabularSection//{*}Attribute")
        path = "Catalog.Cat0.TabularSection.Tab0.Attribute.TabAttr0"
        self.assertEqual(files._rights_object_key(path)[0], attr.get("uuid"))
        self.assertEqual(ext_builders.build_rights("DeepExtCfg"),
                         ext_builders.build_rights(
                             "DeepExtCfg", uuid_map={path: attr.get("uuid")}))
        explicit = "00000000-0000-0000-0000-000000000001"
        custom = expand.child_data("TabularSection", {
            "name": "Tab0", "attributes": [{"name": "TabAttr0", "uuid": explicit}],
        }, "Catalog", "Cat0")
        self.assertEqual(custom["attributes"][0]["uuid"], explicit)
        self.assertEqual(files._rights_object_key(path, {path: explicit})[0], explicit)

    def test_rights_object_key_aligns_with_tabular_attr_uuid_and_uuid_map(self):
        ts_attr_path = "Catalog.Cat0.TabularSection.Tab0.Attribute.TabAttr0"
        expected_uuid = children.child_data(
            "Attribute", "TabAttr0", "Tab0", "Cat0")["uuid"].lower()
        self.assertEqual(
            files._rights_object_key(ts_attr_path),
            (expected_uuid, ""),
        )
        custom_map = {
            "Catalog.CatB": "00000000-0000-0000-0000-000000000001",
            "Catalog.CatA": "00000000-0000-0000-0000-000000000002",
        }
        xml_text = files.rights_xml(
            "Cfg", [],
            objects=[
                {"name": "Catalog.CatA", "rights": ["Read"]},
                {"name": "Catalog.CatB", "rights": ["Read"]},
            ],
            uuid_map=custom_map,
        )
        self.assertLess(
            xml_text.index("<name>Catalog.CatB</name>"),
            xml_text.index("<name>Catalog.CatA</name>"),
        )

    def test_encode_xml_and_double_quote_attribute_escaping(self):
        root = ET.Element("CommandInterface", ext_builders.CMD_IFACE_NS)
        ET.SubElement(root, "Command", {"name": 'With "Quotes" & <Tag>'})
        raw = ext_builders.encode_xml(root, xml_version="2.21")
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertFalse(raw.endswith(b"\n"))
        decoded = raw.decode("utf-8-sig")
        self.assertIn('version="2.21"', decoded)
        self.assertIn('name="With &quot;Quotes&quot; &amp; &lt;Tag&gt;"', decoded)
        parsed = ET.fromstring(decoded)
        self.assertEqual(parsed[0].attrib["name"], 'With "Quotes" & <Tag>')

    def test_deep_predefined_all_four_kinds(self):
        cat = self._assert_valid_1c_xml(
            ext_builders.build_predefined("Catalog", "Cat0"))
        self.assertIn('xsi:type="CatalogPredefinedItems"', cat)
        self.assertIn("<ChildItems>", cat)
        self.assertIn("<Name>DeepLeaf0</Name>", cat)

        coa = self._assert_valid_1c_xml(
            ext_builders.build_predefined("ChartOfAccounts", "CoA0", coct="CoCT0"))
        self.assertIn('xsi:type="ChartOfAccountsPredefinedItems"', coa)
        self.assertIn("<AccountingFlags>", coa)
        self.assertIn("<ExtDimensionTypes>", coa)
        self.assertIn('name="ChartOfCharacteristicTypes.CoCT0.DimKind0"', coa)

        coct = self._assert_valid_1c_xml(
            ext_builders.build_predefined("ChartOfCharacteristicTypes", "CoCT0"))
        self.assertIn('xsi:type="PlanOfCharacteristicKindPredefinedItems"', coct)
        self.assertIn("<v8:Type>xs:string</v8:Type>", coct)
        self.assertIn("<v8:Type>xs:decimal</v8:Type>", coct)

        cocalc = self._assert_valid_1c_xml(
            ext_builders.build_predefined("ChartOfCalculationTypes", "CoCalc0"))
        self.assertIn('xsi:type="CalculationTypePredefinedItems"', cocalc)
        self.assertIn("<ActionPeriodIsBase>false</ActionPeriodIsBase>", cocalc)
        self.assertLess(cocalc.index("<Base>"), cocalc.index("<Leading>"))
        self.assertLess(cocalc.index("<Leading>"), cocalc.index("<Displaced>"))

    def test_deep_flowchart_covers_all_route_point_types(self):
        text = self._assert_valid_1c_xml(ext_builders.build_flowchart("BP0"))
        for marker in (
            "<Start ",
            "<Activity ",
            "<Condition ",
            "<Switch ",
            "<Case>",
            "<Split ",
            "<Join ",
            "<Processing ",
            "<SubBusinessProcess ",
            "<Completion ",
            "<Decoration ",
            "<ConnectionLine ",
            'name="SwitchProcessing"',
            '<Angle xsi:type="xs:decimal">0</Angle>',
        ):
            self.assertIn(marker, text)

    def test_deep_command_interface_all_five_sections(self):
        for section in ("Subsystem", "MainSection"):
            with self.subTest(section=section):
                text = self._assert_valid_1c_xml(
                    ext_builders.build_command_interface(section=section))
                for marker in (
                    "<CommandsVisibility>",
                    "<CommandsPlacement>",
                    "<CommandsOrder>",
                    "<SubsystemsOrder>",
                    "<GroupsOrder>",
                ):
                    self.assertIn(marker, text)

    def test_builders_are_deterministic(self):
        self.assertEqual(ext_builders.build_dcs(), ext_builders.build_dcs())
        self.assertEqual(
            ext_builders.build_rights("DetCfg"),
            ext_builders.build_rights("DetCfg"),
        )
        for kind in ("Catalog", "ChartOfAccounts",
                     "ChartOfCharacteristicTypes", "ChartOfCalculationTypes"):
            self.assertEqual(
                ext_builders.build_predefined(kind, "Owner0"),
                ext_builders.build_predefined(kind, "Owner0"),
            )
        self.assertEqual(
            ext_builders.build_flowchart("BP0"),
            ext_builders.build_flowchart("BP0"),
        )
        self.assertEqual(
            ext_builders.build_command_interface(section="Subsystem"),
            ext_builders.build_command_interface(section="Subsystem"),
        )

    def test_invalid_inputs_raise_body_error(self):
        with self.assertRaises(files.BodyError):
            ext_builders.build_predefined("UnknownKind", "Owner0")
        with self.assertRaises(files.BodyError):
            ext_builders.build_predefined(
                "UnknownKind", "Owner0",
                spec={"xsiType": "X", "items": [
                    {"name": "A", "code": "1", "description": "A"}]})
        with self.assertRaises(files.BodyError):
            ext_builders.build_predefined(
                "ChartOfCharacteristicTypes", "CoCT0",
                spec={
                    "xsiType": "PlanOfCharacteristicKindPredefinedItems",
                    "items": [{
                        "name": "Bad", "code": "1", "description": "Bad",
                        "types": [{"type": "xs:bogus"}],
                    }],
                })
        with self.assertRaises(files.BodyError):
            ext_builders.build_command_interface(section="UnknownSection")
        with self.assertRaises(files.BodyError):
            ext_builders.build_command_interface(section="schema_version")
        with self.assertRaises(files.BodyError):
            ext_builders.build_dcs({"dataSets": [
                {"type": "DataSetBogus", "name": "D"}]})
        with self.assertRaises(files.BodyError):
            ext_builders.build_dcs({"parameters": [
                {"name": "P", "type": "boolean", "value": "true"}]})
        with self.assertRaises(files.BodyError):
            ext_builders.build_dcs({"settingsVariant": {
                "name": "V", "presentation": "V",
                "structures": [{"type": "StructureItemBogus"}],
            }})
        with self.assertRaises(files.BodyError):
            ext_builders.build_flowchart("BP0", spec={"items": [
                {"tag": "BogusNode", "id": 1, "name": "N", "loc": [0, 0, 10, 10]}]})

    def test_versioning_for_2_21_and_2_22(self):
        for xml_ver in ("2.21", "2.22"):
            with self.subTest(xml_version=xml_ver), versioning.use(xml_ver):
                dcs = self._assert_valid_1c_xml(
                    ext_builders.build_dcs(), xml_version=xml_ver)
                rights = self._assert_valid_1c_xml(
                    ext_builders.build_rights("VerCfg"), xml_version=xml_ver)
                predef = self._assert_valid_1c_xml(
                    ext_builders.build_predefined("Catalog", "Cat0"),
                    xml_version=xml_ver)
                fc = self._assert_valid_1c_xml(
                    ext_builders.build_flowchart("BP0"), xml_version=xml_ver)
                ci = self._assert_valid_1c_xml(
                    ext_builders.build_command_interface(), xml_version=xml_ver)
                self.assertIn(
                    'xmlns:pal="http://v8.1c.ru/8.1/data/ui/colors/palette"',
                    dcs)
                self.assertIn(
                    'xmlns:pal="http://v8.1c.ru/8.1/data/ui/colors/palette"',
                    fc)
                for text in (rights, predef, fc, ci):
                    self.assertIn('version="%s"' % xml_ver, text)

    def test_local_str_follows_active_languages(self):
        from xgen import languages

        with languages.use("ru,en,ro"):
            dcs = ext_builders.build_dcs()
            fc = ext_builders.build_flowchart("BP0")
            for text in (dcs, fc):
                self._assert_valid_1c_xml(text)
                self.assertIn("<v8:lang>ru</v8:lang>", text)
                self.assertIn("<v8:lang>en</v8:lang>", text)
                self.assertIn("<v8:lang>ro</v8:lang>", text)

    def test_cli_gen_ext_bodies_writes_all_nine_files(self):
        import tempfile
        from pathlib import Path

        from xgen import cli

        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "ext_bodies"
            rc = cli.main([
                "gen", "ext-bodies",
                "--dst", str(dst),
                "--xml-version", "2.22",
                "--languages", "ru,en",
            ])
            self.assertEqual(rc, 0)
            written = sorted(dst.rglob("*.xml"))
            self.assertEqual(len(written), 9)
            for path in written:
                raw = path.read_bytes()
                self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), path)
                ET.fromstring(raw.decode("utf-8-sig"))
            dcs_text = (dst / "DCS/Ext/Template.xml").read_text(
                encoding="utf-8-sig")
            self.assertIn("<v8:lang>en</v8:lang>", dcs_text)
            fc_text = (dst / "Flowchart/Ext/Flowchart.xml").read_text(
                encoding="utf-8-sig")
            self.assertIn('version="2.22"', fc_text)
            self.assertIn(
                'xmlns:pal="http://v8.1c.ru/8.1/data/ui/colors/palette"',
                fc_text)


if __name__ == "__main__":
    unittest.main()
