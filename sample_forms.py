"""Полный список свойств формы и малые пробы вне обычной матрицы."""

import json
import xml.etree.ElementTree as ET
from copy import copy

from xgen import children, form_model, generate, identity, paths, textio, versioning
from xgen.cases import form_fields
from xgen.commands import combine
from xgen.model import platform
from xgen.model.xdto import XDToModel


def complete(model):
    """Отдельная модель образца. ChildItems задаёт типы, включая новые панели."""
    result = copy(model)
    build = model.form_model["platform_version"]
    binary = platform.find(build)
    _, data = form_model._read_form_xdto(binary)
    types, local, predefined = form_model._parse_form_xdto(ET.fromstring(data))
    external = XDToModel.from_platform_bin(binary, models=("dcscore_root", "moxel_root"))
    enums = {**external.enums, **model.enums, **local}
    for package in ET.fromstring(data).findall("{*}package"):
        if package.get("targetNamespace") != form_model._LOGFORM_NS:
            continue
        for typ in package.findall("{*}valueType[@memberTypes]"):
            names = [t.split("}")[-1] for t in typ.get("memberTypes").split()]
            domains = [("true", "false") if t == "boolean" else enums.get(t) for t in names]
            if all(domains):
                enums[typ.get("name")] = list(dict.fromkeys(v for d in domains for v in d))

    def properties(name):
        props = form_model._flatten_props(types, enums, name)
        known = {p["name"] for p in props}
        while name in types:
            info = types[name]
            for key, typ in info["attributes"].items():
                props.append(dict(name=key, type=typ, form="attribute"))
            for key, typ, default in info["props"]:
                if key not in known:
                    props.append(dict(name=key, type=typ, form="complex", default=default))
                    known.add(key)
            name = info["base"]
        return props

    kinds = dict.fromkeys(t for _, t, _ in types["ChildItems"]["props"])
    result.form_model = dict(model.form_model, enums=enums, excluded={}, ignored_count=0,
                             kinds=[dict(element=k, properties=properties(k)) for k in kinds],
                             root_properties=properties("Form"), predefined_children=predefined)
    return result


def additional(model, full):
    """Ключи, для которых нужна отдельная форма, включая значения из списка отказов."""
    old = {i["element"]: i["properties"] for i in model.form_model["kinds"]}
    old["Form"] = model.form_model["root_properties"]
    refused = {(r["type"], r["property"], r["value"])
               for r in versioning.sample_profile().get("variant_refusals", []) if r["area"] == "form"}
    for kind in (*form_model.kinds(), "Form"):
        props = form_model.root_properties() if kind == "Form" else form_model.properties(kind)
        existing = {p["name"] for p in old.get(kind, [])}
        for prop in props:
            name, typ = prop["name"], prop["type"]
            domain = ("true", "false") if typ == "boolean" else full.form_model["enums"].get(typ, ())
            for value in domain or ("",):
                key = (kind, name, value)
                if name in existing and key not in refused and (
                        not domain or value not in form_model.profile()["model"]["removed_enum_values"].get(typ, ())):
                    continue
                yield key, prop


def _structure(text, kind, name, prop):
    """Подставить дочерний узел, если его ещё нет в каркасе."""
    root = ET.fromstring(text)
    node = root if kind == "Form" else root.find("./{*}ChildItems/{*}" + kind)
    if node.find("{*}" + name) is not None:
        return text
    examples = json.loads((paths.DATA / "sample/structure.json").read_text(encoding="utf-8"))
    if name in examples["properties"]:
        child = examples["properties"][name]
    elif prop["type"] in examples:
        child = f'<{name}>{examples[prop["type"]]}</{name}>'
    elif name in form_model.predefined_children():
        child = f'<{name} name="Вложенный" id="90"/>'
    else:
        child = f'<{name}/>'
    start = text.index("<" + kind + " ")
    end = text.index(">", start)
    if text[end - 1] == "/":
        return text[:end - 1] + ">" + child + f"</{kind}>" + text[end + 1:]
    close = text.index(f"</{kind}>", end)
    return text[:close] + child + text[close:]


def render(owner, key, prop):
    kind, name, value = key
    case = dict(element_kind=kind, name="Элемент1")
    form = prop["form"]
    if form not in ("complex", "attribute"):
        item = dict(text=value) if value else form_model.domain(prop, None, kind)[-1]
        case.update(property=name, value=item, property_type=form)
    text = form_fields.render("Catalog", owner, case)
    if form == "attribute" and value:
        text = text.replace(f"<{kind} ", f'<{kind} {name}="{value}" ', 1)
    if form == "complex":
        text = _structure(text, kind, name, prop)
    return text


def write(src, cases, model):
    objects = []
    for key, prop in cases:
        kind, name, value = key
        marker = identity.variant("Form." + kind, name, value, role="probe")
        parent = "Catalog_" + marker["uuid"].replace("-", "")
        folder = src / "Catalogs" / parent
        form = "Форма1"
        textio.write_xml(folder.with_suffix(".xml"), generate.render_object(
            "Catalog", parent, children={"forms": [{"name": form}]}))
        data = children.child_data("Form", form, "Catalog", parent)
        textio.write_xml(folder / "Forms" / (form + ".xml"), generate.render_child("Catalog", "Form", data))
        textio.write_xml(folder / "Forms" / form / "Ext/Form.xml", render(parent, key, prop))
        objects.append(("Catalog", parent))
    combine._configuration(src, objects, model, versioning.current())


def predefined_sets(root, cases):
    """Профиль задаёт состав проб, результат каждой пробы даёт только импорт."""
    profile = versioning.sample_profile()
    panels = profile.get("panel_properties", ())
    separate = {(kind, name) for name, kinds in profile.get("separate_children", {}).items()
                for kind in kinds}
    groups = {}
    for case in cases:
        (kind, name, _), _prop = case
        folder = root
        if name in panels:
            folder = root / "panels"
        elif (kind, name) in separate:
            separate.remove((kind, name))
            folder = root / f"{kind}.{name}"
        groups.setdefault(folder, []).append(case)
    if separate:
        raise ValueError(f"Не найдены пары для отдельных проб: {sorted(separate)}")
    return groups


def stalled_pairs():
    groups = json.loads((paths.DATA / "sample/stalled.json").read_text(encoding="utf-8"))
    build = versioning.sample_profile()["platform_version"]
    return {("form", kind, name, "") for group in (groups["common"], groups.get(build, {}))
            for name, kinds in group.items() for kind in kinds}


def prepare(root, model, full):
    """Разделить успешные примеры и одиночные пробы отказов до импорта."""
    refused = {(r["type"], r["property"], r["value"]): n
               for n, r in enumerate(versioning.sample_profile().get("variant_refusals", []))
               if r["area"] == "form"}
    groups = {}
    with versioning.use_model(full):
        for key, prop in additional(model, full):
            if key in refused:
                write(root / "refused" / str(refused.pop(key)) / "src", [(key, prop)], full)
                continue
            group = prop["form"] if prop["form"] in ("complex", "attribute") else "simple"
            if key[1] in full.form_model["predefined_children"]:
                group = "predefined"
            groups.setdefault(group, []).append((key, prop))
        if refused:
            raise ValueError(f"Отказы вне модели форм: {list(refused)}")
        for name, cases in groups.items():
            if name == "predefined":
                batches = predefined_sets(root / name, cases)
                residual = {("form", *key) for key, _ in batches.get(root / name, [])}
                if residual != stalled_pairs():
                    raise ValueError(f"Изменился список пар для повторной проверки: {sorted(residual ^ stalled_pairs())}")
                for folder, batch in batches.items():
                    write(folder / "src", batch, full)
            else:
                write(root / "extra" / name / "src", cases, full)


def residual_sources(root, full):
    """Подтвердить наличие каждой пары в XML оставшейся группы."""
    from xgen import variant_xml

    result = {}
    kinds = {i["element"] for i in full.form_model["kinds"]}
    names = set(full.form_model["predefined_children"])
    for path in sorted((root / "predefined/src").glob("Catalogs/*/Forms/*/Ext/Form.xml")):
        for (area, kind, _), (props, _) in variant_xml._read(path, kinds, {}).items():
            for name in names.intersection(props):
                result[area, kind, name, ""] = path.relative_to(root).as_posix()
    return result
