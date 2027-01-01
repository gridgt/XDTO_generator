"""Формы: модель из XDTO платформы, кейсы по свойствам элементов."""

import unittest
import xml.etree.ElementTree as ET

from xgen import form_model
from xgen.cases import form_fields
from xgen.model import platform


def _platform_837():
    try:
        return platform.find("8.3.7.1993")
    except platform.PlatformError:
        return None


class CatalogModel:
    def properties(self, kind):
        from xgen.model.xdto import Property

        if kind == "Catalog":
            return [Property("Hierarchical", "boolean", "d4p1",
                             False, False, None, 1)]
        return []

    def enum_values(self, name):
        return []


class FormVariantModel(CatalogModel):
    def properties(self, kind):
        from xgen.model.xdto import Property

        rows = super().properties(kind)
        if kind == "Catalog":
            rows.append(Property("DefaultObjectForm", "MDObjectRef", "cfg",
                                 False, False, None, 1))
        return rows


class Model(unittest.TestCase):
    def test_kinds_from_platform_model(self):
        self.assertGreaterEqual(len(form_model.kinds()), 30)
        self.assertIn("InputField", form_model.kinds())
        self.assertIn("Table", form_model.kinds())

    @unittest.skipUnless(platform.candidates(), "платформа 1С не установлена")
    def test_dynamic_platform_form_model_has_enums(self):
        from xgen.model import xdto

        binary = platform.find()
        model = xdto.XDToModel.from_platform_bin(binary)
        self.assertIsNotNone(model.form_model)
        self.assertIn("CheckBoxType", model.form_model["enums"])
        kinds = {item["element"]: item for item in model.form_model["kinds"]}
        self.assertIn("Table", kinds)
        self.assertIn("RowActionsShowType",
                      {prop["name"] for prop in kinds["Table"]["properties"]})

    def test_properties_have_defaults_and_types(self):
        props = form_model.properties("InputField")
        visible = next(item for item in props if item["name"] == "Visible")
        self.assertEqual(visible["form"], "boolean")
        self.assertEqual(visible["default"], "true")


class Version221(unittest.TestCase):
    def test_platform_normalised_values_are_skipped(self):
        from xgen import versioning

        with versioning.use("2.21"):
            self.assertTrue(form_fields._skipped_value(
                "Table", "RowActionsShowType", "ShowAlways"))
            self.assertFalse(form_fields._skipped_value(
                "Table", "RowActionsShowType", "DontShow"))
            self.assertTrue(form_fields._skipped_value(
                "InputField", "QuickChoice", "auto"))
            self.assertTrue(form_fields._skipped_value(
                "ViewStatusAddition", "HorizontalLocation", "Auto"))
            self.assertFalse(form_fields._skipped_value(
                "CommandBar", "HorizontalLocation", "Auto"))
            self.assertTrue(form_fields._skipped_value(
                "UsualGroup", "ControlRepresentation", "Picture"))
        with versioning.use("2.20"):
            self.assertFalse(form_fields._skipped_value(
                "Table", "RowActionsShowType", "ShowAlways"))
            self.assertFalse(form_fields._skipped_value(
                "UsualGroup", "ControlRepresentation", "Picture"))
        with versioning.use("2.5"):
            self.assertTrue(form_fields._skipped_value(
                "Table", "RefreshRequest", "PullFromTop"))
        with versioning.use("2.6"):
            self.assertFalse(form_fields._skipped_value(
                "Table", "RefreshRequest", "PullFromTop"))
        with versioning.use("2.1"):
            self.assertTrue(form_fields._skipped_value(
                "FormattedDocumentField", "AutoMaxHeight", "false"))
        with versioning.use("2.2"):
            self.assertFalse(form_fields._skipped_value(
                "FormattedDocumentField", "AutoMaxHeight", "false"))
        with versioning.use("2.3"):
            self.assertTrue(form_fields._skipped_value(
                "Table", "HeightControlVariant", "UseHeightInFormRows"))
        with versioning.use("2.4"):
            self.assertFalse(form_fields._skipped_value(
                "Table", "HeightControlVariant", "UseHeightInFormRows"))

    def test_usual_group_picture_excluded_before_marker(self):
        from xgen import versioning

        def values():
            return [item["value"]["described"]
                    for item in form_fields.specs("UsualGroup")
                    if item.get("property") == "ControlRepresentation"]

        with versioning.use("2.21"):
            self.assertNotIn("Picture", values())
        with versioning.use("2.20"):
            self.assertIn("Picture", values())


class Profile(unittest.TestCase):
    def test_export_observations(self):
        import csv
        from xgen import paths

        probe = form_model.profile()["cases"]["export_observations"][0]
        rows = [(kind, item["property"], value, "changed", result)
                for item in probe["changed"] for kind in item["kinds"]
                for value, result in item["values"].items()]
        rows.extend((item["kind"], item["property"], item["value"], "dropped", "")
                    for item in probe["dropped"])
        with (paths.DATA / probe["sample"]).open(encoding="utf-8") as stream:
            self.assertCountEqual(rows, [
                (r["type"], r["property"], r["value"], r["verdict"], r["returned"])
                for r in csv.DictReader(stream, delimiter=";")])

    def test_rules_come_from_data_with_provenance(self):
        document = form_model.profile()
        self.assertTrue(document.get("source"))
        self.assertTrue(document.get("provenance"))
        base = form_model._ignored_props(document["model"], [])
        extra = form_model._ignored_props(
            document["model"], ["SelectedItemsActionsPanel"])
        self.assertIn("DisplayImportance", base["*"])
        self.assertIn("Representation", extra["UsualGroup"])
        serialization = document["serialization"]
        self.assertTrue(serialization.get("property_rules"))
        self.assertTrue(serialization.get("order"))
        self.assertIn("PDFDocumentField",
                      document["model"].get("kinds_since", {}))

    def test_required_kinds_depend_on_platform_version(self):
        import copy

        doc = copy.deepcopy(form_model.document())
        doc["kinds"] = [item for item in doc["kinds"]
                        if item["element"] != "PDFDocumentField"]
        form_model.require_complete(dict(doc, platform_version="8.3.7.1993"))
        form_model.require_complete(dict(doc, platform_version="8.3.20.1590"))
        with self.assertRaises(form_model.FormModelError):
            form_model.require_complete(dict(doc,
                                             platform_version="8.3.21.1622"))
        with self.assertRaises(form_model.FormModelError):
            form_model.require_complete(dict(doc,
                                             platform_version="8.3.27.2170"))
        with self.assertRaises(form_model.FormModelError):
            form_model.require_complete(doc)

    def test_incomplete_platform_form_model_fails_closed(self):
        from pathlib import Path
        from unittest import mock

        ns = "http://v8.1c.ru/8.1/xdto"
        logform = "http://v8.1c.ru/8.3/xcf/logform"
        payloads = (
            ('<package xmlns="%s"/>' % ns).encode("utf-8"),
            ('<package xmlns="%s"><package targetNamespace="%s">'
             '<objectType name="LabelField"><property name="Width" '
             'type="xs:decimal"/></objectType></package></package>'
             % (ns, logform)).encode("utf-8"),
        )
        for payload in payloads:
            with mock.patch.object(
                    form_model, "_read_form_xdto",
                    return_value=(Path("mngbase_root.res"), payload)):
                with self.assertRaises(form_model.FormModelError):
                    form_model.from_platform_bin("bin")

    def test_specs_reject_incomplete_active_model(self):
        from xgen import versioning

        class Partial:
            form_model = {"kinds": [
                {"element": "LabelField", "properties": []}]}

        class Incomplete:
            form_model = None
            form_model_state = "incomplete"
            form_model_error = "неполная модель: нет вида Table"

        with versioning.use_model(Partial()):
            with self.assertRaises(form_model.FormModelError):
                form_fields.specs()
        with versioning.use_model(Incomplete()):
            with self.assertRaises(form_model.FormModelError) as caught:
                form_fields.specs()
        self.assertIn("Table", str(caught.exception))


class Platform837(unittest.TestCase):
    @unittest.skipUnless(_platform_837(), "платформа 8.3.7.1993 не установлена")
    def test_logform_resource_loads_for_version(self):
        from xgen import versioning
        from xgen.model import xdto

        model = xdto.XDToModel.from_platform_bin(_platform_837())
        self.assertEqual(model.form_model_state, "platform")
        self.assertIsNone(model.form_model_error)
        kinds = {item["element"] for item in model.form_model["kinds"]}
        self.assertNotIn("PDFDocumentField", kinds)
        self.assertIn("Table", kinds)
        with versioning.use_model(model):
            form_model.require_complete()
            self.assertTrue(form_fields.specs("Button"))


class Cases(unittest.TestCase):
    def test_full_root_domains_and_owners(self):
        from unittest import mock
        from xgen import values, versioning

        owners = {"AutoTime": "Document", "UsePostingMode": "Document",
                  "AutoShowState": "Report",
                  "ViewModeApplicationOnSetReportResult": "Report",
                  "ChildrenAlign": "Catalog"}
        with versioning.use("2.20"), values.use_all_values(True), \
                mock.patch.object(form_model, "kinds", return_value=()):
            cases = list(form_fields.owned_specs("Catalog", None, True))
            for prop in form_model.root_properties():
                name = prop["name"]
                if name not in owners:
                    continue
                actual = []
                for owner, case in cases:
                    if case["element_kind"] != "Form" or case["property"] != name:
                        continue
                    self.assertEqual(owner, owners[name])
                    xml = ET.fromstring(form_fields.render(owner, "Тест", case))
                    actual.append(xml.findtext("{*}" + name))
                self.assertEqual(actual, form_model.enums()[prop["type"]])
            limited = form_fields.root_specs("Document", 2, True)
            self.assertEqual(sum(c["property"] == "AutoTime" for c in limited), 2)
        regular = form_fields.root_specs("Document", include_default=True)
        self.assertNotIn("CurrentOrFirst", [
            c["value"]["described"] for c in regular if c["property"] == "AutoTime"])

    def test_explicit_empty_picture_and_defaults(self):
        from xgen import values, versioning

        with versioning.use("2.20"), values.use_all_values(True):
            cases = form_fields.specs("InputField", include_default=True)
            picture = next(c for c in cases if c["property"] == "MultipleValuesPicture")
            self.assertIn("<MultipleValuesPicture/>",
                          form_fields.render("Catalog", "Тест", picture))
            pictures = [ET.fromstring(form_fields.render("Catalog", "Тест", c))
                        for c in cases if c["property"] == "MultipleValuesPicture"]
            self.assertEqual({p.findtext(".//{*}MultipleValuesPicture/{*}Ref")
                              for p in pictures},
                             {None, "StdPicture.AddListItem", "StdPicture.Refresh"})
            default = next(c for c in cases if c["property"] == "Visible"
                           and c["same_as_default"])
            self.assertIn("<Visible>true</Visible>",
                          form_fields.render("Catalog", "Тест", default))
            self.assertFalse(any(c["same_as_default"]
                                 for c in form_fields.specs("InputField")))

    def test_unsupported_include_default(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from unittest import mock
        from xgen import cli

        for command, flags in (("pair", []), ("matrix", ["--kind", "Configuration"]),
                               ("matrix", ["--no-forms"]), ("combine", ["--no-forms"])):
            with self.subTest(command=command, flags=flags), redirect_stderr(StringIO()) as err, \
                    mock.patch("xgen.commands.gen.pair", return_value=0), \
                    mock.patch("xgen.commands.gen.matrix", return_value=0), \
                    mock.patch("xgen.commands.gen.combine_mode", return_value=0):
                self.assertEqual(cli.main(["gen", command, "--include-default", *flags]), 2)
                self.assertIn("--include-default", err.getvalue())

    def test_matrix_and_combine_limits(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock
        from xgen import cli
        from xgen.model import xdto

        for command in ("matrix", "combine"):
            for flags, expected in (([], 2), (["--all-values"], None),
                                    (["--all-values", "--form-limit", "1"], 1)):
                with self.subTest(command=command, flags=flags), \
                        tempfile.TemporaryDirectory() as tmp, \
                        mock.patch.object(xdto.XDToModel, "from_source",
                                          return_value=CatalogModel()), \
                        mock.patch.object(form_fields, "owned_specs",
                                          return_value=[]) as cases, \
                        mock.patch("builtins.print"):
                    self.assertEqual(cli.main([
                        "gen", command, "--kind", "Catalog", "--dst", tmp,
                        "--include-default", *flags]), 0)
                    cases.assert_called_once_with("Catalog", expected, True)
                    manifest = Path(tmp) / "_manifest.json"
                    self.assertEqual(json.loads(manifest.read_text(
                        encoding="utf-8"))["form_limit"], expected)

    def test_cli_form_limits(self):
        from unittest import mock
        from xgen import cli, values
        from xgen.cases import form_elements

        for command, module in (("form-fields", form_fields),
                                ("form-elements", form_elements)):
            with mock.patch.object(module, "specs", return_value=[]) as specs, \
                    mock.patch("builtins.print"):
                self.assertEqual(cli.main([
                    "gen", command, "--kind", "Catalog", "--limit", "1",
                    "--all-values", "--form-limit", "3", "--include-default"]), 0)
                self.assertEqual(specs.call_args.kwargs["limit"], 3)
                self.assertTrue(specs.call_args.kwargs["include_default"])
            self.assertFalse(values.all_values())

    def test_thousands_of_cases(self):
        counts = form_fields.count()
        self.assertGreaterEqual(counts["kinds"], 30)
        self.assertGreater(counts["cases"], 2000)
        self.assertIn("Form", counts["by_kind"])
        self.assertGreater(counts["by_kind"]["Form"], 40)

    def test_form_root_properties_render_and_scope_by_owner(self):
        from xgen import versioning

        cat_specs = form_fields.specs("Form", owner_kind="Catalog")
        cat_props = {item["property"] for item in cat_specs}
        self.assertIn("WindowOpeningMode", cat_props)
        self.assertIn("UseForFoldersAndItems", cat_props)
        self.assertNotIn("AutoTime", cat_props)
        self.assertNotIn("ReportFormType", cat_props)

        doc_props = {item["property"]
                     for item in form_fields.specs("Form", owner_kind="Document")}
        self.assertIn("AutoTime", doc_props)
        self.assertIn("UsePostingMode", doc_props)
        self.assertNotIn("UseForFoldersAndItems", doc_props)

        rep_props = {item["property"]
                     for item in form_fields.specs("Form", owner_kind="Report")}
        self.assertIn("ReportFormType", rep_props)
        self.assertNotIn("AutoTime", rep_props)

        width_case = next(item for item in cat_specs
                          if item["property"] == "Width")
        xml = form_fields.render("Catalog", "Catalog_1", width_case)
        root = ET.fromstring(xml.encode("utf-8"))
        self.assertTrue(root.tag.endswith("Form"))
        self.assertLess(xml.index("<Width>"),
                        xml.index("<UseForFoldersAndItems>"))
        self.assertNotIn("<ChildItems>", xml)

        with versioning.use("2.21"):
            self.assertTrue(form_fields._skipped_value(
                "Form", "WindowOpeningMode", "Independent"))
            self.assertTrue(form_fields._skipped_value(
                "Form", "Group", "Auto"))
        with versioning.use("2.20"):
            self.assertTrue(form_fields._skipped_value(
                "Form", "ChildrenAlign", "TitlesLeftDataLeft"))
            self.assertFalse(form_fields._skipped_value(
                "Form", "WindowOpeningMode", "Independent"))

    def test_color_font_and_picture_properties_render_well_formed(self):
        items = form_fields.specs("InputField")
        by_type = {item.get("property_type"): item
                   for item in items if item.get("property_type") in (
                       "color", "font", "picture")}
        self.assertEqual(set(by_type), {"color", "font", "picture"})
        for ptype, case in by_type.items():
            with self.subTest(property_type=ptype):
                text = form_fields.render("Catalog", "Catalog_1", case)
                root = ET.fromstring(text.encode("utf-8"))
                self.assertTrue(root.tag.endswith("Form"))
                self.assertIn("<%s" % case["property"], text)
        font_xml = form_fields.render("Catalog", "Catalog_1", by_type["font"])
        self.assertIn('kind="', font_xml)
        pic_xml = form_fields.render("Catalog", "Catalog_1", by_type["picture"])
        self.assertIn("<xr:Ref>StdPicture.", pic_xml)

    def test_color_picture_version_rules_and_button_order(self):
        from xgen import versioning

        with versioning.use("2.20"):
            self.assertTrue(form_fields._skipped_value(
                "InputField", "MultipleValuesPicture", "StdPicture.AddListItem"))
        with versioning.use("2.21"):
            self.assertFalse(form_fields._skipped_value(
                "InputField", "MultipleValuesPicture", "StdPicture.AddListItem"))
            self.assertFalse(form_fields._skipped_value(
                "PictureField", "PictureColor", "web:AliceBlue"))
            pf = next(item for item in form_fields.specs("PictureField")
                      if item.get("property") == "TextColor")
            rendered = form_fields.render("Catalog", "Catalog_1", pf)
            self.assertIn("<TextColor>", rendered)
            self.assertIn("<PictureColor>", rendered)
        with versioning.use("2.22"):
            self.assertTrue(form_fields._skipped_value(
                "PictureField", "PictureColor", "web:AliceBlue"))
            self.assertTrue(form_fields._skipped_value(
                "PictureDecoration", "PictureColor", "web:AliceBlue"))
            pf = next(item for item in form_fields.specs("PictureField")
                      if item.get("property") == "TextColor")
            rendered = form_fields.render("Catalog", "Catalog_1", pf)
            self.assertIn("<TextColor>", rendered)
            self.assertNotIn("<PictureColor>", rendered)
        btn = next(item for item in form_fields.specs("Button")
                   if item.get("property") == "TextColor")
        btn_xml = form_fields.render("Catalog", "Catalog_1", btn)
        self.assertLess(btn_xml.index("<DataPath>"),
                        btn_xml.index("<TextColor>"))

    def test_cli_form_fields_uses_selected_xml_version(self):
        import contextlib
        import io
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest import mock

        from xgen import versioning
        from xgen.commands import gen

        def run_cli(version):
            real_specs = form_fields.specs
            real_render = form_fields.render
            seen = []

            def specs(element=None, limit=None, owner_kind="Catalog"):
                seen.append(versioning.current())
                return real_specs(element, limit, owner_kind=owner_kind)

            def render(kind, name, case):
                seen.append(versioning.current())
                return real_render(kind, name, case)

            with tempfile.TemporaryDirectory() as directory:
                args = SimpleNamespace(
                    what="form-fields", kind="Catalog",
                    element=["PictureField"], limit=4,
                    dst=Path(directory), xml_version=version,
                    edge_values=False)
                with mock.patch.object(form_fields, "specs",
                                       side_effect=specs), \
                        mock.patch.object(form_fields, "render",
                                          side_effect=render), \
                        contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    code = gen.run(args)
                self.assertEqual(code, 0)
                forms = [
                    path.read_text(encoding="utf-8-sig")
                    for path in Path(directory).rglob("Ext/Form.xml")]
            self.assertTrue(seen)
            self.assertEqual(set(seen), {version})
            return [text for text in forms if "<TextColor>" in text]

        old = run_cli("2.20")
        new = run_cli("2.21")
        self.assertTrue(old)
        self.assertTrue(new)
        self.assertTrue(all("<PictureColor>" not in text for text in old))
        self.assertTrue(all("<PictureColor>" in text for text in new))

    def test_form_root_cases_differ_from_base(self):
        from xgen import versioning

        for owner in ("Catalog", "Document", "Report"):
            with versioning.use("2.20"):
                specs = form_fields.specs("Form", owner_kind=owner)
                base = form_fields.render(owner, owner + "_1", specs[0])
                values = {(item["property"],
                           item["value"].get("described"))
                          for item in specs[1:]}
                self.assertNotIn(("Title", "empty"), values)
                for case in specs[1:]:
                    with self.subTest(owner=owner,
                                      property=case["property"],
                                      value=case["value"].get("described")):
                        self.assertNotEqual(
                            form_fields.render(owner, owner + "_1", case),
                            base)

    def test_structural_form_cases_render_and_respect_version(self):
        from xgen import versioning

        with versioning.use("2.20"):
            cmds_220 = form_fields.specs("FormCommand")
            self.assertFalse(any(c["property"] == "ActionPurpose"
                                 for c in cmds_220))
            all_struct = form_fields.structural_specs()
            self.assertGreaterEqual(len(all_struct), 10)
            for case in all_struct:
                with self.subTest(kind=case["element_kind"],
                                  val=case["value"]["described"]):
                    xml = form_fields.render("Catalog", "Catalog_1", case)
                    root = ET.fromstring(xml.encode("utf-8"))
                    self.assertTrue(root.tag.endswith("Form"))
                    if case["structural"]["section"] == "ChildItems":
                        self.assertIn("\n\t<ChildItems>", xml)
                    elif case["structural"]["section"] == "AutoCommandBar":
                        self.assertIn("\n\t\t<ChildItems>", xml)
                        self.assertNotIn("\n\t<ChildItems>", xml)
                    else:
                        self.assertNotIn("<ChildItems>", xml)
        with versioning.use("2.21"):
            cmds_221 = form_fields.specs("FormCommand")
            self.assertTrue(any(c["property"] == "ActionPurpose"
                                for c in cmds_221))

    def test_nested_containers_ca_and_element_events_render_and_version(self):
        from xgen import versioning

        kinds = ("FormTable", "FormPages", "FormUsualGroup",
                 "FormCommandBar", "FormConditionalAppearance",
                 "FormElementEvents")
        for version, expect_cb_type in (("2.20", True), ("2.21", False),
                                        ("2.22", False)):
            with versioning.use(version):
                for ek in kinds:
                    cases = form_fields.specs(ek)
                    self.assertTrue(cases, (version, ek))
                    for case in cases:
                        with self.subTest(version=version, kind=ek,
                                          prop=case["property"]):
                            xml = form_fields.render(
                                "Catalog", "Catalog_1", case)
                            root = ET.fromstring(xml.encode("utf-8"))
                            self.assertTrue(root.tag.endswith("Form"))
                            if ek == "FormTable":
                                self.assertIn("<RowFilter xsi:nil=\"true\"/>",
                                              xml)
                                self.assertEqual(
                                    "<CheckBoxType>Auto</CheckBoxType>" in xml,
                                    expect_cb_type)
                            if ek == "FormConditionalAppearance":
                                self.assertLess(
                                    xml.index("<Attributes>"),
                                    xml.index("<ConditionalAppearance>"))
                                self.assertLess(
                                    xml.index("</ConditionalAppearance>"),
                                    xml.index("</Attributes>"))
                                for param in ("ЦветФона", "ЦветТекста", "Шрифт"):
                                    self.assertIn(
                                        "<dcscor:parameter>%s</dcscor:parameter>"
                                        % param, xml)
                            if ek == "FormElementEvents":
                                self.assertIn("<Events>", xml)

    def test_path_properties_unlocked_and_skipped_with_provenance(self):
        from xgen import versioning

        prof = form_model.profile()
        self.assertIn("model_path_values", prof["provenance"])
        self.assertIn("model_skipped_path_properties", prof["provenance"])
        skipped = prof["model"]["skipped_path_properties"]
        self.assertEqual(skipped, {})

        with versioning.use("2.21"):
            cat_paths = [c for c in form_fields.specs(owner_kind="Catalog")
                         if c.get("property_type") == "path"]
            self.assertEqual(len(cat_paths), 49)
            for case in cat_paths:
                xml = form_fields.render("Catalog", "Catalog_1", case)
                ET.fromstring(xml.encode("utf-8"))
                self.assertEqual(xml.count("<%s>" % case["property"]), 1, case)
                self.assertLessEqual(xml.count("<DataPath>"), 1, case)
                if case["element_kind"] == "Table":
                    self.assertIn('<Attribute name="Таблица1"', xml)
                    self.assertIn('<RowFilter xsi:nil="true"/>', xml)
                elif case["property"].startswith("MultipleValue"):
                    self.assertIn('<Attribute name="СписокЗначений1"', xml)
                    self.assertIn('<DataPath>СписокЗначений1</DataPath>', xml)
                else:
                    self.assertIn('<Attribute name="РеквизитСтрока"', xml)

            cat_root_paths = {c["property"]
                              for c in form_fields.specs("Form", owner_kind="Catalog")
                              if c.get("property_type") == "path"}
            self.assertEqual(cat_root_paths, set())
            rep_paths = [c for c in form_fields.specs("Form", owner_kind="Report")
                         if c.get("property_type") == "path"]
            self.assertEqual({c["property"] for c in rep_paths},
                             {"ReportResult", "DetailsData", "VariantAppearance"})
            for case in rep_paths:
                xml = form_fields.render("Report", "Report_1", case)
                ET.fromstring(xml.encode("utf-8"))
                self.assertIn('<Attribute name="%s"' % case["value"]["text"], xml)

            rb_vis = next(c for c in form_fields.specs("RadioButtonField")
                          if c.get("property") == "Visible"
                          and c["value"]["described"] == "false")
            rb_xml = form_fields.render("Catalog", "Catalog_1", rb_vis)
            self.assertLess(rb_xml.index("<Visible>false</Visible>"),
                            rb_xml.index("<RadioButtonType>Auto</RadioButtonType>"))
        with versioning.use("2.20"):
            cb_vis = next(c for c in form_fields.specs("CheckBoxField")
                          if c.get("property") == "Visible"
                          and c["value"]["described"] == "false")
            cb_xml = form_fields.render("Catalog", "Catalog_1", cb_vis)
            self.assertLess(cb_xml.index("<Visible>false</Visible>"),
                            cb_xml.index("<CheckBoxType>Auto</CheckBoxType>"))

    def test_wave2_structural_cases_and_button_command_name(self):
        from xgen import versioning

        expected = {
            "FormDynamicList": ("<ManualQuery>true</ManualQuery>",
                                "<QueryText>", "<UseAlways>",
                                "<AutoRefresh>false</AutoRefresh>"),
            "FormAttribute": ("<View>", "<Edit>", "<FunctionalOptions>"),
            "FormCommand": ("<Use>", "<FunctionalOptions>"),
            "FormElementAccess": ("<UserVisible>",
                                  'name="Role.Роль_UpdateDBCfg"'),
            "FormChoiceList": ("<ChoiceList>",
                               'xsi:type="FormChoiceListDesTimeValue"'),
            "FormAutoCommandBar": ('<AutoCommandBar name="ФормаКоманднаяПанель"',
                                   "<CommandName>Form.Command.Команда1</CommandName>"),
            "FormMultipleValues": ("<MultipleValueDataPath>Таблица1.Значение",
                                   "<MultipleValuePictureDataPath>Таблица1.Картинка",
                                   "<MultipleValuePresentDataPath>Таблица1.Представление"),
        }
        for version in ("2.20", "2.21", "2.22"):
            with versioning.use(version):
                for ek, tokens in expected.items():
                    cases = form_fields.specs(ek)
                    matched = [
                        form_fields.render("Catalog", "Catalog_1", c)
                        for c in cases
                    ]
                    self.assertTrue(any(
                        all(tok in xml for tok in tokens)
                        for xml in matched), (version, ek, tokens))
                    for xml in matched:
                        ET.fromstring(xml.encode("utf-8"))

                btn_cases = [c for c in form_fields.specs("Button")
                             if c.get("property") == "CommandName"]
                self.assertEqual(len(btn_cases), 1)
                btn_xml = form_fields.render("Catalog", "Catalog_1", btn_cases[0])
                ET.fromstring(btn_xml.encode("utf-8"))
                self.assertEqual(btn_xml.count("<CommandName>"), 1)
                self.assertIn(
                    "<CommandName>Form.Command.Команда1</CommandName>", btn_xml)
                self.assertIn('\t\t<Command name="Команда1"', btn_xml)
                self.assertIn("\n\t</Commands>\n", btn_xml)
                self.assertEqual(form_model.SKIP_NAMES, set())

        # 100% testable check on static form model
        for k in form_model.kinds():
            for prop in form_model.properties(k):
                self.assertTrue(form_model.is_testable(prop, k),
                                (k, prop["name"]))

    def test_dynamic_list_scoped_to_catalog_owner(self):
        cat_cases = form_fields.specs("FormDynamicList", owner_kind="Catalog")
        doc_cases = form_fields.specs("FormDynamicList", owner_kind="Document")
        self.assertEqual(len(cat_cases), 1)
        self.assertEqual(doc_cases, [])
        all_doc = {c["element_kind"]
                   for c in form_fields.specs(owner_kind="Document", limit=1)}
        all_cat = {c["element_kind"]
                   for c in form_fields.specs(owner_kind="Catalog", limit=1)}
        self.assertIn("FormDynamicList", all_cat)
        self.assertNotIn("FormDynamicList", all_doc)

    def test_variant_changes_one_property(self):
        cases = form_fields.specs("InputField", limit=2)
        base, variant = cases[0], cases[1]
        self.assertIsNone(base["property"])
        self.assertIsNotNone(variant["property"])
        self.assertNotEqual(variant["marker"], base["marker"])

    def test_render_is_well_formed(self):
        case = next(item for item in form_fields.specs("InputField", limit=2)
                    if item["property"] == "Visible")
        text = form_fields.render("Catalog", "Catalog_1", case)
        root = ET.fromstring(text.encode("utf-8"))
        self.assertTrue(root.tag.endswith("Form"))
        self.assertIn("<Visible>", text)
        self.assertIn("Элемент1", text)
        lines = text.splitlines()
        self.assertTrue(any(
            line.startswith('\t\t<InputField name="Элемент1"')
            for line in lines))
        self.assertIn("\t</ChildItems>", lines)
        self.assertFalse(any(
            line.startswith('\t\t\t<InputField name="Элемент1"')
            for line in lines))

    def test_render_empty_form_without_child_items(self):
        case = next(item for item in form_fields.specs("InputField", limit=2)
                    if item["property"] == "Visible")
        text = form_fields.render("Catalog", "Catalog_1", case,
                                  form_kind="empty")
        root = ET.fromstring(text.encode("utf-8"))
        self.assertTrue(root.tag.endswith("Form"))
        self.assertIn("<ChildItems>", text)
        self.assertIn("<Visible>", text)
        lines = text.splitlines()
        self.assertIn("\t<ChildItems>", lines)
        self.assertIn("\t</ChildItems>", lines)
        self.assertTrue(any(
            line.startswith('\t\t<InputField name="Элемент1"')
            for line in lines))

    def test_combine_form_body_keeps_indentation(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from xgen.commands import combine

        case = next(item for item in form_fields.specs("InputField", limit=2)
                    if item["property"] == "Visible")
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(form_fields, "specs",
                                   return_value=[case]):
                combine.build(Path(directory), model=CatalogModel(),
                              kinds=["Catalog"], limit=1, form_limit=1)
            forms = sorted(Path(directory).glob(
                "Catalogs/*/Forms/Форма1/Ext/Form.xml"))
            self.assertTrue(forms)
            lines = forms[0].read_text(encoding="utf-8").splitlines()
        self.assertIn("\t</ChildItems>", lines)
        self.assertTrue(any(
            line.startswith('\t\t<') and 'name="Элемент1"' in line
            for line in lines))
        self.assertFalse(any(
            line.startswith('\t\t\t<') and 'name="Элемент1"' in line
            for line in lines))

    def test_combine_metadata_without_forms_for_incomplete_model(self):
        import tempfile
        from pathlib import Path
        from xgen import generate
        from xgen.commands import combine

        class Incomplete(CatalogModel):
            form_model = None
            form_model_state = "incomplete"
            form_model_error = "неполная модель: нет вида Table"

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            document = combine.build(
                root, model=Incomplete(), kinds=["Role"],
                limit=1, with_forms=False, bodies=False)
            self.assertEqual(document["forms"], 0)
            self.assertEqual(document["form_model_state"], "incomplete")
            files = [path for path in root.rglob("*") if path.is_file()]
            self.assertTrue(files)
            self.assertFalse(any("/Ext/" in path.as_posix()
                                 for path in files))
        self.assertTrue(generate.matrix(Incomplete(), "Role", "Cov",
                                        limit=1))

    def test_form_variant_blocks_incomplete_model_before_writes(self):
        import tempfile
        from pathlib import Path
        from xgen import form_model, generate
        from xgen.commands import combine

        class Incomplete(FormVariantModel):
            form_model = None
            form_model_state = "incomplete"
            form_model_error = "неполная модель: нет вида Table"

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(form_model.FormModelError):
                combine.build(
                    root, model=Incomplete(), kinds=["Catalog"],
                    limit=1, with_forms=False, bodies=False)
            self.assertEqual(list(root.rglob("*")), [])
        with self.assertRaises(form_model.FormModelError):
            generate.matrix(Incomplete(), "Catalog", "Cov", limit=1,
                            bodies=False)

    def test_build_object_bodies_block_incomplete_model_before_writes(self):
        import tempfile
        from pathlib import Path
        from xgen import form_model, generate
        from xgen.model.xdto import Property

        class BodyModel(CatalogModel):
            def properties(self, kind):
                rows = super().properties(kind)
                if kind == "Catalog":
                    rows.append(Property("ObjectModule", "ExternalProperty",
                                         "cfg", False, False, None, 1))
                return rows

        class Incomplete(BodyModel):
            form_model = None
            form_model_state = "incomplete"
            form_model_error = "неполная модель: нет вида Table"

        class IncompletePlain(CatalogModel):
            form_model = None
            form_model_state = "incomplete"
            form_model_error = "неполная модель: нет вида Table"

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(form_model.FormModelError):
                generate.build_object("Catalog", "Catalog_1", root,
                                      model=Incomplete(), external=True)
            with self.assertRaises(form_model.FormModelError):
                generate.build_object("Catalog", "Catalog_2", root,
                                      model=IncompletePlain(), external=True)
            self.assertEqual(list(root.rglob("*")), [])
            written = generate.build_object("Catalog", "Catalog_1", root,
                                            model=Incomplete())
            self.assertTrue(written)
            self.assertTrue((root / "Catalogs" / "Catalog_1.xml").is_file())
            self.assertFalse(
                (root / "Catalogs" / "Catalog_1" / "Ext").exists())


if __name__ == "__main__":
    unittest.main()
