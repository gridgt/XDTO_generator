"""Сверка с выгрузкой на маленькой модели без установленной платформы."""

import csv
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from xgen import cli, form_model
from xgen.model.xdto import Property, XDToModel


def prop(name, typ):
    return Property(name, typ, "", False, False, None, 1)


def model():
    result = XDToModel({"Mode": ["One", "Two"]}, {
        "Configuration": [prop("Mode", "Mode"), prop("Help", "ExternalProperty")],
        "Attribute": [prop("Flag", "boolean"), prop("ObjectBelonging", "Mode")],
        "MDObjectBase": [prop("uuid", "boolean")],
        "CommonModule": [prop("Client", "boolean")],
        "Form": [prop("Title", "string")],
    }, set(), [])
    types = {
        "Form": {"base": None, "props": [
            ("Title", "string", None), ("Items", "Compound", None),
            ("EditMode", "TableFieldEditMode", None)]},
        "LabelDecoration": {"base": None, "props": [("Title", "string", None)]},
        "InputField": {"base": None, "props": [
            ("Visible", "boolean", "true"), ("DisplayImportance", "boolean", None)]},
        "UsualGroup": {"base": None, "props": [
            ("Representation", "Style", "WeakSeparation"),
            ("Group", "GroupType", "Vertical"), ("Mode", "ModeType", None)]},
    }
    enums = {"GroupType": ["Vertical", "Horizontal", "Auto"],
             "Style": ["Line", "WeakSeparation", "StrongSeparation"],
             "TableFieldEditMode": ["Enter", "Directly"], "ModeType": ["A", "B", "C"]}
    result.form_model = form_model._build_form_model(
        "model", types, enums, [], form_model.profile())
    result.form_model["platform_version"] = "8.3.27.2214"
    return result


def form(items):
    return ('<Form xmlns="http://v8.1c.ru/8.3/xcf/logform">'
            '<ChildItems>' + items + '</ChildItems></Form>')


def config(value, child=""):
    return ('<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses">'
            '<Configuration uuid="abc"><Properties><Mode>' + value +
            '</Mode></Properties><ChildObjects>' + child +
            '</ChildObjects></Configuration></MetaDataObject>')


class Variants(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dst = self.root / "out"
        self.model = model()
        self.args = ["coverage-variants", "--dst", str(self.dst)]

    def pair(self, source, native, name="sample.xml"):
        for folder, xml in (("src", source), ("export", native)):
            path = self.root / folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if xml:
                path.write_text(xml, encoding="utf-8")
        self.args.extend(["--pair", str(self.root / "src"), str(self.root / "export")])
        self.root = self.root / "next"

    def count(self, *options, code=0):
        output = io.StringIO()
        with patch.object(XDToModel, "from_source", return_value=self.model), \
                redirect_stdout(output), redirect_stderr(output):
            result = cli.main(self.args + list(options))
        self.assertEqual(result, code, output.getvalue())
        if code == 2:
            return
        with (self.dst / "variants.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f, delimiter=";"))
        index = {(r["area"], r["type"], r["property"], r["value"]): r for r in rows}
        self.assertEqual(len(index), len(rows))
        return index

    def complete_rows(self, source, native):
        from xgen import coverage_variants

        pairs = [(self.root / "src", self.root / "export")]
        self.pair(source, native)
        coverage_variants.report(self.model, pairs, self.dst, complete=True)
        with (self.dst / "variants.csv").open(encoding="utf-8-sig") as stream:
            return {(r["type"], r["property"], r["value"]): r
                    for r in csv.DictReader(stream, delimiter=";")}

    def test_missing_element_is_distinct_from_missing_property(self):
        rows = self.complete_rows(
            form('<InputField name="A"><Visible>true</Visible></InputField>'
                 '<InputField name="B"><Visible>false</Visible></InputField>'),
            form('<InputField name="B"/>'))
        gone = rows["InputField", "Visible", "true"]
        self.assertEqual(gone["verdict"], "element missing")
        self.assertEqual(gone["lost_count"], "0")
        self.assertEqual(rows["InputField", "Visible", "false"]["verdict"], "lost")
        self.assertEqual(rows["InputField", "Visible", ""]["verdict"], "lost")

    def test_written_value_still_reports_missing_element(self):
        from xgen import coverage_variants

        self.only_root("Mode", "Mode")
        pairs = [(self.root / "src", self.root / "export")]
        for name, value in (("a", "One"), ("b", "Two"), ("gone", "One")):
            for side in pairs[0]:
                side.mkdir(exist_ok=True)
                if name != "gone" or side.name == "src":
                    (side / (name + ".xml")).write_text(f"<Form><Mode>{value}</Mode></Form>")
        counts, failed = coverage_variants.report(self.model, pairs, self.dst, complete=True)
        self.assertEqual(counts, {"written": 3})
        self.assertTrue(failed)
        with (self.dst / "variants.csv").open(encoding="utf-8-sig") as stream:
            rows = {r["value"]: r for r in csv.DictReader(stream, delimiter=";")}
        for value in ("", "One"):
            self.assertEqual(rows[value]["element_missing_count"], "1")
            self.assertIn("gone.xml Form", rows[value]["first_difference"])
        self.assertEqual(rows["Two"]["element_missing_count"], "0")
        self.assertIn("в других местах — 2.", (self.dst / "summary.md").read_text(encoding="utf-8"))

    def test_configuration_does_not_load_external_files(self):
        kinds = ("ExternalReport", "ExternalDataProcessor")
        self.model.kinds["MetaDataObject"] = [prop(k, k) for k in kinds]
        for kind in kinds:
            self.model.kinds[kind] = [prop("Name", "string")]
        source = '<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses">' + "".join(
            f'<{k} uuid="abc"><Properties><Name>A</Name></Properties></{k}>' for k in kinds)
        rows = self.complete_rows(source + "</MetaDataObject>", "")
        for kind in kinds:
            for key in [(kind, "Name", ""), ("MetaDataObject", kind, "")]:
                self.assertEqual(rows[key]["verdict"], "not checked")
                self.assertIn("EPF", rows[key]["reason"])
                self.assertEqual(rows[key]["lost_count"], "0")

    def test_full_model_follows_child_items_and_inherits_domains(self):
        import sample_forms
        from xgen import coverage_variants

        data = """<model xmlns="http://v8.1c.ru/8.1/xdto">
          <package targetNamespace="http://v8.1c.ru/8.3/xcf/logform">
            <valueType name="Scroll" memberTypes="{other}Mode {xs}boolean"/>
            <objectType name="ChildItems"><property name="Panel" type="lf:NewPanel"/></objectType>
            <objectType name="PredefinedChildItems"><property name="Menu" type="lf:Menu"/></objectType>
            <objectType name="NewPanel" base="lf:PredefinedChildItems">
              <property name="Direction" type="other:Direction" form="Attribute"/>
              <property name="Scroll" type="lf:Scroll"/>
            </objectType>
            <objectType name="Form"><property name="ChildItems" type="lf:ChildItems"/></objectType>
          </package></model>"""
        external = XDToModel({"Direction": ["Left", "Right"]}, {}, set(), [])
        with patch("sample_forms.platform.find"), patch.object(
                form_model, "_read_form_xdto", return_value=(None, data)), patch.object(
                XDToModel, "from_platform_bin", return_value=external):
            full = sample_forms.complete(self.model)
        keys, _, kinds, *_ = coverage_variants._catalog(full, {}, complete=True)
        self.assertEqual(kinds, {"Form", "NewPanel"})
        self.assertIn(("form", "Form", "ChildItems", ""), keys)
        self.assertIn(("form", "NewPanel", "Direction", "Left"), keys)
        self.assertIn(("form", "NewPanel", "Menu", ""), keys)
        self.assertEqual({key[-1] for key in keys if key[2] == "Scroll"},
                         {"", "true", "false", "One", "Two"})
        self.assertNotIn("Scroll", self.model.form_model["enums"])

    def test_root_bar_with_only_attributes_is_a_real_probe(self):
        from xgen import coverage_variants

        self.model.form_model["kinds"].append(dict(element="AutoCommandBar", properties=[
            dict(name="DisplayImportance", type="Mode")]))
        pairs = [(self.root / "src", self.root / "export")]
        xml = '<Form><AutoCommandBar name="" id="-1" DisplayImportance="One"/></Form>'
        self.pair(xml, xml)
        coverage_variants.report(self.model, pairs, self.dst, complete=True)
        with (self.dst / "variants.csv").open(encoding="utf-8-sig") as stream:
            row, = (r for r in csv.DictReader(stream, delimiter=";")
                    if r["type"] == "AutoCommandBar" and r["value"] == "One")
        self.assertEqual(row["verdict"], "written")

    def test_timeout_requires_source_and_keeps_a_measured_result(self):
        import sample_forms
        from xgen import coverage_variants

        self.model.form_model["predefined_children"] = ["Menu", "Tooltip", "Other"]
        self.model.form_model["root_properties"].extend(
            dict(name=n, type=n) for n in self.model.form_model["predefined_children"])
        relative = "predefined/src/Catalogs/A/Forms/F/Ext/Form.xml"
        path = self.root / relative
        path.parent.mkdir(parents=True)
        path.write_text("<Form><Menu/><Tooltip/></Form>")
        stalled = sample_forms.residual_sources(self.root, self.model)
        pairs = [(self.root / "src", self.root / "export")]
        self.pair("<Form><Menu>ok</Menu></Form>", "<Form><Menu>ok</Menu></Form>")
        coverage_variants.report(self.model, pairs, self.dst, complete=True, timed_out=stalled)
        with (self.dst / "variants.csv").open(encoding="utf-8-sig") as stream:
            rows = {r["property"]: r for r in csv.DictReader(stream, delimiter=";") if r["area"] == "form"}
        self.assertEqual(rows["Menu"]["verdict"], "written")
        self.assertEqual(rows["Tooltip"]["verdict"], "timeout")
        self.assertEqual(rows["Tooltip"]["place"], relative)
        self.assertEqual(rows["Other"]["verdict"], "not in the source")

        coverage_variants.report(self.model, pairs, self.dst, complete=True, skipped=stalled)
        with (self.dst / "variants.csv").open(encoding="utf-8-sig") as stream:
            rows = {r["property"]: r for r in csv.DictReader(stream, delimiter=";") if r["area"] == "form"}
        self.assertEqual(rows["Menu"]["verdict"], "written")
        self.assertEqual(rows["Tooltip"]["verdict"], "skipped")
        self.assertEqual(rows["Other"]["verdict"], "not in the source")

    def test_full_sample_counts_attributes_children_and_external_bytes(self):
        from xgen import coverage_variants

        self.model.form_model["root_properties"].extend([
            dict(name="ChildItems", type="ChildItems"), dict(name="version", type="string")])
        self.model.form_model["enums"]["TableFieldEditMode"].append("Enter")
        self.model.kinds["MetaDataObject"] = [prop("Configuration", "Configuration")]
        form_xml = '<Form version="2.20"><EditMode>Enter</EditMode><ChildItems/></Form>'
        pairs = [(self.root / "src", self.root / "export")]
        for side, body in (("src", "A"), ("export", "B")):
            folder = self.root / side
            (folder / "Ext").mkdir(parents=True)
            (folder / "Configuration.xml").write_text(config("One"))
            (folder / "Ext/Help.xml").write_text(f"<Help>{body}</Help>")
            (folder / "Form.xml").write_text(form_xml)
        coverage_variants.report(self.model, pairs, self.dst, complete=True)
        with (self.dst / "variants.csv").open(encoding="utf-8-sig") as stream:
            rows = {(r["type"], r["property"], r["value"]): r["verdict"]
                    for r in csv.DictReader(stream, delimiter=";")}
        self.assertEqual(rows["Configuration", "Help", ""], "changed")
        self.assertEqual(rows["MetaDataObject", "Configuration", ""], "written")
        self.assertEqual(rows["Form", "ChildItems", ""], "empty only")
        self.assertEqual(rows["Form", "version", ""], "written")
        self.assertEqual(rows["Form", "EditMode", "Enter"], "written")
        self.assertEqual(rows["Attribute", "ObjectBelonging", "One"], "not in the source")
        self.assertEqual(rows["CommonModule", "Client", ""], "not in the source")

    def test_external_companions_are_compared_by_name_and_content(self):
        for name in ("Template", "Form"):
            self.model.kinds["Configuration"].append(prop(name, "ExternalProperty"))
        for expected, pages in (("written", {"ru": "R", "en": "E"}),
                                ("changed", {"en": "E"}),
                                ("changed", {"en": "E", "ru": "X"}),
                                ("changed", {"en": "E", "uk": "R"})):
            with self.subTest(pages=pages):
                for side, languages in (("src", {"en": "E", "ru": "R"}), ("export", pages)):
                    ext = self.root / side / "sample/Ext"
                    for name in ("Help", "Template", "Form"):
                        (ext / name).mkdir(parents=True)
                        (ext / (name + ".xml")).write_text("<Body/>")
                    for lang, text in languages.items():
                        (ext / "Help" / (lang + ".html")).write_text(text)
                    (ext / "Template/ru.html").write_text(side)
                    if side == "src":
                        (ext / "Form/Module.bsl").write_text("test")
                rows = self.complete_rows(config("One"), config("One"))
                self.assertEqual(rows["Configuration", "Help", ""]["verdict"], expected)
                for name in ("Template", "Form"):
                    self.assertEqual(rows["Configuration", name, ""]["verdict"], "changed")

    def test_template_formats_are_compared_together_and_separately(self):
        self.model.kinds["Configuration"].append(prop("Template", "ExternalProperty"))
        for suffix in ("bin", "txt", "mxl"):
            for expected in ("written", "changed", "lost"):
                with self.subTest(suffix=suffix, expected=expected):
                    for side in ("src", "export"):
                        ext = self.root / side / "sample/Ext"
                        ext.mkdir(parents=True)
                        if expected == "changed":
                            (ext / "Template.xml").write_text("<Body/>")
                        if side == "src" or expected != "lost":
                            data = side.encode() if expected == "changed" else b"same"
                            (ext / ("Template." + suffix)).write_bytes(data)
                    rows = self.complete_rows(config("One"), config("One"))
                    self.assertEqual(rows["Configuration", "Template", ""]["verdict"], expected)

    def test_external_companions_follow_registry_without_main_file(self):
        from xgen.bodies import files
        from xgen.variant_xml import _external

        (self.root / "Ext").mkdir()
        (self.root / "Ext/extra.txt").write_bytes(b"body")
        props = {"Rights": []}
        patterns = files.settings()["external"]["companions"]["patterns"]
        with patch.dict(patterns, {"Ext/Rights.xml": "Ext/*.txt"}):
            _external(self.root, ["Rights"], props)
        self.assertEqual([p.get("path") for p in props["Rights"]], ["Ext/extra.txt"])

    def test_external_paths_are_sorted_unique_and_keep_partial_pictures(self):
        from xgen.variant_xml import _external

        paths = ["Ext/Template.bin", "Ext/Template.txt", "Ext/Template.xml",
                 "Ext/Template/en.html", "Ext/Template/ru.html"]
        for path in reversed(paths + ["Ext/Picture.xml"]):
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).write_bytes(b"body")
        props = {"Template": [], "Picture": []}
        _external(self.root, ["Template", "Picture", "Template"], props)
        self.assertEqual([p.get("path") for p in props["Template"]], paths)
        self.assertEqual([p.get("path") for p in props["Picture"]], ["Ext/Picture.xml"])

    def test_repeated_values_keep_the_full_sequence_for_comparison(self):
        def field(*values):
            tags = "".join(f"<Visible>{value}</Visible>" for value in values)
            return form('<InputField name="A">' + tags + '</InputField>')

        repeated = field("false", "false", "false")
        self.pair(repeated, repeated)
        self.pair(repeated, field("false"))
        mixed = field("true", "false")
        self.pair(mixed, mixed)
        rows = self.count()
        row = rows["form", "InputField", "Visible", "false"]
        self.assertEqual(row["verdict"], "written")
        self.assertEqual(row["changed_count"], "1")
        self.assertEqual(rows["form", "InputField", "Visible", "true"]["verdict"], "not in the source")

    def test_exclusions_keep_values_and_separate_form_areas(self):
        self.pair('<MetaDataObject><Form uuid="a"><Properties><Title/></Properties></Form>'
                  '</MetaDataObject>', '<Form><Title/></Form>')
        rows = self.count("--strict", code=1)
        self.assertEqual(rows["md", "Form", "Title", ""]["verdict"], "lost")
        self.assertEqual(rows["form", "Form", "Title", ""]["verdict"], "not in the source")
        self.assertNotIn(("md", "CommonModule", "Client", ""), rows)
        self.assertIn(("md", "CommonModule", "Client", "false"), rows)
        self.assertFalse({"uuid", "Help", "ObjectBelonging", "DisplayImportance"}
                         & {k[2] for k in rows})
        summary = (self.dst / "summary.md").read_text(encoding="utf-8")
        self.assertIn("ExternalProperty) | 1", summary)
        self.assertIn("| Configuration | 1 | 2 |", summary)
        self.assertIn("Служебные виды | 1 | 2 |", summary)
        self.assertIn("Только для расширений | 1 | 2 |", summary)
        self.assertIn("платформа не выгружает | 1 | 2 |", summary)
        self.assertIn("без простого представления значения | 1", summary)
        self.assertIn("не принимает (профиль форм) | 0 | 1", summary)
        self.assertNotIn(("form", "Form", "EditMode", "Enter"), rows)

    def test_configuration_pairs_and_nested_uuid(self):
        child = '<Attribute uuid="a"><Properties><Flag>true</Flag></Properties></Attribute>'
        self.pair(config("One", child), config("Two", child.replace('"a"', '"b"')))
        self.pair(config("Two"), config("Two"))
        rows = self.count()
        self.assertEqual(rows["md", "Attribute", "Flag", "true"]["verdict"], "lost")
        self.assertEqual(rows["md", "Configuration", "Mode", ""]["verdict"], "written")
        first = rows["md", "Configuration", "Mode", "One"]
        self.assertEqual(first["verdict"], "changed")
        self.assertIn("Two", first["reason"])
        self.assertEqual(rows["md", "Configuration", "Mode", "Two"]["place"], "2/sample.xml")

    def test_default_needs_same_element_and_later_control(self):
        self.pair(form('<InputField name="X" id="1"><Visible>true</Visible></InputField>'),
                  form('<InputField name="X" id="2"/>'))
        key = ("form", "InputField", "Visible", "true")
        self.assertEqual(self.count()[key]["verdict"], "lost")
        control = form('<UsualGroup name="G"><Group>Vertical</Group><ChildItems>'
                       '<InputField name="Y"><Visible>false</Visible></InputField>'
                       '</ChildItems></UsualGroup>')
        self.pair(control, control)
        self.assertEqual(self.count()[key]["verdict"], "lost")
        bare = form('<InputField name="Z"/>')
        self.pair(bare, form('<InputField name="other"/>'))
        self.pair(bare, form('<InputField name="Z"><Visible>true</Visible></InputField>'))
        self.assertEqual(self.count()[key]["verdict"], "lost")
        self.pair(bare, bare)
        rows = self.count()
        self.assertEqual(rows[key]["verdict"], "default")
        self.assertIn("false", rows[key]["reason"])
        self.assertIn("5/sample.xml", rows[key]["reason"])
        self.assertEqual(rows["form", "UsualGroup", "Group", "Vertical"]["verdict"], "written")

    def test_inferred_enum_default_is_not_a_declaration(self):
        self.pair(form('<UsualGroup name="x"><Mode>B</Mode></UsualGroup>'),
                  form('<UsualGroup name="x"/>'))
        controls = form('<UsualGroup name="a"><Mode>A</Mode></UsualGroup>'
                        '<UsualGroup name="c"><Mode>C</Mode></UsualGroup>')
        self.pair(controls, controls)
        key = ("form", "UsualGroup", "Mode", "B")
        self.assertEqual(self.count()[key]["verdict"], "omitted, default not in the model")
        bare = form('<UsualGroup name="d"/>')
        self.pair(bare, bare)
        self.assertEqual(self.count()[key]["verdict"], "omitted, default not in the model")
        self.assertIn("UsualGroup.Mode = B", (self.dst / "summary.md").read_text(encoding="utf-8"))

    def test_missing_element_or_file_cannot_establish_default(self):
        source = form('<InputField name="X"><Visible>true</Visible></InputField>')
        self.pair(source, form('<InputField name="Y"><Visible>true</Visible></InputField>'))
        self.pair(source, None)
        control = form('<InputField name="X"><Visible>false</Visible></InputField>')
        self.pair(control, control)
        rows = self.count()
        self.assertEqual(rows["form", "InputField", "Visible", "true"]["verdict"], "lost")

    def test_strict_lost_only_and_later_written_example(self):
        self.model.kinds = {"Configuration": [prop("Mode", "Mode")]}
        self.model.form_model.update(kinds=[], root_properties=[])
        self.pair(config("One"), None)
        self.pair(config("Two"), config("Two"))
        key = ("md", "Configuration", "Mode", "One")
        self.assertEqual(self.count("--strict", code=1)[key]["verdict"], "lost")
        self.pair(config("One"), config("One"), "objects/one.xml")
        self.pair(config("One"), config("Two"))
        rows = self.count("--strict", code=1)
        for value in ("One", ""):
            row = rows["md", "Configuration", "Mode", value]
            self.assertEqual(row["verdict"], "written")
            self.assertEqual((row["lost_count"], row["changed_count"]), ("1", "1"))
            self.assertIn("1/sample.xml Configuration.abc", row["first_difference"])
        self.assertEqual(rows[key]["place"], "3/objects/one.xml")
        summary = (self.dst / "summary.md").read_text(encoding="utf-8")
        self.assertIn("written с потерями или заменами в других местах — 2", summary)

    def test_ambiguous_omissions_require_declared_default_and_control(self):
        def group(name, group, mode):
            return (f'<UsualGroup name="{name}"><Mode>{mode}</Mode>'
                    f'<Group>{group}</Group></UsualGroup>')
        control = group("x", "Horizontal", "C") + '<UsualGroup name="bare"/>'
        self.pair(form(group("a", "Vertical", "A") + group("b", "Auto", "B") + control),
                  form(control + '<UsualGroup name="b"/><UsualGroup name="a"/>'))
        rows = self.count()
        self.assertEqual(rows["form", "UsualGroup", "Group", "Vertical"]["verdict"], "default")
        self.assertEqual(rows["form", "UsualGroup", "Group", "Auto"]["verdict"], "lost")
        self.assertEqual(rows["form", "UsualGroup", "Mode", "A"]["verdict"],
                         "omitted, default not in the model")
        self.pair(form(group("b", "Auto", "B")), form(group("b", "Auto", "B")))
        row = self.count()["form", "UsualGroup", "Mode", "B"]
        self.assertEqual((row["verdict"], row["undeclared_count"]), ("written", "1"))

    def test_strict_refusals_and_incomplete_input(self):
        self.model.kinds = {"Configuration": [prop("Mode", "Mode")]}
        self.model.form_model.update(kinds=[], root_properties=[])
        self.pair(config("One"), config("Two"))
        self.count("--strict", code=1)
        path = self.dst / "refused.csv"
        header = "area;type;property;value;message\n"
        path.write_text(header + 'md;Configuration;Mode;Two;"Ошибка; 1"\n', encoding="utf-8")
        rows = self.count("--strict", "--refusals", str(path), code=1)
        refused = rows["md", "Configuration", "Mode", "Two"]
        self.assertEqual((refused["verdict"], refused["reason"]), ("refused", "Ошибка; 1"))
        path.write_text(header + "md;Configuration;Mode;Three;Ошибка", encoding="utf-8")
        self.count("--refusals", str(path), code=2)

    def test_strict_refusal_cannot_hide_unknown_change(self):
        self.model.kinds = {"Configuration": [prop("Mode", "string")]}
        self.model.form_model.update(kinds=[], root_properties=[])
        path = self.root / "refused.csv"
        path.write_text("area;type;property;value;message\nmd;Configuration;Mode;;Ошибка\n",
                        encoding="utf-8")
        self.pair(config("One"), config("").replace("<Mode></Mode>", ""))
        self.count("--strict", "--refusals", str(path))
        self.pair(config(""), config("Two"))
        rows = self.count("--strict", "--refusals", str(path), code=1)
        row = rows["md", "Configuration", "Mode", ""]
        self.assertEqual((row["verdict"], row["changed_count"]), ("refused", "1"))

    def test_invalid_xml_and_missing_model_are_errors(self):
        self.pair(config("One"), "<MetaDataObject>")
        self.count(code=2)
        self.model.form_model = None
        self.count(code=2)
        self.assertFalse(self.dst.exists())

    def test_pair_requires_full_value_at_same_identity(self):
        def catalog(content):
            return ('<MetaDataObject><Catalog uuid="a"><Properties>' + content +
                    '</Properties></Catalog></MetaDataObject>')
        cases = {
            "Comment": ("abc", ""),
            "CodeLength": ("7", "9"),
            "DefaultObjectForm": ("Form.One", ""),
            "Type": ('<Item a="1"/>', '<Item a="2"/>'),
            "List": ("<A/><B/>", "<B/><A/>"),
            "Text": (" val ", "val"),
            "Mixed": ("a<X/> b", "a<X/>b"),
            "Ref": ('<Item xmlns="urn:a"/>', '<Item xmlns="urn:b"/>'),
            "Visibility": ("<Common>true</Common><Role/>", "<Common>true</Common>"),
        }
        self.model.kinds["Catalog"] = [prop(name, "string") for name in cases]

        def xml(i):
            return catalog("".join(f"<{k}>{v[i]}</{k}>" for k, v in cases.items()))
        self.pair(xml(0), xml(1))
        rows = self.count()
        for name in cases:
            with self.subTest(name=name):
                self.assertEqual(rows["md", "Catalog", name, ""]["verdict"], "changed")
        self.assertIn("9", rows["md", "Catalog", "CodeLength", ""]["reason"])

    def test_omitted_empty_metadata_is_neither_lost_nor_proven(self):
        self.model.kinds = {"Configuration": [prop("Comment", "string")]}
        self.model.form_model.update(kinds=[], root_properties=[])
        key = ("md", "Configuration", "Comment", "")
        blank = config("").replace("<Mode></Mode>", "<Comment/>")
        omitted = blank.replace("<Comment/>", "")
        self.pair(blank, omitted)
        row = self.count("--strict", code=1)[key]
        self.assertEqual((row["verdict"], row["proven"], row["lost_count"]), ("empty only", "", "0"))
        filled = blank.replace("<Comment/>", "<Comment>A</Comment>")
        self.pair(filled, filled)
        row = self.count("--strict")[key]
        self.assertEqual((row["verdict"], row["proven"]), ("written", "nonempty"))
        self.pair(filled, omitted)
        self.pair(blank, None)
        self.assertEqual(self.count("--strict", code=1)[key]["lost_count"], "2")

    def test_pair_evidence_and_xml_whitespace(self):
        self.model.kinds = {}
        self.model.form_model.update(kinds=[], root_properties=[{"name": "Title", "type": "string"}])
        key = ("form", "Form", "Title", "")
        self.pair("<Form><Title/></Form>", "<Form><Title></Title></Form>")
        self.pair("<Form><Title/></Form>", None)
        row = self.count("--strict", code=1)[key]
        self.assertEqual((row["verdict"], row["proven"]), ("empty only", "empty"))
        self.pair("<Form><Title>abc</Title></Form>", "<Form/>")
        row = self.count("--strict", code=1)[key]
        self.assertEqual((row["verdict"], row["proven"]), ("lost", "empty"))
        self.pair('<Form><Title a="1" b="2">\n <X>ab\r\nc</X>\n</Title></Form>',
                  '<Form><Title b="2" a="1"><X>ab\nc</X></Title></Form>')
        row = self.count("--strict", code=1)[key]
        self.assertEqual((row["verdict"], row["proven"], row["place"]),
                         ("written", "empty,nonempty", "4/sample.xml"))

    def test_inherited_xml_space(self):
        self.pair('<Form xml:space="preserve"><Title> <X/></Title></Form>',
                  '<Form xml:space="preserve"><Title><X/></Title></Form>')
        key = ("form", "Form", "Title", "")
        self.assertEqual(self.count()[key]["verdict"], "changed")

    def test_attributes_and_repeated_properties(self):
        key = ("form", "Form", "Title", "")
        self.pair('<Form><Title a="1"/><Title/></Form>', '<Form><Title/><Title/></Form>')
        self.assertEqual(self.count()[key]["verdict"], "changed")
        self.pair('<Form><Title a="1"/></Form>', '<Form><Title a="1"/></Form>')
        row = self.count()[key]
        self.assertEqual((row["place"], row["proven"]), ("2/sample.xml", "nonempty"))

    def test_declared_default_vetoes_single_omission(self):
        for kind, name, lost, kept in (("InputField", "Visible", "false", "true"),
                                       ("UsualGroup", "Representation", "Line", "StrongSeparation")):
            def item(value):
                return f'<{kind} name="x"><{name}>{value}</{name}></{kind}>'
            control = item(kept) + f'<{kind} name="base"/>'
            self.pair(form(item(lost)), form(f'<{kind} name="x"/>'))
            self.pair(form(control), form(control))
            self.assertEqual(self.count()["form", kind, name, lost]["verdict"], "lost")

    def test_tooltip_does_not_prove_decoration(self):
        xml = form('<InputField name="X"><ExtendedTooltip name="Tip"><Title>T</Title>'
                   '</ExtendedTooltip></InputField>')
        self.pair(xml, xml)
        row = self.count()["form", "LabelDecoration", "Title", ""]
        self.assertEqual(row["verdict"], "not in the source")

    def test_refusal_cannot_hide_written_or_cross_builds(self):
        path = self.root / "refusals.csv"
        header = "area;type;property;value;message;platform_version\n"
        path.write_text(header + "md;Configuration;Mode;One;Ошибка;8.3.27.2214\n"
                        "md;Configuration;Mode;Two;Ошибка;8.3.27.1\n", encoding="utf-8")
        self.pair(config("One"), config("One"))
        rows = self.count("--refusals", str(path))
        row = rows["md", "Configuration", "Mode", "One"]
        self.assertEqual(row["verdict"], "written")
        self.assertEqual(row["platform_version"], "8.3.27.2214")
        self.assertEqual(rows["md", "Configuration", "Mode", "Two"]["verdict"],
                         "not in the source")

    def test_metadata_default_from_xdto(self):
        xml = b"""<package xmlns="http://v8.1c.ru/8.1/xdto">
          <package targetNamespace="http://v8.1c.ru/8.3/MDClasses">
            <objectType name="ConfigurationProperties">
              <property name="Mode" type="xs:boolean" default="true"/>
            </objectType>
          </package>
        </package>"""
        self.model.kinds = XDToModel.from_documents([("sample", xml)]).kinds
        blank = config("").replace("<Mode></Mode>", "")
        self.pair(config("false"), blank)
        self.pair(blank, blank)
        self.pair(config("true"), config("true"))
        self.assertEqual(self.count()["md", "Configuration", "Mode", "false"]["verdict"], "lost")
        self.pair(config("true"), blank)
        self.pair(config("false"), config("false"))
        row = self.count()["md", "Configuration", "Mode", "true"]
        self.assertEqual((row["verdict"], row["lost_count"]), ("written", "1"))

    def only_root(self, name, typ="string"):
        self.model.kinds = {}
        self.model.form_model.update(kinds=[], root_properties=[{"name": name, "type": typ}])

    def test_strict_only_allows_exact_build_and_replacement(self):
        self.only_root("Mode", "Mode")
        rule = {"kinds": ["Form"], "property": "Mode", "values": {"One": "Two"}}
        observations = [{"platform_version": "8.3.27.2214", "changed": [rule]}]
        first, second = "<Form><Mode>One</Mode></Form>", "<Form><Mode>Two</Mode></Form>"
        self.pair(first, second)
        self.pair(second, second)
        key = ("form", "Form", "Mode", "One")
        with patch.dict(form_model.profile()["cases"], export_observations=observations):
            row = self.count("--strict")[key]
            self.assertEqual((row["verdict"], row["known_changes"]), ("changed", "1"))
            self.model.form_model["platform_version"] = "8.3.27.1"
            self.assertEqual(self.count("--strict", code=1)[key]["known_changes"], "0")
            self.model.form_model["platform_version"] = "8.3.27.2214"
            self.pair(first, first)
            self.pair(first, "<Form><Mode/></Form>")
            row = self.count("--strict", code=1)[key]
            self.assertEqual((row["verdict"], row["known_changes"], row["changed_count"]),
                             ("written", "1", "2"))
            self.assertIn("4/sample.xml", row["first_difference"])

    def test_strict_rejects_known_replacement_that_drops_a_repeated_tag(self):
        self.only_root("Mode", "Mode")
        rule = {"kinds": ["Form"], "property": "Mode", "values": {"One": "Two"}}
        observations = [{"platform_version": "8.3.27.2214", "changed": [rule]}]
        second = "<Form><Mode>Two</Mode></Form>"
        self.pair("<Form><Mode>One</Mode><Mode>One</Mode></Form>", second)
        self.pair(second, second)
        with patch.dict(form_model.profile()["cases"], export_observations=observations):
            row = self.count("--strict", code=1)["form", "Form", "Mode", "One"]
        self.assertEqual((row["verdict"], row["known_changes"]), ("changed", "0"))

    def test_strict_single_property_and_missing_model_default(self):
        self.only_root("Mode", "Mode")
        first, second = "<Form><Mode>One</Mode></Form>", "<Form><Mode>Two</Mode></Form>"
        self.pair(first, "<Form/>")
        self.pair(second, second)
        self.pair("<Form/>", "<Form/>")
        row = self.count("--strict", code=1)["form", "Form", "Mode", "One"]
        self.assertEqual(row["verdict"], "omitted, default not in the model")

    def test_missing_metadata_property_even_with_controls(self):
        blank = config("").replace("<Mode></Mode>", "")
        self.pair(config("One"), blank)
        self.pair(blank, blank)
        self.pair(config("Two"), config("Two"))
        rows = self.count()
        self.assertEqual(rows["md", "Configuration", "Mode", "One"]["verdict"], "lost")
        self.assertEqual(rows["md", "Configuration", "Mode", ""]["lost_count"], "1")

    def test_empty_shells(self):
        self.only_root("Title")
        for title in ('<Title xsi:nil="true"/>', '<Title xsi:type="xs:string"/>',
                      '<Title formatted="false"/>', '<Title><v8:Type/></Title>',
                      '<Title><v8:item><v8:lang>ru</v8:lang><v8:content/></v8:item></Title>',
                      '<Title>  \n </Title>'):
            xml = ('<Form xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                   'xmlns:v8="http://v8.1c.ru/8.1/data/core">' + title + '</Form>')
            self.pair(xml, xml)
        self.pair("<Form><Title> </Title></Form>", "<Form><Title/></Form>")
        row = self.count("--strict", code=1)["form", "Form", "Title", ""]
        self.assertEqual((row["verdict"], row["proven"], row["changed_count"]),
                         ("empty only", "empty", "0"))

    def test_qname_scope_and_prefix_in_text_and_attribute(self):
        def xml(prefix, uri):
            return ('<Form xmlns:v8="http://v8.1c.ru/8.1/data/core" '
                    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:a="urn:base">'
                    f'<Title xmlns:{prefix}="{uri}"><v8:Type>{prefix}:X</v8:Type>'
                    f'<v8:TypeSet>{prefix}:Y</v8:TypeSet></Title>'
                    f'<Mode xmlns:{prefix}="{uri}" xsi:type="{prefix}:Mode">One</Mode>'
                    '<Ref><v8:Type>a:Z</v8:Type></Ref></Form>')
        self.model.form_model["root_properties"] += [
            {"name": "Mode", "type": "Mode"}, {"name": "Ref", "type": "string"}]
        self.pair(xml("a", "urn:one"), xml("b", "urn:one"))
        self.pair(xml("a", "urn:one"), xml("a", "urn:two"))
        rows = self.count()
        for name, value in (("Title", ""), ("Mode", "One")):
            row = rows["form", "Form", name, value]
            self.assertEqual((row["verdict"], row["changed_count"]), ("written", "1"))
            self.assertIn("2/sample.xml", row["first_difference"])
        self.assertEqual(rows["form", "Form", "Ref", ""]["changed_count"], "0")

    def test_languages_can_move_but_not_disappear(self):
        self.only_root("Title")
        def xml(*languages):
            items = "".join(f"<v8:item><v8:lang>{v}</v8:lang><v8:content>{v}</v8:content>"
                            "</v8:item>" for v in languages)
            return f'<Form xmlns:v8="http://v8.1c.ru/8.1/data/core"><Title>{items}</Title></Form>'
        self.pair(xml("en", "ru"), xml("ru", "en"))
        self.count("--strict")
        self.pair(xml("en", "ru"), xml("ru"))
        row = self.count("--strict", code=1)["form", "Form", "Title", ""]
        self.assertEqual((row["verdict"], row["changed_count"]), ("written", "1"))

    def test_boolean_spellings_only_for_booleans(self):
        self.only_root("Flag", "boolean")
        self.pair("<Form><Flag>1</Flag></Form>", "<Form><Flag>true</Flag></Form>")
        self.pair("<Form><Flag>false</Flag></Form>", "<Form><Flag>0</Flag></Form>")
        rows = self.count("--strict")
        for value in ("true", "false", ""):
            self.assertEqual(rows["form", "Form", "Flag", value]["verdict"], "written")
        self.only_root("Flag")
        self.assertEqual(self.count("--strict", code=1)["form", "Form", "Flag", ""]["verdict"],
                         "changed")

    def test_empty_automatic_bar_is_not_an_anonymous_case(self):
        self.model.form_model["kinds"].append({
            "element": "AutoCommandBar", "properties": [{"name": "Title", "type": "string"}]})
        bar = '<AutoCommandBar name="" id="-1"/>'
        xml = "<Form>" + bar + "<Title>A</Title></Form>"
        self.pair(xml, xml)
        rows = self.count()
        self.assertEqual(rows["form", "Form", "Title", ""]["verdict"], "written")
        self.assertEqual(rows["form", "AutoCommandBar", "Title", ""]["verdict"],
                         "not in the source")
        panel = '<AutoCommandBar name="" id="-1"><Title>B</Title></AutoCommandBar>'
        filled = xml.replace(bar, panel)
        self.pair(filled, filled)
        key = ("form", "AutoCommandBar", "Title", "")
        self.assertEqual(self.count()[key]["verdict"], "written")
        self.pair(filled, xml)
        self.assertEqual(self.count()[key]["lost_count"], "1")
        group = '<UsualGroup name="G">' + panel + '</UsualGroup>'
        self.pair(form(group + panel), form(group.replace(">B<", ">C<") + panel))
        self.assertEqual(self.count()[key]["changed_count"], "1")
        duplicate = filled.replace("</Form>", panel + "</Form>")
        self.pair(duplicate, duplicate)
        self.count(code=2)

    def test_moved_form_element_and_anonymous_metadata(self):
        field = '<InputField name="x"><Visible>false</Visible></InputField>'
        group = '<UsualGroup name="G"><ChildItems>' + field + '</ChildItems></UsualGroup>'
        self.pair(form(group), form(group.replace('"G"', '"H"')))
        row = self.count()["form", "InputField", "Visible", "false"]
        self.assertEqual(row["verdict"], "lost")
        self.assertIn("UsualGroup.G", row["reason"])
        self.assertIn("UsualGroup.H", row["reason"])
        anonymous = config("One").replace('uuid="abc"', '')
        self.pair(anonymous, anonymous)
        self.count(code=2)
