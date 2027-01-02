"""Малые наборы для корня, внешних тел, стандартных частей и расширений."""

import json
import re
import xml.etree.ElementTree as ET
from shutil import copyfile, copytree

from xgen import generate, textio, versioning
from xgen.bodies import ext_builders, files
from xgen.cases import bodies, configuration, helpers
from xgen.commands import combine
from xgen.render import det_uuid


def _copy_owner(src, source, pattern):
    path = min(source.glob(pattern))
    folder = src / path.relative_to(source).parts[0] / path.relative_to(source).parts[1]
    owner = folder.with_suffix("")
    original = source / owner.relative_to(src)
    owner.parent.mkdir(parents=True, exist_ok=True)
    copyfile(original.with_suffix(".xml"), owner.with_suffix(".xml"))
    if original.is_dir():
        copytree(original, owner)
    return owner


def _bodies(src, source, model):
    objects = []
    for kind, pattern in (
            ("ExternalDataSource", "ExternalDataSources/*/Cubes/*/DimensionTables/*.xml"),
            ("CalculationRegister", "CalculationRegisters/*/Recalculations/*.xml"),
            ("Catalog", "Catalogs/*/Forms/*.xml")):
        owner = _copy_owner(src, source, pattern)
        objects.append((kind, owner.name))
        if kind == "ExternalDataSource":
            table = min(source.glob("ExternalDataSources/*/Tables/*.xml"))
            if table.parents[1].name != owner.name:
                other = _copy_owner(src, source, "ExternalDataSources/*/Tables/*.xml")
                objects.append((kind, other.name))
        for path in sorted(owner.parent.glob("*/*/*.xml")) + sorted(owner.glob("Cubes/*/DimensionTables/*.xml")):
            child_kind = next(iter(ET.parse(path).getroot())).tag.split("}")[-1]
            for name in files.external_properties(model, child_kind):
                if name.endswith("Module") or name == "Help":
                    content = bodies.content(model, child_kind, path.stem, name, "filled")
                    configuration.write_root_files(path.with_suffix(""), content)
    _predefined(src, source, model, objects)
    kind = "AccumulationRegister"
    owner = _copy_owner(src, source, "AccumulationRegisters/AccumulationRegister_Base.xml")
    objects.append((kind, owner.name))
    configuration.write_root_files(owner, bodies.content(model, kind, owner.name, "AdditionalIndexes", "filled"))
    with_helpers(src, objects, model)
    for path in src.rglob("*.xml"):
        if "Ext" not in path.relative_to(src).parts:
            text = path.read_text(encoding="utf-8-sig")
            textio.write_xml(path, text.replace("<Properties>", "<Properties><ObjectBelonging>Native</ObjectBelonging>"))


def with_helpers(src, objects, model):
    """Добавить адресаты ссылок до импорта, в том числе для составных типов."""
    for spec in helpers.specs(objects):
        kind, name = spec["kind"], spec["name"]
        generate.build_object(kind, name, src, model=model, children=helpers.children(spec),
                              modules=spec.get("modules", False), help=False,
                              external=kind != "CommonForm", indexes=False,
                              xml_version=versioning.current(), config_name="Матрица")
        objects.append((kind, name))
    combine._configuration(src, objects, model, versioning.current())


def _predefined(src, source, model, objects):
    for kind in model.kinds:
        if "Predefined" not in files.external_properties(model, kind) or kind == "Catalog":
            continue
        owner = src / generate.collection_of(kind) / (kind + "_Base")
        owner.parent.mkdir(exist_ok=True)
        copyfile(source / owner.with_suffix(".xml").relative_to(src), owner.with_suffix(".xml"))
        spec = ext_builders.deep_spec("predefined_deep")[kind]
        item = {k: v for k, v in spec["items"][0].items()
                if k not in ("childItems", "accountingFlags", "extDimensionTypes")}
        if item.get("types"):
            length = ET.parse(owner.with_suffix(".xml")).findtext(".//{*}Type/{*}StringQualifiers/{*}Length")
            item["types"] = [dict(item["types"][0], stringLength=int(length))]
        body = ext_builders.build_predefined(kind, owner.name, spec=dict(spec, items=[item]))
        textio.write_xml(owner / "Ext/Predefined.xml", body)
        objects.append((kind, owner.name))


def _root(src, roots, model):
    doc = json.loads((roots / "_manifest.json").read_text(encoding="utf-8"))
    copytree(roots / doc["cases"][0]["name"], src)
    path = src / "Configuration.xml"
    text = path.read_text(encoding="utf-8-sig")
    text = text.replace("<DefaultConstantsForm/>",
                        "<DefaultConstantForm>CommonForm.ОбщаяФорма_UpdateDBCfg</DefaultConstantForm>")
    textio.write_xml(path, text)
    for name in files.external_properties(model, "Configuration"):
        state = "minimal" if "minimal" in bodies.states_for(name) else "filled"
        configuration.write_root_files(src, bodies.content(model, "Configuration", path.stem, name, state))


def _standard(src, model):
    objects = []
    for typ in ("StandardAttributeDescription", "StandardTabularSectionDescription"):
        tag = typ.removesuffix("Description")
        kind = "Catalog" if tag == "StandardAttribute" else "ChartOfAccounts"
        for prop in model.properties(typ):
            domain = ("true", "false") if prop.type_name == "boolean" else model.enum_values(prop.type_name)
            for value in domain:
                name = kind + "_" + prop.name + "_" + value
                text = generate.render_object(kind, name, model=model, xml_version=versioning.current())
                start = text.index("<xr:" + tag + " ")
                end = text.index("</xr:" + tag + ">", start)
                key = "xr:" + prop.name
                part = re.sub(f"<{key}>[^<]*</{key}>", f"<{key}>{value}</{key}>", text[start:end], count=1)
                textio.write_xml(src / generate.collection_of(kind) / (name + ".xml"),
                                 text[:start] + part + text[end:])
                objects.append((kind, name))
    combine._configuration(src, objects, model, versioning.current())


def _external(src, model):
    combine._configuration(src, [], model, versioning.current())
    for kind in ("ExternalReport", "ExternalDataProcessor"):
        states = model.enum_values("ActionOnExtensionCheckFailure") if any(
            p.name == "ActionOnConfigurationObjectMissing" for p in model.properties(kind)) else []
        for index, state in enumerate(states or ("", "")):
            name = kind + str(index)
            text = generate.render_object(kind, name, model=model, xml_version=versioning.current())
            belonging = model.enum_values("ObjectBelonging")[index % 2]
            text = text.replace("<Name>", f"<ObjectBelonging>{belonging}</ObjectBelonging>\n<Name>", 1)
            extra = "<ExtendedConfigurationObject>" + det_uuid(kind, name) + "</ExtendedConfigurationObject>"
            if state:
                extra += f"<ActionOnConfigurationObjectMissing>{state}</ActionOnConfigurationObjectMissing>"
            text = text.replace("<Comment/>", "<Comment>Пример</Comment>" + extra)
            folder = src / generate.collection_of(kind) / name
            textio.write_xml(folder.with_suffix(".xml"), text)
            files.build(model, kind, name, folder)


def build(root, source, roots, model):
    _root(root / "root/src", roots, model)
    _standard(root / "standard/src", model)
    _external(root / "external/src", model)
    _bodies(root / "bodies/src", source, model)


def native_examples(src, model):
    """Одно явное значение Native на вид, в том числе у встроенных детей."""
    remaining = {kind for kind, props in model.kinds.items() if any(
        p.name == "ObjectBelonging" for p in props)}
    pattern = re.compile(r'<(\w+) uuid="[^"]+">(?:\s*<InternalInfo(?:/>|>.*?</InternalInfo>))?\s*<Properties>', re.S)

    def insert(match):
        kind = match[1]
        if kind not in remaining:
            return match[0]
        remaining.remove(kind)
        return match[0] + "<ObjectBelonging>Native</ObjectBelonging>"

    for path in sorted(src.rglob("*.xml")):
        if "Ext" in path.relative_to(src).parts:
            continue
        text = path.read_text(encoding="utf-8-sig")
        changed = pattern.sub(insert, text)
        if changed != text:
            path.write_bytes(textio.encode_xml(changed))
