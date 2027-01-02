"""Проверки сценария сборки без запуска платформы."""

import json
import subprocess
import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import sample
import sample_forms
import sample_refusals
from xgen import form_model, values, versioning
from xgen.cases import eds, form_fields, variants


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

    @patch("sample.native")
    def test_independent_loads_keep_order_and_skip_extensions(self, native):
        self.write("sample.cf", "main")
        extension = self.write("small/20/sample.cfe", "extension").parent
        last = self.write("small/41/sample.cf", "last").parent
        sample.independent_exports(self.root, [self.root, extension, last], self.root / "data")
        calls = [c.args for c in native.call_args_list]
        self.assertEqual([c[3] for c in calls], ["create", "load", "export", "load", "export"])
        self.assertEqual([c[4] for c in calls[1:]],
                         [folder / path for folder in (self.root, last)
                          for path in ("sample.cf", "independent/again")])
        self.assertTrue(all(c[1] == self.root / "main/db3" for c in calls))

    def test_only_measured_dump_suffix_can_differ_after_cf(self):
        info = "ConfigDumpInfo.xml"
        prefix = '<Metadata configVersion="' + "a" * 32
        source = prefix + '12abc345"/>'
        loaded = prefix + '00000000"/>'
        self.write("sample.cf", "cf")
        self.write("native/" + info, source)
        self.write("again/" + info, loaded)
        with versioning.use_sample(sample.profile_for("8.5.1.1621")), self.assertRaises(RuntimeError):
            sample.compare_exports(self.root)
        with versioning.use_sample(sample.profile_for("8.5.4.2145")):
            self.write("independent/again/" + info, source)
            with self.assertRaisesRegex(RuntimeError, "двух загрузок"):
                sample.compare_exports(self.root)
            for wrong in (loaded.replace("aa", "ab"), loaded.replace("00", "01"),
                          loaded.replace("Metadata", "Other")):
                for tree in ("again", "independent/again"):
                    self.write(tree + "/" + info, wrong)
                with self.assertRaisesRegex(RuntimeError, "Выгрузки различаются"):
                    sample.compare_exports(self.root)
            for tree in ("again", "independent/again"):
                self.write(tree + "/" + info, loaded)
            self.assertEqual(sample.compare_exports(self.root), sample.digest(self.root / "native"))
            self.assertIn(info, (self.root / "differences.tsv").read_text())
            self.write("native/extra.xml", "A")
            with self.assertRaisesRegex(RuntimeError, "Выгрузки различаются"):
                sample.compare_exports(self.root)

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

    def test_predefined_sets_keep_every_input_once(self):
        cases = [(("Form", "RowActionsPanel", ""), {}),
                 (("PDFDocumentField", "Table", ""), {}),
                 (("Form", "Table", ""), {})]
        profile = sample.profile_for("8.5.4.2145")
        profile["separate_children"] = {"Table": ["PDFDocumentField"]}
        with versioning.use_sample(profile):
            batches = sample_forms.predefined_sets(self.root, cases)
            self.assertEqual(batches, {self.root / "panels": cases[:1],
                                       self.root / "PDFDocumentField.Table": cases[1:2],
                                       self.root: cases[2:]})
            with self.assertRaisesRegex(ValueError, "PDFDocumentField"):
                sample_forms.predefined_sets(self.root, cases[2:])

    def test_nested_tables_in_8327(self):
        cases = [((kind, "Table", ""), {}) for kind in [*form_model.kinds(), "Form"]]
        with versioning.use_sample(sample.profile_for("8.3.27.2214")):
            groups = sample_forms.predefined_sets(self.root, cases)
        self.assertEqual(len(groups.pop(self.root)), 17)
        self.assertEqual(len(groups), 20)
        for path, batch in groups.items():
            (key, _), = batch
            self.assertTrue(key[0].endswith("Field"))
            self.assertEqual(path.name, key[0] + ".Table")

    @patch("sample.databases", return_value=("first", "second"))
    @patch("sample.native")
    def test_timeout_preserves_completed_child_cycle(self, native, databases):
        folder = self.root / "predefined"
        panel = folder / "panels"
        for path in (folder, panel):
            (path / "src").mkdir(parents=True)

        def attempt(path, db, data, action, target, ext):
            if path == folder:
                raise subprocess.TimeoutExpired(["ibcmd", action], 600)

        native.side_effect = attempt
        trees = []
        with patch("sample_forms.residual_sources", return_value={"pair": "place"}) as missing, \
                patch("sample_forms.stalled_pairs", return_value={"pair"}):
            self.assertEqual(sample.run_predefined(self.root, "data", "model", trees, retry=True), {"pair": "place"})
            missing.assert_called_once_with(self.root, "model")
        self.assertEqual(trees, [panel])
        self.assertEqual([c.args[3] for c in native.call_args_list],
                         ["import", "export", "save", "load", "export", "import"])
        native.side_effect = subprocess.TimeoutExpired(["ibcmd", "export"], 600)
        with self.assertRaises(subprocess.TimeoutExpired):
            sample.run_predefined(self.root, "data", "model", [])

    @patch("sample.databases")
    @patch("sample.cycle")
    def test_default_names_stalled_pairs_without_import(self, cycle, databases):
        (self.root / "predefined/src").mkdir(parents=True)
        key = ("form", "Form", "Table", "")
        with patch("sample_forms.stalled_pairs", return_value={key}), \
                patch("sample_forms.residual_sources", return_value={key: "source", "other": "frame"}), \
                patch("builtins.print") as output:
            pending = sample.run_predefined(self.root, "data", "model", [])
        cycle.assert_not_called()
        output.assert_called_with("Form.Table")
        self.assertEqual(pending, {key: "source"})

    @patch("sample.build")
    def test_incomplete_exit_for_all_profiles(self, build):
        for version, count in [("8.3.27.2214", 173), ("8.5.1.1621", 173), ("8.5.4.2145", 177)]:
            with versioning.use_sample(sample.profile_for(version)):
                self.assertEqual(len(sample_forms.stalled_pairs()), count)
            for flags, result in [([], "skipped"), (["--retry-stalled"], "timeout")]:
                build.return_value = [{"verdict": result}] * count + [{"verdict": "not checked"}]
                with patch("sys.argv", ["sample.py", "out", "--data", "data", "--version", version, *flags]), \
                        patch("builtins.print") as output:
                    self.assertEqual(sample.main(), 1)
                self.assertEqual(build.call_args.args[-1], bool(flags))
                self.assertIn(str(count), output.call_args.args[0])
                self.assertIn("EPF", output.call_args.args[0])

    def test_profile_scopes_generation_and_refusals(self):
        item = dict(kind="ExternalDataSource", name="А", eds_property="Type",
                    property="Table.Field.Type",
                    value={"inner": values.fragment("composite_type", catalog="А", document="Б")})
        build = "8.5.1.1621"
        with versioning.use_sample(sample.profile_for(build)), patch("sample.run") as run:
            sample.generate(self.root, "all")
            args = run.call_args.args
            self.assertEqual(args[args.index("--version") + 1], build)
            self.assertEqual(args[args.index("--xml-version") + 1], "2.21")
            self.assertFalse(form_fields._skipped_value("InputField", "QuickChoice", "auto"))
            self.assertIn("Client", variants.platform_aliases(build)["CommonModule"])
            self.assertIn("составной тип", eds.refusal(item, build)["reason"])
            self.assertIsNone(eds.refusal(dict(item, property="Function.Type"), build))
            self.assertIsNone(eds.refusal(item, "8.5.1.1622"))
        self.assertEqual(sample.version(), "8.3.27.2214")
        self.assertEqual(versioning.current(), "2.20")
        self.assertFalse(variants.platform_aliases(build))
        self.assertIsNone(eds.refusal(item, build))
        with versioning.use("2.21"):
            self.assertTrue(form_fields._skipped_value("InputField", "QuickChoice", "auto"))

    def test_refusal_requires_an_import_and_its_own_error(self):
        from xgen.coverage_variants import _refusals

        build = "8.5.1.1621"
        key = ("form", "Table", "RowActionsShowType", "ShowAlways")
        profile = sample.profile_for(build)
        self.write("refused/0/src/Configuration.xml",
                   "<MetaDataObject><Configuration><Properties/></Configuration></MetaDataObject>")
        self.write("refused/0/src/Catalogs/A/Forms/F/Ext/Form.xml",
                   "<Form><ChildItems><Table><RowActionsShowType>ShowAlways</RowActionsShowType>"
                   "</Table></ChildItems></Form>")
        (self.root / "small").mkdir()

        def attempt(folder, db, data, action, src=None, ext=None):
            if action == "create":
                return
            self.assertEqual(action, "import")
            self.assertEqual(src, self.root / "refused/0/src")
            log = self.write("refused/0/import-db1.log", "[ERROR] Проба. " + message)
            raise sample_refusals.NativeError(action, 1, log)

        with versioning.use_sample(profile), patch("sample.native", side_effect=attempt) as run:
            message = profile["variant_refusals"][0]["message"]
            path = sample.run_small(self.root, self.root / "data")
            run.assert_called_with(self.root / "refused/0", self.root / "refused/0/db",
                                   self.root / "data", "import", self.root / "refused/0/src", None)
            self.assertEqual(_refusals(path, {key}, build)[key][2], "Проба. " + message)
            message = "Другая ошибка"
            with self.assertRaisesRegex(RuntimeError, "Изменился отказ"):
                sample_refusals.check(attempt, self.root, None, profile["variant_refusals"])
            with self.assertRaisesRegex(RuntimeError, "приняла"):
                sample_refusals.check(lambda *args: None, self.root, None, profile["variant_refusals"])

    @patch("sample.native")
    def test_export_refusal_needs_successful_import(self, native):
        row = sample.profile_for("8.5.4.2145")["variant_refusals"][0]
        self.write("src/Configuration.xml",
                   "<MetaDataObject><Configuration><Properties/></Configuration></MetaDataObject>")
        log = self.write("export-db.log", "[ERROR] " + row["message"])
        native.side_effect = [None, sample_refusals.NativeError("export", 1, log)]
        sample_refusals.try_one(native, self.root, None, None, row)
        self.assertEqual([c.args[3] for c in native.call_args_list], ["import", "export"])
        native.side_effect = sample_refusals.NativeError("import", 1, log)
        with self.assertRaises(sample_refusals.NativeError):
            sample_refusals.try_one(native, self.root, None, None, row)

    def test_compatibility_refusals_do_not_share_a_database(self):
        profile = sample.profile_for("8.5.4.2145")
        rows = profile["variant_refusals"][:2]
        for i, row in enumerate(rows):
            tag = row["property"]
            self.write(f"refused/{i}/src/Configuration.xml",
                       f"<MetaDataObject><Configuration><Properties><{tag}>Version8_1</{tag}>"
                       "</Properties></Configuration></MetaDataObject>")
        seen = set()

        def attempt(folder, db, data, action, *args):
            if action == "create":
                self.assertNotIn(db, seen)
                seen.add(db)
            elif action == "export":
                self.assertIn(db, seen)
                log = self.write(folder / "export-db.log", "[ERROR] " + rows[int(folder.name)]["message"])
                raise sample_refusals.NativeError(action, 1, log)

        with versioning.use_sample(profile):
            sample_refusals.check(attempt, self.root, None, rows)
            self.assertEqual(len(seen), 2)
            with self.assertRaisesRegex(RuntimeError, "Нет исходного значения"):
                sample_refusals.check(attempt, self.root, None, [dict(rows[0], value="DontUse")])

    @patch("sample.ctypes.windll", create=True)
    @patch("sample.subprocess.Popen")
    @patch("sample.platform.ibcmd", return_value="ibcmd")
    def test_affinity_only_on_request(self, ibcmd, popen, windows):
        process = popen.return_value.__enter__.return_value
        process.wait.return_value = 0
        profile = sample.profile_for("8.3.27.2214")
        pin = windows.kernel32.SetProcessAffinityMask
        with versioning.use_sample(profile):
            sample.native(self.root, Path("first"), "data", "create")
            pin.assert_not_called()
            for cpu in (0, 4):
                profile["cpu"] = cpu
                sample.native(self.root, Path(str(cpu)), "data", "create")
        self.assertEqual([call.args[1].value for call in pin.call_args_list], [1, 16])

    @patch("sample.ctypes.windll", create=True)
    @patch("sample.build")
    def test_cpu_must_be_allowed_before_generation(self, build, windows):
        def mask(handle, allowed, system):
            allowed._obj.value = 4
            return True

        windows.kernel32.GetProcessAffinityMask.side_effect = mask

        def run(*args):
            self.assertEqual(versioning.sample_profile()["cpu"], 2)
            return []

        build.side_effect = run
        args = ["sample.py", "out", "--data", "data", "--cpu"]
        with patch("sys.argv", args + ["0"]), patch("sys.stderr"), self.assertRaises(SystemExit):
            sample.main()
        build.assert_not_called()
        with patch("sys.argv", args + ["2"]), patch("builtins.print"):
            self.assertEqual(sample.main(), 0)

    def test_unknown_build_never_runs_platform(self):
        with patch("sys.argv", ["sample.py", str(self.root), "--data", "data",
                               "--version", "8.5.1.1622"]), patch("sample.build") as build, \
                patch("sys.stderr"), self.assertRaises(SystemExit) as error:
            sample.main()
        self.assertEqual(error.exception.code, 2)
        build.assert_not_called()

    def test_equal_exports_in_wrong_format_are_rejected(self):
        for side in ("native", "again"):
            self.write(side + "/Configuration.xml", '<MetaDataObject version="2.20"/>')
        with versioning.use_sample(sample.profile_for("8.5.1.1621")), \
                self.assertRaisesRegex(RuntimeError, "формат выгрузки"):
            sample.check(self.root, [self.root])

    def test_root_group_and_legacy_name_are_written(self):
        self.write("Configuration.xml", "<Configuration><Properties><First/>"
                   "<Second>value</Second></Properties></Configuration>")
        sample.filled_root(self.root, [{"name": "example"}],
                           {"example": [{"property": "First", "value": values.text("A")}]},
                           [0], rename={"Second": "Legacy"})
        props = ET.parse(self.root / "Configuration.xml").find("Properties")
        self.assertEqual([(p.tag, p.text) for p in props], [("First", "A"), ("Legacy", "value")])

    def test_extension_child_file_and_inline_field(self):
        from xgen.cases import extensions, sample_extensions
        from xgen.model.xdto import XDToModel

        profile = sample.profile_for("8.5.4.2145")
        model = XDToModel({}, {}, set(), [])
        states = extensions.resilience_variants()
        for index, state in enumerate(states):
            with self.subTest(state=state["id"]), versioning.use_sample(profile):
                root = self.root / str(index)
                declaration = sample_extensions._child(
                    "Table", "Data", root, model, profile["resilience"], state)
                name = ET.fromstring(declaration).text
                table = ET.parse(root / "Tables" / (name + ".xml")).getroot()
                self.assertEqual(table.get("version"), "2.22")
                actions = table.findall(".//{*}ActionOnConfigurationObjectMissing")
                self.assertEqual([a.text for a in actions],
                                 [state["actionOnConfigurationObjectMissing"]] * 2)
                self.assertIsNotNone(table.find(".//{*}ChildObjects/{*}Field"))

    @patch("sample.root_specs", return_value={})
    @patch("sample.filled_root")
    def test_root_refusal_keeps_the_extension_and_its_number(self, fill, specs):
        value = "Version8_1"
        main = dict(name="Main", property="CompatibilityMode", value=value)
        ext = dict(name="Ext", property="ConfigurationExtensionCompatibilityMode", value=value)
        other = dict(main, name="Other", value="Version8_2_13")
        doc = dict(cases=[main, other], extensions=[ext])
        roots = self.write("roots/_manifest.json", json.dumps(doc)).parent
        for case in [main, other, ext]:
            self.write("roots/" + case["name"] + "/data", case["name"])
        profile = dict(sample.profile_for("8.5.4.2145"), root_counts=[2, 1],
                       cases=[0, 1], standalone=1, resilience=None)
        profile["variant_refusals"] = [r for r in profile["variant_refusals"]
                                       if r["property"] == "CompatibilityMode"]
        with versioning.use_sample(profile):
            sample.prepare_small(roots, self.root)
        small = self.root / "small"
        self.assertFalse((small / "00").exists())
        self.assertEqual((self.root / "refused/0/src/data").read_text(), "Main")
        self.assertEqual((small / "01/src/data").read_text(), "Other")
        self.assertEqual((small / "02/src/data").read_text(), "Ext")
        fill.assert_called_once()
