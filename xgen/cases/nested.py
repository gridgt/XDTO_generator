"""Второй уровень детей: реквизиты табличной части.

Вариант — родитель с одной ТЧ и одним реквизитом; меняется ровно одно
свойство реквизита (`TabularSection.<тч>.Attribute.<свойство>`). Путь правки —
`[{"tag": "TabularSection"}, {"tag": "Attribute"}]`.
"""

from __future__ import annotations

import re

from .. import children, generate, identity, languages, paths, values
from ..render import det_uuid, template_set
from . import variants

TS_NAME = "TabularSection_1"
ATTR_NAME = "Attribute_1"
TEMPLATE_NAME = "ОсновнаяСхемаКомпоновкиДанных"


def _present(text: str, prop, key: str | None = None) -> bool:
    if re.search(r"<(?:xr:)?%s\b" % re.escape(prop.name), text):
        return True
    name = key or values.camel(prop.name)
    pattern = r"\{\{\{?\s*\w+\.%s\s*\}\}\}?" % re.escape(name)
    return re.search(pattern, text) is not None


def tabular_attribute_specs(model, parent_kind: str, rules: dict,
                            limit: int | None = None) -> list[dict]:
    """По варианту на каждое значение свойства реквизита ТЧ."""
    try:
        name = generate.child_template(parent_kind, "TabularSectionAttribute")
    except generate.GenerateError:
        return []
    text = template_set(paths.TEMPLATES).partials[name]
    cap = (int(limit) if limit is not None
           else (None if values.all_values()
                 else int(rules.get("maxValuesPerProperty") or 6)))
    result = []
    for prop in values.testable(model, "Attribute", rules):
        if not _present(text, prop):
            continue
        # Связи выбора адресуют поле самого родителя: имя подставит рендер.
        objects = ([{"kind": parent_kind, "name": values.OWNER_TOKEN,
                     "path": "TabularSection.%s.Attribute.%s"
                             % (TS_NAME, ATTR_NAME)}]
                   if prop.name in ("ChoiceParameterLinks", "LinkByType")
                   else None)
        domain = variants._domain(model, "Attribute", ATTR_NAME, prop, rules,
                                  objects=objects)
        if cap is not None:
            domain = domain[:cap]
        for raw in domain:
            style_type = None
            value = raw
            if isinstance(raw, tuple):
                style_type, value = raw
            described = values.describe(value)
            property_name = "TabularSection.%s.Attribute.%s" % (TS_NAME,
                                                               prop.name)
            case = identity.variant(parent_kind, property_name, described,
                                    role="child")
            result.append({
                "kind": parent_kind,
                "name": case["name"],
                "uuid": case["uuid"],
                "marker": case["marker"],
                "property": property_name,
                "value": value,
                "type": style_type,
                "overrides": [{
                    "owner": [{"tag": "TabularSection", "name": TS_NAME},
                              {"tag": "Attribute", "name": ATTR_NAME}],
                    "property": prop.name,
                    "value": value,
                }],
                "synonym": {"kind": parent_kind, "property": property_name,
                            "value": described, "role": "child"},
            })
    return result


def _synonym(name: str) -> list[dict]:
    return languages.items(name)


SERVICE_KEYS = {
    ("Method", "HTTPMethod"): "httpMethod",
    ("Operation", "XDTOReturningValueType"): "returningValueType",
    ("Parameter", "XDTOValueType"): "valueType",
}


def _service_key(kind: str, prop) -> str:
    return SERVICE_KEYS.get((kind, prop.name), values.camel(prop.name))


def _service_child(kind: str, name: str) -> dict:
    if kind == "Method":
        return {"uuid": det_uuid("Method", name), "name": name,
                "synonym": _synonym(name), "httpMethod": "GET",
                "handler": name}
    if kind == "Parameter":
        return {"uuid": det_uuid("Parameter", name), "name": name,
                "synonym": _synonym(name), "valueType": "xs:string",
                "nillable": "false", "transferDirection": "In"}
    raise ValueError("нет каркаса сервисного ребёнка: %s" % kind)


def _service_parent(kind: str, name: str, child_kind: str,
                    child: dict) -> dict:
    if kind == "URLTemplate":
        return {"uuid": det_uuid("URLTemplate", name), "name": name,
                "synonym": _synonym(name), "template": "/matrix",
                child_kind.lower() + "s": [child]}
    if kind == "Operation":
        return {"uuid": det_uuid("Operation", name), "name": name,
                "synonym": _synonym(name), "returningValueType": "xs:string",
                "nillable": "false", "transactioned": "false",
                "procedureName": name, "dataLockControlMode": "Managed",
                "parameters": [child]}
    raise ValueError("нет каркаса сервисного родителя: %s" % kind)


def nested_chain_specs(model, kind: str, rules: dict,
                       limit: int | None = None) -> list[dict]:
    """Все свойства цепочек из `nestedChains`: родитель и его ребёнок."""
    chains = (rules.get("nestedChains") or {}).get(kind) or []
    cap = (int(limit) if limit is not None
           else (None if values.all_values()
                 else int(rules.get("maxValuesPerProperty") or 6)))
    result = []
    for chain in chains:
        parent_kind, child_kind = chain["parent"], chain["child"]
        parent_name = parent_kind + "_1"
        child_name = child_kind + "_1"
        try:
            parent_template = template_set(paths.TEMPLATES).partials[
                generate.child_template(kind, parent_kind)]
            child_template = template_set(paths.TEMPLATES).partials[
                generate.child_template(parent_kind, child_kind)]
        except generate.GenerateError:
            continue
        targets = (
            (parent_kind, parent_template, parent_name,
             [{"tag": parent_kind, "name": parent_name}],
             parent_kind),
            (child_kind, child_template, child_name,
             [{"tag": parent_kind, "name": parent_name},
              {"tag": child_kind, "name": child_name}],
             "%s.%s" % (parent_kind, child_kind)),
        )
        for target_kind, template, target_name, owner, prefix in targets:
            for prop in values.testable(model, target_kind, rules):
                key = _service_key(target_kind, prop)
                if not _present(template, prop, key):
                    continue
                domain = variants._domain(model, target_kind, target_name,
                                          prop, rules)
                if not domain:
                    continue
                prop_cap = (cap if cap is None or limit is not None
                            else int((rules.get("maxValuesByProperty") or {})
                                     .get(prop.name) or cap))
                if prop_cap is not None:
                    domain = domain[:prop_cap]
                for raw in domain:
                    style_type = None
                    value = raw
                    if isinstance(raw, tuple):
                        style_type, value = raw
                    described = values.describe(value)
                    property_name = "%s.%s" % (prefix, prop.name)
                    case = identity.variant(kind, property_name, described,
                                            role="child")
                    result.append({
                        "kind": kind, "name": case["name"],
                        "uuid": case["uuid"], "marker": case["marker"],
                        "property": property_name, "value": value,
                        "type": style_type,
                        "overrides": [{"owner": owner,
                                       "property": prop.name,
                                       "value": value}],
                        "synonym": {"kind": kind, "property": property_name,
                                    "value": described, "role": "child"},
                    })
    return result


def nested_chain_render(parent_kind: str, parent_name: str, spec: dict,
                        rules: dict | None = None) -> str:
    """Родитель с одной цепочкой; правка — по пути владельцев."""
    rules = rules or variants.load_rules()
    chains = (rules.get("nestedChains") or {}).get(parent_kind) or []
    if not chains:
        return ""
    chain = chains[0]
    child_kind = chain["child"]
    child = _service_child(child_kind, child_kind + "_1")
    parent = _service_parent(chain["parent"], chain["parent"] + "_1",
                             child_kind, child)
    if rules.get("platformCases"):
        for kind, data in ((chain["parent"], parent), (child_kind, child)):
            original = data["uuid"]
            data["uuid"] = det_uuid(kind, parent_name, data["name"])
            spec.setdefault("child_uuids", {})[original] = data["uuid"]
    text = generate.render_object(parent_kind, parent_name,
                                  children={chain["key"]: [parent]})
    for override in spec.get("overrides") or []:
        text = values.write_in_child(text, override["owner"],
                                     override["property"], override["value"])
    return text.replace(values.OWNER_TOKEN, parent_name)


def self_path_specs(model, kind: str, rules: dict) -> list[dict]:
    """Ссылка на собственный макет (`selfPaths`): схема СКД отчёта."""
    if kind not in ("Report", "ExternalReport"):
        return []
    result = []
    empty = identity.variant(kind, "MainDataCompositionSchema", "empty")
    result.append({
        "kind": kind, "name": empty["name"], "uuid": empty["uuid"],
        "marker": empty["marker"], "property": "MainDataCompositionSchema",
        "value": {"attrs": {}, "inner": ""},
        "synonym": {"kind": kind, "property": "MainDataCompositionSchema",
                    "value": "empty", "role": "child"},
    })
    case = identity.variant(kind, "MainDataCompositionSchema",
                            "self:Template")
    value = "%s.%s.Template.%s" % (kind, case["name"], TEMPLATE_NAME)
    result.append({
        "kind": kind, "name": case["name"], "uuid": case["uuid"],
        "marker": case["marker"], "property": "MainDataCompositionSchema",
        "value": values.text(value), "self_template": True,
        "overrides": [{"property": "MainDataCompositionSchema",
                       "value": values.text(value)}],
        "synonym": {"kind": kind, "property": "MainDataCompositionSchema",
                    "value": "self:Template", "role": "child"},
    })
    return result


def self_path_render(parent_kind: str, parent_name: str, spec: dict):
    """(текст, файлы): отчёт с собственной схемой СКД и её телом."""
    if not spec.get("self_template"):
        text = generate.render_object(parent_kind, parent_name)
        return text, {}
    template = children.child_data("Template", TEMPLATE_NAME, parent_kind,
                                   parent_name)
    template["templateType"] = "DataCompositionSchema"
    text = generate.render_object(parent_kind, parent_name,
                                  children={"templates": [template]})
    for override in spec.get("overrides") or []:
        text = values.write_in_properties(text, override["property"],
                                          override["value"])
    metadata = generate.render_child(parent_kind, "Template", template)
    body = (paths.BODIES / "dcs_template.xml").read_text(encoding="utf-8-sig")
    files = {
        "Templates/%s.xml" % TEMPLATE_NAME: metadata,
        "Templates/%s/Ext/Template.xml" % TEMPLATE_NAME: body,
    }
    return text, files


def render(parent_kind: str, parent_name: str, spec: dict,
           rules: dict | None = None) -> str:
    """Родитель с ТЧ и одним реквизитом; правки — по пути владельцев."""
    section = children.child_data("TabularSection", TS_NAME, parent_kind,
                                  parent_name)
    attribute = children.child_data("Attribute", ATTR_NAME, TS_NAME,
                                    parent_name)
    section["attributes"] = [attribute]
    mapping = {"tabularSections": [section]}
    for key, entries in variants._minimal_children(
            parent_kind, parent_name, rules or variants.load_rules()).items():
        mapping.setdefault(key, entries)
    text = generate.render_object(parent_kind, parent_name, children=mapping)
    for override in spec.get("overrides") or []:
        text = values.write_in_child(text, override["owner"],
                                     override["property"], override["value"])
    return text.replace(values.OWNER_TOKEN, parent_name)
