"""Режим `gen variants`: инварианты сборки, дельты, хеши, кеш и фильтры."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from xgen import generate, identity, values
from xgen.cases import variant_catalog
from xgen.commands import gen as gen_commands
from xgen.proof import digest
from xgen.variants import build as variants_build


class FakeModel:
    """Модель без платформы: фильтр не меняет шаблоны, виды известны."""

    def __init__(self):
        self.order = generate._child_order("2.20", None)

    def properties(self, kind):
        return []

    def enum_values(self, name):
        return []

    def child_object_order(self, kind):
        if kind == "Configuration":
            return list(self.order)
        return []


def _catalog(candidates):
    kind = "CommonModule"
    base = identity.base_identity(kind)
    return {
        "kind": kind,
        "collection": "CommonModules",
        "identity": {"name": base["name"], "uuid": base["uuid"],
                     "marker": base["marker"]},
        "base_children": None,
        "cases": candidates,
        "excluded": [],
    }


def _candidate(prop, described, xml_value=None):
    return {
        "key": "property:%s=%s" % (prop, described),
        "family": "property",
        "property": prop,
        "value": described,
        "mode": "",
        "baseline": "base",
        "overrides": [{"property": prop,
                       "value": values.text(xml_value or described)}],
        "expected_status": "stored",
    }


def _build(dst, catalog, **kwargs):
    model = FakeModel()
    with mock.patch.object(
            variant_catalog, "collect", return_value=catalog):
        return variants_build.build(
            model, catalog["kind"], dst, version="8.3.27.2170",
            xml_version="2.20", **kwargs)


class BuildInvariants(unittest.TestCase):
    def test_default_with_companions(self):
        from xgen.model.xdto import Property
        from xgen.verify import variants as verify_variants

        class Model(FakeModel):
            def properties(self, kind):
                if kind == target:
                    return [Property(prop, type_name, "d4p1", False, False, None, 1)]
                return []

            def enum_values(self, name):
                return ["DontUse", "Separate"] if name == "DataSeparation" else []

        for target, prop, type_name, value in (
                ("ExchangePlan", "IncludeConfigurationExtensions", "boolean", "false"),
                ("CommonAttribute", "DataSeparation", "DataSeparation", "DontUse")):
            with self.subTest(kind=target), tempfile.TemporaryDirectory() as tmp:
                doc = variants_build.build(Model(), target, tmp, include_default=True)
                case = next(c for c in doc["cases"]
                            if c["property"] == prop and c["value"] == value)
                root = Path(tmp) / target
                self.assertEqual(case["expected_delta"], [])
                self.assertEqual(case["expected_status"], "same_as_default")
                verify_variants._check_export_delta(
                    root / case["baseline"], root / case["dir"], doc, case)
                with self.assertRaises(verify_variants.VariantsVerifyError):
                    verify_variants._check_export_delta(
                        root / "base", root / case["dir"], doc, case)

    def test_explicit_default_requires_equal_exports(self):
        from xgen.model.xdto import Property
        from xgen.verify import variants as verify_variants

        class ModuleModel(FakeModel):
            def properties(self, kind):
                if kind == "CommonModule":
                    return [Property("Global", "boolean", "d4p1",
                                     False, False, None, 1)]
                return []

        with tempfile.TemporaryDirectory() as tmp:
            doc = variants_build.build(ModuleModel(), "CommonModule", tmp,
                                       include_default=True)
            cases = {c["value"]: c for c in doc["cases"]
                     if c["property"] == "Global"}
            default = cases["false"]
            self.assertEqual(default["expected_status"], "same_as_default")
            self.assertEqual(default["expected_delta"], [])
            root = Path(tmp) / "CommonModule"
            verify_variants._check_export_delta(
                root / "base", root / default["dir"], doc, default)
            with self.assertRaises(verify_variants.VariantsVerifyError):
                verify_variants._check_export_delta(
                    root / "base", root / cases["true"]["dir"], doc, default)

    def test_identity_delta_determinism_and_excluded(self):
        candidates = [
            _candidate("Global", "true"),
            _candidate("Privileged", "true"),
            _candidate("Global", "false"),  # совпадает с базовым
            {
                "key": "property:Missing=true", "family": "property",
                "property": "Missing", "value": "true", "mode": "",
                "baseline": "base",
                "overrides": [{"property": "Missing",
                               "value": values.text("true")}],
                "expected_status": "stored",
            },
        ]
        catalog = _catalog(candidates)
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "a", Path(tmp) / "b"
            doc1 = _build(first, catalog)
            doc2 = _build(second, catalog)
            self.assertEqual(doc1, doc2)
            self.assertEqual((first / "CommonModule" / "variants.json").read_bytes(),
                             (second / "CommonModule" / "variants.json").read_bytes())
            self.assertEqual(
                digest.tree_digest(first / "CommonModule"),
                digest.tree_digest(second / "CommonModule"))
            root = first / "CommonModule"
            self.assertEqual(len(doc1["cases"]), 2)
            self.assertEqual([case["id"] for case in doc1["cases"]], [1, 2])
            self.assertEqual([case["key"] for case in doc1["cases"]],
                             ["property:Global=true",
                              "property:Privileged=true"])
            reasons = {item["key"]: item["reason"]
                       for item in doc1["excluded"]}
            self.assertIn("совпадает", reasons["property:Global=false"])
            self.assertIn("Missing", reasons["property:Missing=true"])
            base_xml = (root / "base" / "CommonModules"
                        / (doc1["identity"]["name"] + ".xml")).read_text(
                            encoding="utf-8-sig")
            for case in doc1["cases"]:
                case_xml = (root / case["dir"] / "CommonModules"
                            / (doc1["identity"]["name"] + ".xml")).read_text(
                                encoding="utf-8-sig")
                self.assertIn(doc1["identity"]["uuid"], case_xml)
                self.assertIn(doc1["identity"]["marker"], case_xml)
                self.assertIn(doc1["identity"]["marker"], base_xml)
                self.assertEqual(len(case["expected_delta"]), 1)
                self.assertEqual(
                    case["expected_delta"][0]["xml_path"],
                    "CommonModule/Properties/%s" % case["property"])
                self.assertEqual(
                    case["config_digest"]["tree_sha256"],
                    digest.tree_digest(root / case["dir"]))
            self.assertTrue((root / "manifest.json").is_file())
            self.assertEqual(
                doc1["cases"][0]["input_sha256"],
                variants_build.input_digest(
                    "CommonModule", "property:Global=true",
                    platform_version="8.3.27.2170", xml_version="2.20",
                    expected_delta=doc1["cases"][0]["expected_delta"],
                    baseline_sha256=doc1["base_config_digest"]["tree_sha256"]))

    def test_filters_preserve_full_catalog_numbers(self):
        catalog = _catalog([
            _candidate("Global", "true"),
            _candidate("Privileged", "true"),
            _candidate("ServerCall", "true"),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            full = _build(Path(tmp) / "full", catalog)
            ids = {case["key"]: case["id"] for case in full["cases"]}
            filtered = _build(
                Path(tmp) / "filtered", catalog, property_filter="Privileged")
            self.assertEqual(len(filtered["cases"]), 1)
            case = filtered["cases"][0]
            self.assertEqual(case["id"], ids["property:Privileged=true"])
            self.assertEqual(case["dir"], "c/%04d" % case["id"])
            self.assertFalse(
                (Path(tmp) / "filtered" / "CommonModule" / "c"
                 / "0001").exists())

    def test_check_detects_changed_hashes_without_publishing(self):
        catalog = _catalog([_candidate("Global", "true")])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "set"
            _build(root, catalog)
            checked = _build(root, catalog, check=True)
            self.assertTrue(checked["ok"])
            self.assertEqual(checked["checked"], 1)
            changed = _catalog([_candidate("Global", "true",
                                            xml_value="false")])
            with self.assertRaises(variants_build.VariantsCheckError):
                _build(root, changed, check=True)
            stored = json.loads(
                (root / "CommonModule" / "variants.json").read_text(
                    encoding="utf-8"))
            self.assertEqual(len(stored["cases"]), 1)
            self.assertIn("true", stored["cases"][0]["key"])

    def test_failed_publish_keeps_existing_set_and_cleans_staging(self):
        catalog = _catalog([_candidate("Global", "true")])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "out"
            _build(root, catalog)
            sentinel = root / "CommonModule" / "sentinel.txt"
            sentinel.write_text("keep", encoding="utf-8")
            with mock.patch.object(
                    variants_build, "_write_manifest",
                    side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    _build(root, catalog)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")
            leftovers = [path for path in root.iterdir()
                         if path.name.startswith("CommonModule.tmp-")]
            self.assertEqual(leftovers, [])

    def test_default_dst_is_separate_from_matrix(self):
        args = SimpleNamespace(dst=Path("out/matrix"))
        self.assertEqual(
            gen_commands._default_target(args, "variants"),
            Path("out/variants"))

    def test_presence_delta_added_child(self):
        from xgen import children as child_nodes

        kind = "Catalog"
        base = identity.base_identity(kind)
        child = child_nodes.child_data("Attribute", "Атрибут1", kind,
                                       base["name"])
        catalog = {
            "kind": kind,
            "collection": "Catalogs",
            "identity": {"name": base["name"], "uuid": base["uuid"],
                         "marker": base["marker"]},
            "base_children": None,
            "baselines": {"b/01": {"children": None}},
            "cases": [{
                "key": "child:Attribute.absent-present",
                "family": "child",
                "property": "Attribute.absent-present",
                "value": "present",
                "mode": "absent-present",
                "baseline": "b/01",
                "overrides": [],
                "children": {"attributes": [child]},
                "presence": [{"action": "add", "tag": "Attribute",
                              "name": "Атрибут1"}],
                "expected_status": "stored",
            }],
            "excluded": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            doc = _build(Path(tmp) / "out", catalog)
            case = doc["cases"][0]
            self.assertEqual(case["expected_delta"][0]["change"],
                             "child_added")
            self.assertIsNone(case["expected_delta"][0]["xml_path"])
            # В `_check_report` такой отчёт принимается без свойств.
            checked = _build(Path(tmp) / "out", catalog, check=True)
            self.assertTrue(checked["ok"])

    def test_profile_baseline_and_child_delta_path(self):
        from xgen import children as child_nodes

        kind = "Catalog"
        base = identity.base_identity(kind)
        child = child_nodes.child_data("Attribute", "Атрибут1", kind,
                                       base["name"])
        catalog = {
            "kind": kind,
            "collection": "Catalogs",
            "identity": {"name": base["name"], "uuid": base["uuid"],
                         "marker": base["marker"]},
            "base_children": None,
            "baselines": {"b/01": {"children": {
                "attributes": [child]}}},
            "cases": [{
                "key": "child:Attribute.PasswordMode=true",
                "family": "child",
                "property": "Attribute.PasswordMode",
                "value": "true",
                "mode": "",
                "baseline": "b/01",
                "overrides": [{
                    "owner": [{"tag": "Attribute", "name": "Атрибут1"}],
                    "property": "PasswordMode",
                    "value": values.text("true"),
                }],
                "expected_status": "stored",
            }],
            "excluded": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            doc = _build(Path(tmp) / "out", catalog)
            root = Path(tmp) / "out" / kind
            self.assertTrue((root / "b" / "01").is_dir())
            self.assertIn("b/01", doc["profiles"])
            case = doc["cases"][0]
            self.assertEqual(case["baseline"], "b/01")
            self.assertEqual(case["baseline_sha256"],
                             doc["profiles"]["b/01"]["config_digest"]["tree_sha256"])
            self.assertEqual(
                case["expected_delta"][0]["xml_path"],
                "Catalog/ChildObjects/Attribute/Атрибут1/Properties/PasswordMode")
            self.assertIn("<PasswordMode>true</PasswordMode>",
                          (root / case["dir"] / "Catalogs"
                           / (base["name"] + ".xml")).read_text(
                               encoding="utf-8-sig"))
            checked = _build(Path(tmp) / "out", catalog, check=True)
            self.assertTrue(checked["ok"])


class ExportDeltaCheck(unittest.TestCase):
    XML = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses">'
        '<CommonModule uuid="11111111-1111-1111-1111-111111111111">'
        '<Properties><Name>X</Name><Global>%s</Global></Properties>'
        '</CommonModule></MetaDataObject>'
    )

    def write(self, root: Path, value: str):
        target = root / "CommonModules" / "X.xml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.XML % value, encoding="utf-8")

    def document(self):
        return {
            "collection": "CommonModules",
            "kind": "CommonModule",
            "identity": {"name": "X",
                         "uuid": "11111111-1111-1111-1111-111111111111"},
        }

    def case(self, delta):
        return {"expected_delta": delta}

    def test_export_delta_matches_expected(self):
        from xgen.verify import variants as verify_variants

        with tempfile.TemporaryDirectory() as tmp:
            base, case = Path(tmp) / "base", Path(tmp) / "case"
            self.write(base, "false")
            self.write(case, "true")
            delta = [{
                "file": "CommonModules/X.xml",
                "xml_path": "CommonModule/Properties/Global",
                "from": "false", "to": "true",
            }]
            checked = verify_variants._check_export_delta(
                base, case, self.document(), self.case(delta))
        self.assertEqual(checked["mode"], "ibcmd-export")
        self.assertEqual(len(checked["properties"]), 1)

    def test_export_delta_rejects_missing_and_extra_changes(self):
        from xgen.verify import variants as verify_variants

        with tempfile.TemporaryDirectory() as tmp:
            base, case = Path(tmp) / "base", Path(tmp) / "case"
            self.write(base, "false")
            self.write(case, "true")
            delta = [{
                "file": "CommonModules/X.xml",
                "xml_path": "CommonModule/Properties/Global",
                "from": "false", "to": "true",
            }]
            with self.assertRaises(verify_variants.VariantsVerifyError):
                verify_variants._check_export_delta(
                    base, base, self.document(), self.case(delta))
            extra = case / "CommonModules" / "Other.xml"
            extra.write_text("<MetaDataObject/>", encoding="utf-8")
            with self.assertRaises(verify_variants.VariantsVerifyError):
                verify_variants._check_export_delta(
                    base, case, self.document(), self.case(delta))

    def test_export_delta_file_only_body(self):
        from xgen.verify import variants as verify_variants

        base_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses">'
            '<Interface uuid="11111111-1111-1111-1111-111111111111">'
            '<Properties><Name>X</Name></Properties>'
            '</Interface></MetaDataObject>'
        )
        document = {
            "collection": "Interfaces", "kind": "Interface",
            "identity": {"name": "X",
                         "uuid": "11111111-1111-1111-1111-111111111111"},
        }
        relative = "Interfaces/X/Ext/Interface.bin"
        delta = [{
            "file": relative, "xml_path": None,
            "from": None, "to": "present",
        }]
        with tempfile.TemporaryDirectory() as tmp:
            base, case = Path(tmp) / "base", Path(tmp) / "case"
            for root in (base, case):
                path = root / "Interfaces" / "X.xml"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(base_xml, encoding="utf-8")
            body = case / relative
            body.parent.mkdir(parents=True, exist_ok=True)
            body.write_bytes(b"\x01\x02")
            checked = verify_variants._check_export_delta(
                base, case, document, {"expected_delta": delta})
        self.assertEqual(checked["mode"], "ibcmd-export")
        self.assertEqual(checked["properties"], [])

    def test_export_delta_wsdefinition_body(self):
        from xgen.verify import variants as verify_variants

        base_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses">'
            '<WSReference uuid="11111111-1111-1111-1111-111111111111">'
            '<Properties><Name>X</Name></Properties>'
            '</WSReference></MetaDataObject>'
        )
        document = {
            "collection": "WSReferences", "kind": "WSReference",
            "identity": {"name": "X",
                         "uuid": "11111111-1111-1111-1111-111111111111"},
        }
        relative = "WSReferences/X/Ext/WSDefinition.xml"
        delta = [{
            "file": relative, "xml_path": None,
            "from": None, "to": "present",
        }]
        with tempfile.TemporaryDirectory() as tmp:
            base, case = Path(tmp) / "base", Path(tmp) / "case"
            for root in (base, case):
                path = root / "WSReferences" / "X.xml"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(base_xml, encoding="utf-8")
            body = case / relative
            body.parent.mkdir(parents=True, exist_ok=True)
            body.write_text("<definitions/>", encoding="utf-8")
            checked = verify_variants._check_export_delta(
                base, case, document, {"expected_delta": delta})
        self.assertEqual(checked["mode"], "ibcmd-export")

    def test_export_delta_presence(self):
        from xgen.verify import variants as verify_variants

        base_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses">'
            '<Catalog uuid="11111111-1111-1111-1111-111111111111">'
            '<Properties><Name>X</Name></Properties><ChildObjects/>'
            '</Catalog></MetaDataObject>'
        )
        case_xml = base_xml.replace(
            "<ChildObjects/>",
            '<ChildObjects><Attribute uuid="22222222-2222-2222-2222-'
            '222222222222"><Properties><Name>Атрибут1</Name>'
            '</Properties></Attribute></ChildObjects>')
        document = {
            "collection": "Catalogs", "kind": "Catalog",
            "identity": {"name": "X",
                         "uuid": "11111111-1111-1111-1111-111111111112"},
        }
        delta = [{
            "file": "Catalogs/X.xml", "xml_path": None,
            "change": "child_added", "child_kind": "Attribute",
            "child_name": "Атрибут1",
            "from": None, "to": "present",
        }]
        with tempfile.TemporaryDirectory() as tmp:
            base, case = Path(tmp) / "base", Path(tmp) / "case"
            for root, text in ((base, base_xml), (case, case_xml)):
                path = root / "Catalogs" / "X.xml"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            checked = verify_variants._check_export_delta(
                base, case, document, {"expected_delta": delta})
        self.assertEqual(checked["mode"], "ibcmd-export")

    def test_export_delta_child_path(self):
        from xgen.verify import variants as verify_variants

        template = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses">'
            '<Catalog uuid="11111111-1111-1111-1111-111111111111">'
            '<Properties><Name>X</Name></Properties><ChildObjects>'
            '<Attribute uuid="22222222-2222-2222-2222-222222222222">'
            '<Properties><Name>Атрибут1</Name>'
            '<PasswordMode>%s</PasswordMode></Properties>'
            '</Attribute></ChildObjects></Catalog></MetaDataObject>'
        )
        document = {
            "collection": "Catalogs", "kind": "Catalog",
            "identity": {"name": "X",
                         "uuid": "11111111-1111-1111-1111-111111111111"},
        }
        delta = [{
            "file": "Catalogs/X.xml",
            "xml_path": ("Catalog/ChildObjects/Attribute/Атрибут1/"
                         "Properties/PasswordMode"),
            "from": "false", "to": "true",
        }]
        with tempfile.TemporaryDirectory() as tmp:
            base, case = Path(tmp) / "base", Path(tmp) / "case"
            for root, flag in ((base, "false"), (case, "true")):
                path = root / "Catalogs" / "X.xml"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(template % flag, encoding="utf-8")
            checked = verify_variants._check_export_delta(
                base, case, document, {"expected_delta": delta})
        self.assertEqual(checked["mode"], "ibcmd-export")


class ReportCheck(unittest.TestCase):
    def document(self, kind="Catalog"):
        return {"kind": kind, "identity": {"name": "X"}}

    def test_nested_child_object_properties_are_target_delta(self):
        from xgen.verify import variants as verify_variants

        report = {
            "configuration": {"properties": []},
            "objects": [
                {"full_name": "Справочник.X", "name": "X",
                 "state": "changed", "depth": 2, "properties": []},
                {"full_name": "Справочник.X.Реквизит.Атрибут1",
                 "name": "Атрибут1", "state": "changed", "depth": 3,
                 "properties": [{"name": "Пароль", "state": "changed",
                                 "depth": 4}]},
            ],
        }
        checked = verify_variants._check_report(
            self.document(),
            {"expected_delta": [{"xml_path": "Catalog/ChildObjects/"
                                             "Attribute/Атрибут1/Properties/"
                                             "PasswordMode"}]},
            report)
        self.assertEqual(checked["properties"][0]["name"], "Пароль")

    def test_body_only_report_without_properties_is_accepted(self):
        from xgen.verify import variants as verify_variants

        report = {
            "configuration": {"properties": []},
            "objects": [
                {"full_name": "ОбщийМодуль.X", "name": "X",
                 "state": "changed", "depth": 2, "properties": []},
            ],
        }
        checked = verify_variants._check_report(
            self.document("CommonModule"),
            {"expected_delta": [{"file": "CommonModules/X/Ext/Module.bsl",
                                 "xml_path": None}]},
            report)
        self.assertEqual(checked["object"], "ОбщийМодуль.X")


class RegisterRecords(unittest.TestCase):
    def test_subordinate_information_register_gets_document_registrar(self):
        kind = "InformationRegister"
        base = identity.base_identity(kind)
        specs = [{
            "kind": "Document",
            "name": "Документ_UpdateDBCfg",
            "registerRecords": [],
        }]
        base_specs = variants_build._config_helper_specs(
            kind, base, specs, [])
        self.assertEqual(base_specs[0]["registerRecords"], [])
        subordinate = variants_build._config_helper_specs(
            kind, base, specs, [{
                "property": "WriteMode",
                "value": values.text("RecorderSubordinate"),
            }])
        self.assertEqual(
            subordinate[0]["registerRecords"],
            ["InformationRegister.%s" % base["name"]])
        self.assertEqual(specs[0]["registerRecords"], [])


class CacheValidation(unittest.TestCase):
    def case(self):
        return {
            "config_digest": {"tree_sha256": "tree-a"},
            "input_sha256": "input-a",
            "baseline_sha256": "base-a",
            "expected_delta": [{"file": "CommonModules/X.xml",
                                "xml_path": "CommonModule/Properties/Global",
                                "from": "false", "to": "true"}],
        }

    def test_cache_key_covers_hashes_versions_and_delta(self):
        base = self.case()
        key = variants_build.cache_key(base, "8.3.27.2170", "2.20")
        self.assertEqual(
            key, variants_build.cache_key(self.case(), "8.3.27.2170", "2.20"))
        mutations = [
            ("config_digest", {"tree_sha256": "tree-b"}),
            ("input_sha256", "input-b"),
            ("baseline_sha256", "base-b"),
            ("expected_delta", [{"file": "CommonModules/X.xml",
                                 "xml_path": "CommonModule/Properties/Global",
                                 "from": "false", "to": "false"}]),
        ]
        for field, value in mutations:
            changed = self.case()
            changed[field] = value
            self.assertNotEqual(
                key, variants_build.cache_key(changed, "8.3.27.2170", "2.20"))
        self.assertNotEqual(
            key, variants_build.cache_key(base, "8.5.1.1150", "2.21"))

    def test_cache_valid_requires_matching_key_reports_and_normalization(self):
        from xgen.verify import variants as verify_variants

        result = {
            "status": "platform_proven",
            "cache_key": "key-a",
            "delta_match": True,
            "report": "cmp/0001.report.txt",
            "report_json": "cmp/0001.report.json",
            "normalization": {"clean": True},
        }
        case = {"platform_result": result}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "cmp").mkdir()
            (root / "cmp" / "0001.report.txt").write_text(
                "report", encoding="utf-8")
            (root / "cmp" / "0001.report.json").write_text(
                "{}", encoding="utf-8")
            self.assertTrue(
                verify_variants._cache_valid(case, "key-a", root))
            self.assertFalse(
                verify_variants._cache_valid(case, "key-b", root))
            result.pop("normalization")
            self.assertFalse(
                verify_variants._cache_valid(case, "key-a", root))
            result["normalization"] = {"clean": True}
            (root / "cmp" / "0001.report.json").unlink()
            self.assertFalse(
                verify_variants._cache_valid(case, "key-a", root))


class CatalogClassification(unittest.TestCase):
    def test_property_selection_and_exclusions(self):
        specs = [
            {"property": None, "name": "Base"},
            {"property": "Global", "name": "Case1",
             "synonym": {"value": "true"},
             "overrides": [("Global", values.text("true"))]},
            {"property": "Global", "name": "Case2",
             "synonym": {"value": "false"}, "same_as_default": True,
             "overrides": [("Global", values.text("false"))]},
            {"property": "StandardAttributes.Description.Length",
             "name": "Case3", "synonym": {"value": "20"},
             "overrides": [{"owner": [{"standard": True,
                                       "name": "Description"}],
                            "property": "Length",
                            "value": values.text("20")}]},
            {"property": "Predefined.name", "name": "Case4",
             "predefined": [{"name": "X"}],
             "synonym": {"value": "X"}},
        ]
        with mock.patch.object(
                variant_catalog.variants, "specs", return_value=specs):
            cases, excluded = variant_catalog.property_cases(
                None, "CommonModule", "Base", rules={})
        self.assertEqual([item["key"] for item in cases],
                         ["property:Global=true"])
        reasons = {item["property"]: item["reason"] for item in excluded}
        self.assertIn("совпадает", reasons["Global"])
        self.assertIn("predefined", reasons["Predefined.name"])
        self.assertIn("standard", reasons[
            "StandardAttributes.Description.Length"])
        with mock.patch.object(
                variant_catalog.variants, "specs", return_value=specs):
            cases, _ = variant_catalog.property_cases(
                None, "CommonModule", "Base", rules={},
                include_standard=True)
        self.assertEqual(
            [item["key"] for item in cases],
            ["property:Global=true",
             "standard:StandardAttributes.Description.Length=20"])

    def test_self_reference_uses_base_name(self):
        specs = [
            {"property": None, "name": "Base"},
            {"property": "InputByString", "name": "Variant1",
             "synonym": {"value": "self"},
             "overrides": [("InputByString", {
                 "attrs": {},
                 "inner": "<xr:Field>Catalog.Variant1.StandardAttribute.Code"
                          "</xr:Field>"})]},
        ]
        with mock.patch.object(
                variant_catalog.variants, "specs", return_value=specs):
            cases, _ = variant_catalog.property_cases(
                None, "Catalog", "Base", rules={})
        value = cases[0]["overrides"][0]["value"]["inner"]
        self.assertIn("Catalog.Base.StandardAttribute.Code", value)
        self.assertNotIn("Variant1", value)

    def test_standard_family_opt_in(self):
        self.assertFalse(
            variant_catalog.family_requested(None, "standard"))
        self.assertFalse(
            variant_catalog.family_requested("property,child", "standard"))
        self.assertTrue(
            variant_catalog.family_requested("property, standard",
                                             "standard"))

    def test_property_filter_matches_prefix(self):
        cases = [
            {"family": "property", "property": "CodeLength"},
            {"family": "property", "property": "CodeSeries"},
            {"family": "child", "property": "Attribute.Comment"},
        ]
        self.assertEqual(
            len(variant_catalog.select(cases, property_filter="Code")), 2)
        self.assertEqual(
            len(variant_catalog.select(cases, family_filter="child")), 1)


if __name__ == "__main__":
    unittest.main()
