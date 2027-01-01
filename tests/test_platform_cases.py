"""Матрица для нативного импорта. Проверки без установленной платформы."""

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from xgen import generate, identity, values
from xgen.cases import configuration, eds, variants
from xgen.commands import combine
from xgen.model.xdto import Property


BUILD = "8.3.27.2214"
OTHER = "8.3.27.2215"


class Model:
    def properties(self, kind):
        props = {
            "CommonModule": ("Client", "boolean"),
            "Command": ("ModifiesData", "boolean"),
            "Method": ("Handler", "string"),
            "Attribute": ("BinaryDataStorageLocationUse", "BinaryDataStorageLocationUse"),
            "Template": ("TemplateType", "TemplateType"),
            "CommonTemplate": ("TemplateType", "TemplateType"),
        }
        return [Property(*props[kind], "xs", False, False, None, 1)] if kind in props else []

    def enum_values(self, name):
        return {"TemplateType": ["SpreadsheetDocument", "TextDocument", "ActiveDocument"],
                "BinaryDataStorageLocationUse": ["Use", "DontUse"]}.get(name, [])

    def child_object_order(self, kind):
        return {"Configuration": ["Language", "Catalog", "Document", "Role",
                                  "CommonModule", "ExternalDataSource", "HTTPService"],
                "Catalog": ["Command", "Attribute", "Template"],
                "Document": ["Command"]}.get(kind, [])


class PlatformCases(unittest.TestCase):
    def test_command_modules_have_distinct_owners_without_renaming_files(self):
        def commands(rules):
            result = {}
            for kind in ("Catalog", "Document"):
                for case, xml in generate.matrix(Model(), kind, "Base", rules=rules):
                    if case.get("property") == "Command.ModifiesData":
                        command = ET.fromstring(xml).find(".//{*}Command")
                        result[case["name"]] = command.get("uuid")
            return result

        legacy = commands(variants.load_rules())
        scoped = commands(variants.platform_rules(Model()))
        self.assertEqual(len(legacy), 4)
        self.assertEqual(len(set(legacy.values())), 2)
        self.assertEqual(legacy.keys(), scoped.keys())
        self.assertEqual(len(set(scoped.values())), 4)
        self.assertEqual(legacy, commands(variants.load_rules()))

    @patch("xgen.commands.combine.helpers.specs", return_value=[])
    def test_only_repeated_child_ids_change_in_selected_matrix(self, _helpers):
        def ids(kinds, enabled, limit=None):
            with tempfile.TemporaryDirectory() as tmp:
                combine.build(tmp, model=Model(), kinds=kinds, with_forms=False,
                              platform_cases=enabled, version=BUILD, limit=limit)
                return {(p.parent.name, p.name, child.tag): child.get("uuid")
                        for p in Path(tmp).glob("*/*.xml")
                        for child in ET.parse(p).iter()
                        if child.tag.split("}")[-1] in {"Command", "URLTemplate", "Method"}
                        and child.get("uuid")}

        single = ["Catalog"]
        self.assertEqual(ids(single, False), ids(single, True))
        service = ["HTTPService"]
        self.assertEqual(len(ids(service, True, 1)), 2)
        self.assertEqual(ids(service, False, 1), ids(service, True, 1))
        selected = ["Catalog", "Document", "HTTPService"]
        before, after = ids(selected, False), ids(selected, True)
        self.assertEqual(before.keys(), after.keys())
        self.assertEqual(len(after), len(set(after.values())))
        self.assertEqual(after, ids(selected[::-1], True))
        for key, uid in before.items():
            self.assertEqual(uid == after[key], list(before.values()).count(uid) == 1)

    @patch("xgen.commands.combine.helpers.specs", return_value=[])
    def test_build_specific_rules(self, _helpers):
        item = dict(kind="ExternalDataSource", name="Источник", eds_property="Type",
                    eds_target="Field", property="Table.Field.Type",
                    value={"inner": values.fragment("composite_type", catalog="А", document="Б")})
        for version in (BUILD, OTHER, None):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                doc = combine.build(tmp, model=Model(), kinds=["CommonModule"],
                                    version=version, with_forms=False, platform_cases=True)
                clients = [e for e in doc["entries"] if e["property"] == "Client"]
                with patch.object(generate, "matrix", return_value=[(item, "<root/>")]):
                    doc = combine.build(tmp, model=Model(), kinds=["ExternalDataSource"],
                                        version=version, with_forms=False, platform_cases=True)
                path = Path(tmp) / "ExternalDataSources" / "Источник.xml"
                self.assertEqual(path.exists(), version != BUILD)
                self.assertEqual(doc["metadata"], int(version != BUILD))
                self.assertEqual(len(doc["excluded"]), int(version == BUILD))
                self.assertEqual(len(clients), 2 if version == BUILD else 0)

    @patch.object(configuration, "ALL_HELPERS", ())
    def test_root_missing_slots_are_excluded(self):
        prop = "DefaultConstantForm"

        class Root(Model):
            def properties(self, kind):
                if kind == "Configuration":
                    return [Property(prop, "MDObjectRef", "xr", False, False, None, 1)]
                return []

        def build(enabled):
            with tempfile.TemporaryDirectory() as tmp:
                doc = configuration.build_matrix(tmp, Root(), version=BUILD, bodies=False,
                                                 limit=None, platform_cases=enabled)
                self.assertEqual({p.name for p in Path(tmp).iterdir() if p.is_dir()},
                                 {c["name"] for c in doc["cases"]})
                return doc

        legacy = build(False)
        self.assertEqual(legacy["objects"], 4)
        self.assertNotIn("excluded", legacy)
        doc = build(True)
        self.assertEqual(doc["objects"], 1)
        self.assertEqual(doc["cases"], legacy["cases"][:1])
        self.assertEqual([(c["property"], c["value"]) for c in doc["excluded"]],
                         [(prop, c["value"]) for c in legacy["cases"][1:]])
        self.assertTrue(all(c["reason"] for c in doc["excluded"]))

    def test_root_alias_requires_matching_build(self):
        prop = "SynchronousExtensionAndAddInCallUseMode"
        item = dict(configuration._base_spec(), property=prop, described="Use", helpers=[],
                    overrides=[{"property": prop, "value": values.text("Use")}])
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                configuration, "specs", return_value=[item]):
            doc = configuration.build_matrix(tmp, Model(), version=OTHER, platform_cases=True)
            self.assertEqual(doc["cases"], [])
            self.assertEqual([e["property"] for e in doc["excluded"]], [prop])

    def test_only_external_fields_refuse_composite_types(self):
        item = dict(kind="ExternalDataSource", name="Источник", eds_property="Type",
                    value={"inner": values.fragment("composite_type", catalog="А", document="Б")})
        for prop in ("Table.Field.Type", "Cube.DimensionTable.Field.Type"):
            record = eds.refusal(dict(item, property=prop), BUILD)
            self.assertEqual(record["platform_version"], BUILD)
            self.assertIsNone(eds.refusal(dict(item, property=prop), OTHER))
            self.assertEqual(record["value"], item["value"]["inner"])
        for prop in ("Cube.Resource.Type", "Function.Type"):
            self.assertIsNone(eds.refusal(dict(item, property=prop), BUILD))
        self.assertIsNone(eds.refusal(dict(item, property="Table.Field.Type",
                                           value={"inner": values.fragment("string_type")}), BUILD))

    def test_alias_and_available_template_types(self):
        rules = variants.platform_rules(Model(), BUILD)
        cases = generate.matrix(Model(), "CommonModule", "Base", rules=rules)
        xml = [ET.fromstring(t) for s, t in cases if s["property"] == "Client"]
        self.assertEqual({e.findtext(".//{*}Client") for e in xml}, {"true", "false"})
        self.assertTrue(all(e.find(".//{*}ClientOrdinaryApplication") is None for e in xml))
        for kind, key in (("Catalog", "Template.TemplateType"), ("CommonTemplate", "TemplateType")):
            cases = generate.matrix(Model(), kind, "Base", rules=rules)
            types = [s["synonym"]["value"] for s, _ in cases if s["property"] == key]
            self.assertIn("ActiveDocument", types)
            self.assertNotIn("GeographicalSchema", types)

    def test_full_matrix_writes_template_bodies_and_section_attributes(self):
        class FullModel(Model):
            def properties(self, kind):
                if kind == "TabularSection":
                    return [Property("StandardAttributes", "StandardAttributes",
                                     "xs", False, False, None, 1)]
                return super().properties(kind)

            def child_object_order(self, kind):
                if kind == "Catalog":
                    return ["Template", "TabularSection"]
                return super().child_object_order(kind)

            def enum_values(self, name):
                if name == "TemplateType":
                    return ["SpreadsheetDocument", "BinaryData", "AddIn"]
                return super().enum_values(name)

        model = FullModel()
        with values.use_all_values(True):
            rules = variants.platform_rules(model)
            cases = [item for kind in ("Catalog", "CommonTemplate")
                     for item in generate.matrix(model, kind, "Base", rules=rules,
                                                 bodies=True)]
        section, = [ET.fromstring(xml) for spec, xml in cases
                    if spec.get("property") == "TabularSection.StandardAttributes"]
        line = section.find(".//{*}TabularSection/{*}Properties/"
                            "{*}StandardAttributes/{*}StandardAttribute")
        self.assertEqual(line.get("name"), "LineNumber")
        self.assertEqual(line.findtext("{*}FillChecking"), "ShowError")
        for key, prefix in (("Template.TemplateType", "Templates/Макет1/"),
                            ("TemplateType", "")):
            files = {s["synonym"]["value"]: s.get("extra_files", {})
                     for s, _ in cases if s.get("property") == key}
            self.assertTrue(files["BinaryData"][prefix + "Ext/Template.bin"])
            self.assertFalse(any("Ext/" in path for path in files["AddIn"]))
            self.assertNotIn("TextDocument", files)

    @patch("xgen.commands.combine.helpers.specs", return_value=[])
    def test_explicit_storage_value_survives_writing(self, _helpers):
        with tempfile.TemporaryDirectory() as tmp:
            doc = combine.build(tmp, model=Model(), kinds=["Catalog"],
                                with_forms=False, platform_cases=True)
            case = next(c for c in doc["entries"] if c["value"] == "Use"
                        and c["property"] == "Attribute.BinaryDataStorageLocationUse")
            path = Path(tmp) / "Catalogs" / (case["name"] + ".xml")
            self.assertEqual(ET.parse(path).findtext(".//{*}BinaryDataStorageLocationUse"), "Use")

    def test_extension_replaces_previous_configuration(self):
        prop = "ConfigurationExtensionPurpose"
        item = dict(configuration._base_spec(), property=prop, described="Patch")
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                configuration, "specs", return_value=[item]):
            folder = Path(tmp) / item["name"]
            stale = folder / "Languages" / "Old.xml"
            stale.parent.mkdir(parents=True)
            stale.touch()
            configuration.build_matrix(tmp, Model(), version=BUILD, platform_cases=True)
            self.assertTrue((folder / "Configuration.xml").is_file())
            self.assertFalse(stale.exists())

    def test_root_synonym_keeps_test_value(self):
        item = dict(configuration._base_spec(), property="Synonym", helpers=[],
                    overrides=[{"property": "Synonym", "value": values.local("Проверка")}])
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                configuration, "specs", return_value=[item]):
            configuration.build_matrix(tmp, Model(), version=BUILD, platform_cases=True)
            root = ET.parse(Path(tmp) / item["name"] / "Configuration.xml")
            self.assertEqual(root.findtext(".//{*}Synonym//{*}content"), "Проверка")

    def test_extension_has_its_own_root(self):
        prop = "KeepMappingToExtendedConfigurationObjectsByIDs"
        item = {"property": prop, "described": "false", "name": "Расширение",
                "marker": identity.marker("Configuration", property=prop, value="false"),
                "overrides": [{"property": prop, "value": values.text("false")}]}
        with tempfile.TemporaryDirectory() as tmp:
            configuration._extension_case(Path(tmp), item, "2.20", Model())
            root = ET.parse(Path(tmp) / item["name"] / "Configuration.xml")
            self.assertEqual(root.findtext(".//{*}" + prop), "false")
            self.assertEqual(root.findtext(".//{*}ObjectBelonging"), "Adopted")
            self.assertIsNone(root.find(".//{*}DefaultRunMode"))
            self.assertEqual(root.findtext(".//{*}Synonym//{*}content"), item["marker"])

    def test_root_groups_and_legacy_compatibility_companion(self):
        def case(key, value):
            return dict(configuration._base_spec(), property=key, described=value,
                        name=key, helpers=[],
                        overrides=[{"property": key, "value": values.text(value)}])

        mode = "ConfigurationExtensionCompatibilityMode"
        storage = "BinaryDataStorageMode"
        legacy = "SynchronousExtensionAndAddInCallUseMode"
        items = [case(mode, "Version8_1"), case(storage, "DontUse"), case(legacy, "Use")]
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                configuration, "specs", return_value=items):
            doc = configuration.build_matrix(tmp, Model(), version=BUILD, platform_cases=True)
            self.assertEqual([c["property"] for c in doc["extensions"]], [mode])
            self.assertEqual([c["property"] for c in doc["cases"]], [storage, legacy])
            for key, value in ((mode, "Version8_1"), (storage, "DontUse"), (legacy, "Use")):
                root = ET.parse(Path(tmp) / key / "Configuration.xml")
                self.assertEqual(root.findtext(".//{*}" + key), value)
                if key == mode:
                    self.assertEqual(root.findtext(".//{*}DefaultRunMode"), "OrdinaryApplication")
