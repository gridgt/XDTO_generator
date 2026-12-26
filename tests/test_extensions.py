"""Юнит-тесты генератора расширений конфигурации (CFE) и свойств 8.5.4."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from xgen import children as child_mod
from xgen import cli, generate, lint, paths, versioning
from xgen.cases import extensions
from xgen.errors import GenerateError


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _read_xml(path: Path) -> ET.Element:
    return ET.fromstring(path.read_text(encoding="utf-8-sig"))


def _find_text(root: ET.Element, name: str) -> str | None:
    for el in root.iter():
        if _local(el.tag) == name:
            return el.text or ""
    return None


class ExtensionTemplates(unittest.TestCase):
    def test_templates_are_clean_of_guids_and_literals(self):
        folder = paths.TEMPLATES / "Extensions"
        self.assertTrue(folder.is_dir())
        files = sorted(folder.glob("*.xml"))
        self.assertGreaterEqual(len(files), 5)
        for path in files:
            with self.subTest(template=path.name):
                row = lint.audit_file(path)
                self.assertEqual(row["guids"], 0)
                self.assertEqual(row["literals"], 0, row["literal_samples"])

    def test_profile_loads_all_expected_keys(self):
        profile = extensions.load_profile()
        self.assertEqual(profile["purposes"], ["Patch", "Customization", "AddOn"])
        self.assertEqual(
            profile["enums"]["ActionOnExtensionCheckFailure"],
            ["Error", "Warning", "Ignore", "Auto"])
        self.assertEqual(
            profile["enums"]["TypeReductionMode"],
            ["TransformValues", "DeleteData", "Deny"])


class ExtensionGeneration(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="xgen-ext-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_purposes_and_root_properties(self):
        for purpose in ("Patch", "Customization", "AddOn"):
            with self.subTest(purpose=purpose):
                out = self.tmp / purpose
                written = extensions.build_extension(
                    out, name="ТестРасш", prefix="ТР_",
                    purpose=purpose, xml_version="2.20",
                    keep_mapping_by_ids=False)
                self.assertTrue(written)
                cfg = _read_xml(out / "Configuration.xml")
                self.assertEqual(_find_text(cfg, "ObjectBelonging"), "Adopted")
                self.assertEqual(_find_text(cfg, "ConfigurationExtensionPurpose"), purpose)
                self.assertEqual(_find_text(cfg, "NamePrefix"), "ТР_")
                self.assertEqual(
                    _find_text(cfg, "KeepMappingToExtendedConfigurationObjectsByIDs"),
                    "false")
                self.assertEqual(
                    _find_text(cfg, "ConfigurationExtensionCompatibilityMode"),
                    "Version8_3_27")
                self.assertIn("Role.ОсновнаяРоль",
                              (out / "Configuration.xml").read_text(encoding="utf-8-sig"))
                # В 2.20 не должно быть свойств устойчивости 8.5.4 и Caption.
                self.assertIsNone(_find_text(cfg, "Caption"))
                self.assertIsNone(_find_text(cfg, "ActionOnConfigurationObjectMissing"))

    def test_version_221_has_caption_without_resilience(self):
        out = self.tmp / "v221"
        extensions.build_extension(out, name="ТестРасш", prefix="ТР_",
                                   xml_version="2.21")
        text = (out / "Configuration.xml").read_text(encoding="utf-8-sig")
        cfg = _read_xml(out / "Configuration.xml")
        self.assertIn('xmlns:pal="http://v8.1c.ru/8.1/data/ui/colors/palette"', text)
        self.assertIn('version="2.21"', text)
        self.assertIsNotNone(_find_text(cfg, "Caption"))
        self.assertIsNotNone(_find_text(cfg, "ShortCaption"))
        self.assertIsNone(_find_text(cfg, "ActionOnConfigurationObjectMissing"))

    def test_version_222_includes_all_five_resilience_properties(self):
        out = self.tmp / "v222"
        custom = {
            "actionOnConfigurationObjectMissing": "Ignore",
            "actionOnConfigurationExtensionChangeError": "Error",
            "defaultExtensionPropertyCheckAction": "Auto",
            "typeReductionByConfigurationExtensionMode": "DeleteData",
            "actionOnExtendedConfigurationObjectsMissing": {
                "adoptedObject": "Ignore",
                "notifiedObject": "Auto",
                "checkedObject": "Warning",
                "extendedObject": "Error",
            },
        }
        extensions.build_extension(
            out, name="ТестРасш", prefix="ТР_", purpose="AddOn",
            xml_version="2.22", resilience=custom)
        cfg = _read_xml(out / "Configuration.xml")
        self.assertEqual(_find_text(cfg, "ActionOnConfigurationObjectMissing"), "Ignore")
        self.assertEqual(_find_text(cfg, "DefaultExtensionPropertyCheckAction"), "Auto")
        self.assertEqual(
            _find_text(cfg, "TypeReductionByConfigurationExtensionMode"), "DeleteData")
        self.assertEqual(_find_text(cfg, "AdoptedObject"), "Ignore")
        self.assertEqual(_find_text(cfg, "NotifiedObject"), "Auto")
        self.assertEqual(_find_text(cfg, "CheckedObject"), "Warning")
        self.assertEqual(_find_text(cfg, "ExtendedObject"), "Error")

        form_meta = _read_xml(
            out / "Catalogs" / "БазовыйСправочник" / "Forms" / "ФормаЭлемента.xml")
        self.assertEqual(
            _find_text(form_meta, "ActionOnConfigurationObjectMissing"), "Ignore")
        self.assertEqual(
            _find_text(form_meta, "ActionOnConfigurationExtensionChangeError"), "Error")

    def test_adopted_objects_children_baseform_and_own_objects(self):
        out = self.tmp / "full"
        extensions.build_extension(
            out, name="ТестРасш", prefix="ТР_", xml_version="2.22")
        cat = _read_xml(out / "Catalogs" / "БазовыйСправочник.xml")
        self.assertEqual(_find_text(cat, "ObjectBelonging"), "Adopted")
        self.assertTrue(_find_text(cat, "ExtendedConfigurationObject"))
        child_tags = {_local(el.tag) for el in cat.iter()}
        self.assertTrue({"Attribute", "TabularSection", "Form", "Command"} <= child_tags)
        self.assertIn("ТР_Реквизит", (out / "Catalogs" / "БазовыйСправочник.xml").read_text(encoding="utf-8-sig"))
        self.assertIn("ТР_ТабличнаяЧасть", (out / "Catalogs" / "БазовыйСправочник.xml").read_text(encoding="utf-8-sig"))
        self.assertIn("ТР_Команда", (out / "Catalogs" / "БазовыйСправочник.xml").read_text(encoding="utf-8-sig"))

        doc = _read_xml(out / "Documents" / "БазовыйДокумент.xml")
        self.assertEqual(_find_text(doc, "ObjectBelonging"), "Adopted")
        self.assertIn("ТР_РеквизитДокумента", (out / "Documents" / "БазовыйДокумент.xml").read_text(encoding="utf-8-sig"))

        mod = _read_xml(out / "CommonModules" / "БазовыйМодуль.xml")
        self.assertEqual(_find_text(mod, "ObjectBelonging"), "Adopted")

        enum = _read_xml(out / "Enums" / "БазовоеПеречисление.xml")
        self.assertEqual(_find_text(enum, "ObjectBelonging"), "Adopted")
        ev = next(el for el in enum.iter() if _local(el.tag) == "EnumValue")
        self.assertEqual(_find_text(ev, "ObjectBelonging"), "Adopted")
        self.assertEqual(_find_text(ev, "Name"), "Значение1")

        role = _read_xml(out / "Roles" / "БазоваяРоль.xml")
        self.assertEqual(_find_text(role, "ObjectBelonging"), "Adopted")
        self.assertEqual(_find_text(role, "Property"), "Rights")
        self.assertEqual(_find_text(role, "State"), "Extended")

        form_body = _read_xml(
            out / "Catalogs" / "БазовыйСправочник" / "Forms"
            / "ФормаЭлемента" / "Ext" / "Form.xml")
        self.assertIsNotNone(next(
            (el for el in form_body.iter() if _local(el.tag) == "BaseForm"), None))
        label = next(el for el in form_body.iter() if _local(el.tag) == "LabelDecoration")
        self.assertGreaterEqual(int(label.attrib["id"]), 1000000)
        self.assertEqual(label.attrib["name"], "ТР_Надпись")

        own_mod = _read_xml(out / "CommonModules" / "ТР_СвойМодуль.xml")
        self.assertIsNone(_find_text(own_mod, "ObjectBelonging"))
        own_cat = _read_xml(out / "Catalogs" / "ТР_СвойСправочник.xml")
        self.assertIsNone(_find_text(own_cat, "ObjectBelonging"))

    def test_base_dir_uuids_are_extracted(self):
        base_dir = self.tmp / "base"
        ext_dir = self.tmp / "ext"
        objects = [
            ("CommonModule", "БазовыйМодуль"),
            ("Catalog", "БазовыйСправочник"),
            ("Document", "БазовыйДокумент"),
            ("Enum", "БазовоеПеречисление"),
            ("Role", "БазоваяРоль"),
        ]
        custom_children = {
            ("Catalog", "БазовыйСправочник"): {
                "forms": [child_mod.child_data(
                    "Form", "ФормаЭлемента", "Catalog", "БазовыйСправочник")]
            },
            ("Enum", "БазовоеПеречисление"): {
                "enumValues": [child_mod.child_data(
                    "EnumValue", "Значение1", "Enum", "БазовоеПеречисление")]
            },
        }
        with versioning.use("2.20"):
            generate.build_configuration(
                base_dir, objects, name="База", xml_version="2.20",
                object_children=custom_children)
        extensions.build_extension(
            ext_dir, name="ТестРасш", prefix="ТР_",
            base_dir=base_dir, xml_version="2.20")
        base_cat_uuid = _read_xml(
            base_dir / "Catalogs" / "БазовыйСправочник.xml").find(
            ".//{*}Catalog").attrib["uuid"]
        ext_cat = _read_xml(ext_dir / "Catalogs" / "БазовыйСправочник.xml")
        self.assertEqual(
            _find_text(ext_cat, "ExtendedConfigurationObject"), base_cat_uuid)

    def test_deterministic_bytes_on_rebuild(self):
        first = self.tmp / "det1"
        second = self.tmp / "det2"
        extensions.build_extension(first, name="ТестРасш", prefix="ТР_", xml_version="2.22")
        extensions.build_extension(second, name="ТестРасш", prefix="ТР_", xml_version="2.22")
        map1 = {p.relative_to(first): p.read_bytes()
                for p in first.rglob("*") if p.is_file()}
        map2 = {p.relative_to(second): p.read_bytes()
                for p in second.rglob("*") if p.is_file()}
        self.assertEqual(map1, map2)

    def test_invalid_purpose_and_resilience_rejected(self):
        with self.assertRaises(GenerateError):
            extensions.build_extension(self.tmp / "bad1", purpose="Invalid")
        with self.assertRaises(GenerateError):
            extensions.build_extension(
                self.tmp / "bad2", xml_version="2.22",
                resilience={"actionOnConfigurationObjectMissing": "Nope"})

    def test_invalid_and_version_mismatched_property_and_predefined_states(self):
        for bad_state in ("UnknownState", "CheckedAuto", "CheckedManual"):
            for ver in ("2.20", "2.21"):
                with self.subTest(state=bad_state, xml_version=ver):
                    with self.assertRaises(GenerateError):
                        extensions.build_extension(
                            self.tmp / ("bad_ps_%s_%s" % (ver, bad_state)),
                            xml_version=ver,
                            base_objects=[("Catalog", "БазCatalog")],
                            include_own=False, include_form=False,
                            property_overrides={"Catalog": [
                                {"property": "CodeLength", "value": "15",
                                 "state": bad_state},
                            ]})
        with self.assertRaises(GenerateError):
            extensions.build_extension(
                self.tmp / "bad_ps_222", xml_version="2.22",
                base_objects=[("Catalog", "БазCatalog")],
                include_own=False, include_form=False,
                property_overrides={"Catalog": [
                    {"property": "CodeLength", "value": "15",
                     "state": "NotAState"},
                ]})
        for bad_ext_state in ("InvalidPredefState", ""):
            with self.subTest(extensionState=bad_ext_state):
                with self.assertRaises(GenerateError):
                    extensions.build_extension(
                        self.tmp / ("bad_predef_%s" % (bad_ext_state or "empty")),
                        xml_version="2.22",
                        base_objects=[("Catalog", "БазCatalog")],
                        include_own=False, include_form=False,
                        predefined_items={"Catalog": {
                            "xsiType": "CatalogPredefinedItems",
                            "items": [{
                                "name": "Элем1", "code": "000000001",
                                "description": "Элем1", "isFolder": "false",
                                "extensionState": bad_ext_state,
                            }],
                        }})

    def test_adopted_and_own_children_preserve_canonical_child_order(self):
        out = self.tmp / "child_order"
        extensions.build_extension(
            out, name="Порядок", prefix="ПР_", xml_version="2.22",
            base_objects=[("Catalog", "БазСправочник")],
            include_own=False, include_own_children=True, include_form=True,
            adopted_children={"Catalog": [
                {"childKind": "TabularSection", "name": "БазТЧ"},
                {"childKind": "Attribute", "name": "БазРеквизит",
                 "stringLength": "10"},
            ]})
        cat = _read_xml(out / "Catalogs" / "БазСправочник.xml")
        co = cat.find(".//{*}Catalog/{*}ChildObjects")
        self.assertIsNotNone(co)
        tags = [_local(child.tag) for child in list(co)]
        self.assertEqual(
            tags,
            ["Attribute", "Attribute", "TabularSection", "TabularSection",
             "Form", "Command"])
        attr_names = [
            child.find("./{*}Properties/{*}Name").text
            for child in list(co) if _local(child.tag) == "Attribute"
        ]
        self.assertEqual(attr_names, ["БазРеквизит", "ПР_Реквизит"])

    def test_base_dir_uuids_extracted_for_adopted_children(self):
        base_dir = self.tmp / "base_children"
        ext_dir = self.tmp / "ext_children"
        nested_attr = child_mod.child_data(
            "Attribute", "ОбщееИмя", "Catalog", "БазСправочник")
        ts_first = child_mod.child_data(
            "TabularSection", "ДругаяТЧ", "Catalog", "БазСправочник")
        ts_first["attributes"] = [nested_attr]
        ts_target = child_mod.child_data(
            "TabularSection", "ОбщееИмя", "Catalog", "БазСправочник")
        top_attr = child_mod.child_data(
            "Attribute", "БазРеквизит", "Catalog", "БазСправочник")
        base_form = child_mod.child_data(
            "Form", "ФормаЭлемента", "Catalog", "БазСправочник")
        base_ev = child_mod.child_data(
            "EnumValue", "Значение1", "Enum", "БазПеречисление")
        custom_children = {
            ("Catalog", "БазСправочник"): {
                "attributes": [top_attr],
                "tabularSections": [ts_first, ts_target],
                "forms": [base_form],
            },
            ("Enum", "БазПеречисление"): {
                "enumValues": [base_ev],
            },
        }
        with versioning.use("2.22"):
            generate.build_configuration(
                base_dir,
                [("Catalog", "БазСправочник"), ("Enum", "БазПеречисление")],
                name="БазаДети", xml_version="2.22",
                object_children=custom_children)
        extensions.build_extension(
            ext_dir, name="РасшДети", prefix="РД_",
            base_dir=base_dir, xml_version="2.22",
            base_objects=[("Catalog", "БазСправочник"), ("Enum", "БазПеречисление")],
            include_own=False, include_own_children=False, include_form=True,
            adopted_children={"Catalog": [
                {"childKind": "Attribute", "name": "БазРеквизит",
                 "stringLength": "10"},
                {"childKind": "TabularSection", "name": "ОбщееИмя"},
            ]})
        cat = _read_xml(ext_dir / "Catalogs" / "БазСправочник.xml")
        co = cat.find(".//{*}Catalog/{*}ChildObjects")
        adopted_attr = next(el for el in co if _local(el.tag) == "Attribute")
        adopted_ts = next(el for el in co if _local(el.tag) == "TabularSection")
        self.assertEqual(
            adopted_attr.find("./{*}Properties/{*}ExtendedConfigurationObject").text,
            top_attr["uuid"])
        # Должен найтись uuid самой ТЧ «ОбщееИмя», а не вложенного реквизита в «ДругаяТЧ».
        self.assertEqual(
            adopted_ts.find("./{*}Properties/{*}ExtendedConfigurationObject").text,
            ts_target["uuid"])
        form_meta = _read_xml(
            ext_dir / "Catalogs" / "БазСправочник" / "Forms" / "ФормаЭлемента.xml")
        self.assertEqual(
            _find_text(form_meta, "ExtendedConfigurationObject"),
            base_form["uuid"])
        enum = _read_xml(ext_dir / "Enums" / "БазПеречисление.xml")
        ev = next(el for el in enum.iter() if _local(el.tag) == "EnumValue")
        self.assertEqual(
            ev.find("./{*}Properties/{*}ExtendedConfigurationObject").text,
            base_ev["uuid"])

    def test_cli_gen_extension(self):
        out = self.tmp / "cli_ext"
        rc = cli.main([
            "gen", "extension", "--name", "КлиРасш", "--prefix", "КР_",
            "--purpose", "Patch", "--xml-version", "2.22",
            "--dst", str(out),
        ])
        self.assertEqual(rc, 0)
        cfg = _read_xml(out / "Configuration.xml")
        self.assertEqual(_find_text(cfg, "Name"), "КлиРасш")
        self.assertEqual(_find_text(cfg, "ConfigurationExtensionPurpose"), "Patch")
        self.assertEqual(_find_text(cfg, "NamePrefix"), "КР_")


class ExtensionMatrix(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="xgen-ext-matrix-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_matrix_rejects_mixed_versions_without_touching_output(self):
        out = self.tmp / "matrix"
        extensions.build_extension_matrix(out, xml_version="2.22")
        (out / "notes.txt").write_bytes(b"mine")

        def snapshot():
            return {p.relative_to(out): p.read_bytes()
                    for p in out.rglob("*") if p.is_file()}

        original = snapshot()
        with self.assertRaisesRegex(GenerateError, "пустой каталог"):
            extensions.build_extension_matrix(out, xml_version="2.20")
        self.assertEqual(snapshot(), original)

    def test_matrix_records_equivalent_states_without_dropping_variants(self):
        out = self.tmp / "states"
        extensions.build_extension_matrix(out, xml_version="2.22")
        manifest = json.loads((out / "matrix_manifest.json").read_text("utf-8"))
        variants = {v["id"]: v for v in manifest["variants"]}
        checked = variants["property_state_Checked"]
        auto = variants["property_state_CheckedAuto"]
        self.assertEqual(auto["equivalent_to"], checked["id"])
        self.assertEqual(auto["propertyState"], "CheckedAuto")
        self.assertNotIn("equivalent_to", variants["property_state_CheckedManual"])
        self.assertEqual(manifest["unique_variants"], len(variants) - 1)

    def test_matrix_kinds_version_gating(self):
        k20 = extensions.matrix_kinds("2.20")
        k21 = extensions.matrix_kinds("2.21")
        k22 = extensions.matrix_kinds("2.22")
        self.assertEqual(len(k20), 47)
        self.assertEqual(len(k21), 48)
        self.assertEqual(len(k22), 49)
        self.assertNotIn("PaletteColor", k20)
        self.assertIn("PaletteColor", k21)
        self.assertNotIn("Queue", k21)
        self.assertIn("Queue", k22)

    def test_matrix_profile_enums_and_notes(self):
        profile = extensions.load_profile()
        self.assertEqual(
            profile["enums"]["HandlerCallType"],
            ["Before", "After", "Override", "ChangeAndValidate"])
        self.assertEqual(
            profile["enums"]["PropertyState222"],
            ["NotSet", "Checked", "Extended", "Notify", "MultiState",
             "CheckedAuto", "CheckedManual"])
        self.assertIn("ExtendDataObject", profile["platformNotes"])
        self.assertIn("Instead", profile["platformNotes"])

    def test_matrix_build_222_covers_all_variants(self):
        out = self.tmp / "mat222"
        written = extensions.build_extension_matrix(
            out, name="МатрРасш", prefix="МР_", xml_version="2.22")
        self.assertTrue(written)
        manifest = (out / "matrix_manifest.json").read_text(encoding="utf-8")
        self.assertIn('"all_kinds"', manifest)
        self.assertIn('"property_state_CheckedManual"', manifest)
        self.assertIn('"form_events_ChangeAndValidate"', manifest)
        self.assertIn('"res_ignore_deny"', manifest)

        all_dir = out / "all_kinds"
        # Adopted object specifics across all major families.
        cat_txt = (all_dir / "Catalogs" / "БазCatalog.xml").read_text(encoding="utf-8-sig")
        self.assertIn("<CodeLength>15</CodeLength>", cat_txt)
        self.assertIn("<DescriptionLength>50</DescriptionLength>", cat_txt)
        self.assertIn("<xr:Property>CodeLength</xr:Property>", cat_txt)
        self.assertIn("<xr:State>Extended</xr:State>", cat_txt)
        self.assertIn("CatalogTabularSection.БазCatalog.БазТЧ", cat_txt)
        self.assertIn("БазРеквизит", cat_txt)

        doc_txt = (all_dir / "Documents" / "БазDocument.xml").read_text(encoding="utf-8-sig")
        self.assertIn("<NumberLength>12</NumberLength>", doc_txt)
        self.assertIn("<xr:Property>NumberLength</xr:Property>", doc_txt)

        ir_txt = (all_dir / "InformationRegisters" / "БазInformationRegister.xml").read_text(encoding="utf-8-sig")
        self.assertIn("БазРесурс", ir_txt)
        self.assertIn("БазИзмерение", ir_txt)

        ar_txt = (all_dir / "AccumulationRegisters" / "БазAccumulationRegister.xml").read_text(encoding="utf-8-sig")
        self.assertIn("БазРесурс", ar_txt)
        self.assertIn("БазИзмерение", ar_txt)

        ep_txt = (all_dir / "ExchangePlans" / "БазExchangePlan.xml").read_text(encoding="utf-8-sig")
        self.assertIn("<xr:ThisNode>", ep_txt)

        sub_txt = (all_dir / "Subsystems" / "БазSubsystem.xml").read_text(encoding="utf-8-sig")
        self.assertIn("<xr:Property>CommandInterface</xr:Property>", sub_txt)
        self.assertIn("<Content/>", sub_txt)

        ct_txt = (all_dir / "CommonTemplates" / "БазCommonTemplate.xml").read_text(encoding="utf-8-sig")
        self.assertIn("<TemplateType>SpreadsheetDocument</TemplateType>", ct_txt)
        self.assertIn("<ActionOnConfigurationExtensionChangeError>", ct_txt)

        cf_txt = (all_dir / "CommonForms" / "БазCommonForm.xml").read_text(encoding="utf-8-sig")
        self.assertIn("<xr:Property>Form</xr:Property>", cf_txt)
        self.assertIn("<ActionOnConfigurationExtensionChangeError>", cf_txt)

        self.assertTrue((all_dir / "Queues" / "БазQueue.xml").is_file())
        self.assertTrue((all_dir / "PaletteColors" / "БазPaletteColor.xml").is_file())

        predef = (all_dir / "Catalogs" / "БазCatalog" / "Ext" / "Predefined.xml").read_text(encoding="utf-8-sig")
        self.assertIn("<ExtensionState>AdoptedCheck</ExtensionState>", predef)
        self.assertIn("<xr:Property>Predefined</xr:Property>", cat_txt)

    def test_property_state_omission_and_explicit_variants(self):
        out = self.tmp / "ps"
        extensions.build_extension_matrix(out, xml_version="2.22")
        for omitted in ("Checked", "CheckedAuto"):
            txt = (out / ("property_state_%s" % omitted)
                   / "Catalogs" / "БазCatalog.xml").read_text(encoding="utf-8-sig")
            self.assertNotIn("<xr:PropertyState>", txt)
            self.assertIn("<CodeLength>15</CodeLength>", txt)
        for explicit in ("Extended", "Notify", "CheckedManual"):
            txt = (out / ("property_state_%s" % explicit)
                   / "Catalogs" / "БазCatalog.xml").read_text(encoding="utf-8-sig")
            self.assertIn("<xr:State>%s</xr:State>" % explicit, txt)

    def test_baseform_event_calltypes_and_reject_instead(self):
        out = self.tmp / "ev"
        extensions.build_extension_matrix(out, xml_version="2.22")
        for ct in ("Before", "After", "Override", "ChangeAndValidate"):
            fb = (out / ("form_events_%s" % ct) / "Catalogs" / "БазCatalog"
                  / "Forms" / "ФормаЭлемента" / "Ext" / "Form.xml").read_text(encoding="utf-8-sig")
            self.assertIn('name="OnOpen" callType="%s"' % ct, fb)
            self.assertIn('name="OnCreateAtServer" callType="%s"' % ct, fb)
            self.assertIn('name="OnChange" callType="%s"' % ct, fb)
            self.assertIn("<BaseForm", fb)
        with self.assertRaises(GenerateError):
            extensions.build_extension(
                self.tmp / "bad_ct", xml_version="2.22",
                form_call_type="Instead")

    def test_resilience_variants_enumerate_all_854_values(self):
        out = self.tmp / "res"
        extensions.build_extension_matrix(out, xml_version="2.22")
        seen_check, seen_tr, seen_change = set(), set(), set()
        for spec in extensions.resilience_variants():
            cfg = _read_xml(out / spec["id"] / "Configuration.xml")
            seen_check.add(_find_text(cfg, "ActionOnConfigurationObjectMissing"))
            seen_check.add(_find_text(cfg, "DefaultExtensionPropertyCheckAction"))
            seen_check.add(_find_text(cfg, "AdoptedObject"))
            seen_check.add(_find_text(cfg, "NotifiedObject"))
            seen_check.add(_find_text(cfg, "CheckedObject"))
            seen_check.add(_find_text(cfg, "ExtendedObject"))
            seen_tr.add(_find_text(cfg, "TypeReductionByConfigurationExtensionMode"))
            cf = _read_xml(out / spec["id"] / "CommonForms" / "БазCommonForm.xml")
            seen_change.add(_find_text(cf, "ActionOnConfigurationExtensionChangeError"))
        self.assertEqual(seen_check, {"Error", "Warning", "Ignore", "Auto"})
        self.assertEqual(seen_change, {"Error", "Warning", "Ignore", "Auto"})
        self.assertEqual(seen_tr, {"TransformValues", "DeleteData", "Deny"})

    def test_matrix_build_220_and_221_omit_resilience_and_use_three_property_states(self):
        expected_kinds = {"2.20": 47, "2.21": 48}
        for ver, count in expected_kinds.items():
            with self.subTest(xml_version=ver):
                out = self.tmp / ("mat_%s" % ver.replace(".", ""))
                extensions.build_extension_matrix(
                    out, name="МатрВерс", prefix="МВ_", xml_version=ver,
                    compatibility_mode="Version8_3_27",
                    keep_mapping_by_ids=False)
                manifest = json.loads(
                    (out / "matrix_manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(len(manifest["kinds"]), count)
                ids = [item["id"] for item in manifest["variants"]]
                ps_states = [item["propertyState"]
                             for item in manifest["variants"]
                             if "propertyState" in item]
                self.assertEqual(ps_states, ["Checked", "Extended", "Notify"])
                self.assertFalse(any(vid.startswith("res_") for vid in ids))
                self.assertFalse((out / "property_state_CheckedAuto").exists())
                self.assertFalse((out / "property_state_CheckedManual").exists())
                cfg = _read_xml(out / "all_kinds" / "Configuration.xml")
                self.assertEqual(
                    _find_text(cfg, "ConfigurationExtensionCompatibilityMode"),
                    "Version8_3_27")
                self.assertEqual(
                    _find_text(cfg, "KeepMappingToExtendedConfigurationObjectsByIDs"),
                    "false")
                self.assertIsNone(_find_text(cfg, "ActionOnConfigurationObjectMissing"))

    def test_cli_gen_extension_matrix_mode(self):
        out = self.tmp / "cli_mat"
        rc = cli.main([
            "gen", "extension", "--mode", "matrix",
            "--name", "КлиМатр", "--prefix", "КМ_",
            "--xml-version", "2.22",
            "--compatibility", "Version8_3_27", "--no-keep-mapping",
            "--dst", str(out),
        ])
        self.assertEqual(rc, 0)
        self.assertTrue((out / "matrix_manifest.json").is_file())
        self.assertTrue((out / "all_kinds" / "Configuration.xml").is_file())
        cfg = _read_xml(out / "all_kinds" / "Configuration.xml")
        self.assertEqual(
            _find_text(cfg, "ConfigurationExtensionCompatibilityMode"),
            "Version8_3_27")
        self.assertEqual(
            _find_text(cfg, "KeepMappingToExtendedConfigurationObjectsByIDs"),
            "false")

    def test_adopted_tabular_section_uses_descriptor_prefixes(self):
        out = self.tmp / "ts_pref"
        extensions.build_extension(
            out, name="ТЧПреф", prefix="ТП_", xml_version="2.20",
            base_objects=[("ChartOfAccounts", "БазПС")],
            adopted_children={"ChartOfAccounts": [
                {"childKind": "TabularSection", "name": "ПризнакиУчета"},
            ]},
            include_own=False, include_form=False)
        txt = (out / "ChartsOfAccounts" / "БазПС.xml").read_text(
            encoding="utf-8-sig")
        self.assertIn(
            "ChartOfAccountsTabularSection.БазПС.ПризнакиУчета", txt)
        self.assertIn(
            "ChartOfAccountsTabularSectionRow.БазПС.ПризнакиУчета", txt)


if __name__ == "__main__":
    unittest.main()
