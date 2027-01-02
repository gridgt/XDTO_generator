"""Варианты свойств элементов формы по модели XSD.

Один кейс — один элемент формы, у которого явно задано одно свойство.
Значение, равное `default` из XSD, не печатается платформой, поэтому такой
кейс не отличается от базового и по умолчанию пропускается.
"""

from __future__ import annotations

from xml.sax.saxutils import escape

from .. import form_model, identity, values, versioning
from ..bodies import forms


def _observations() -> dict:
    """В полном режиме повторяем пробы, где платформа заменила или потеряла значение."""
    if values.all_values():
        build = form_model.active_document().get("platform_version")
        for row in form_model.profile()["cases"].get("export_observations", ()):
            if row["xml_version"] == versioning.current() and (
                    not build or row["platform_version"] == build):
                return row
    return {}


def _skipped_value(kind: str, prop: str, value: str) -> bool:
    sample = versioning.sample_profile()
    if sample.get("probe_omissions"):
        return any((kind, prop, value) == (r["type"], r["property"], r["value"])
                   for r in sample.get("variant_refusals", ()) if r["area"] == "form")
    current = versioning.current()
    rules = form_model.profile().get("cases") or {}
    for item in rules.get("absent_values") or []:
        if not versioning.at_least(current, item.get("since")):
            continue
        if item.get("property") != prop:
            continue
        expected = str(item.get("value"))
        if expected not in ("*", value):
            continue
        if item.get("kind") in ("*", kind):
            return not any(
                kind in row["kinds"] and prop == row["property"]
                and value in row["values"]
                for row in _observations().get("changed", ()))
    for item in rules.get("absent_props_legacy") or []:
        if ((kind, prop) == (item.get("kind"), item.get("property"))
                and not versioning.at_least(current, item.get("since"))):
            return True
    return False


STRUCTURAL_KINDS = frozenset(
    item["element_kind"]
    for item in forms.settings().get("structural_cases") or ())


def structural_specs(element: str | None = None,
                     owner_kind: str | None = None) -> list[dict]:
    """Структурные кейсы формы: реквизиты, команды, контейнеры, события, УО."""
    current = versioning.current()
    result = []
    for item in forms.settings().get("structural_cases") or ():
        kind_name = item["element_kind"]
        if element is not None and kind_name != element:
            continue
        owner_kinds = item.get("owner_kinds")
        if owner_kind is not None and owner_kinds and owner_kind not in owner_kinds:
            continue
        since = item.get("since")
        if since and not versioning.at_least(current, since):
            continue
        before = item.get("before")
        if before and versioning.at_least(current, before):
            continue
        case = identity.variant(
            kind_name, item["property"], item["value"],
            role="form-structural")
        result.append({
            "element_kind": kind_name,
            "name": kind_name,
            "uuid": case["uuid"],
            "marker": case["marker"],
            "property": item["property"],
            "property_type": "structural",
            "default": None,
            "value": {"described": item["value"]},
            "structural": item,
            "same_as_default": False,
        })
    return result


def _owner_root_props(owner_kind: str) -> set[str]:
    table = (form_model.profile().get("model") or {}).get(
        "root_owner_properties") or {}
    all_scoped = {name for names in table.values() for name in names}
    allowed = set(table.get(owner_kind) or ())
    return all_scoped - allowed


def root_specs(owner_kind: str = "Catalog", limit: int | None = None,
               include_default: bool = False) -> list[dict]:
    """Варианты свойств корня управляемой формы (`Form`)."""
    form_model.require_complete()
    skip = _owner_root_props(owner_kind)
    base = identity.variant("Form", None, None, role="root-default")
    result = [{
        "element_kind": "Form",
        "name": "Форма",
        "uuid": base["uuid"],
        "marker": base["marker"],
        "property": None,
        "value": None,
        "same_as_default": False,
    }]
    base_form = render(owner_kind, "Форма", result[0])
    for prop in form_model.root_properties():
        if prop["name"] in skip or not form_model.is_testable(prop, "Form"):
            continue
        domain = form_model.domain(prop, element_kind="Form")
        if limit is not None:
            domain = domain[:limit]
        for value in domain:
            # Пустой localized-текст платформа опускает: тег не пишется,
            # и такой кейс совпал бы с базовой формой.
            if value.get("xml") == "" and not value.get("text"):
                continue
            same = value["described"] == prop.get("default")
            if same and not include_default:
                continue
            if _skipped_value("Form", prop["name"], str(value["described"])):
                continue
            case = identity.variant(
                "Form", prop["name"], value["described"], role="root")
            item = {
                "element_kind": "Form",
                "name": "Форма",
                "uuid": case["uuid"],
                "marker": case["marker"],
                "property": prop["name"],
                "property_type": prop.get("form"),
                "default": prop.get("default"),
                "value": value,
                "same_as_default": same,
            }
            # Каркас уже содержит часть значений владельца. В полном
            # наборе оставляем и их под собственными маркерами.
            if not (values.all_values() or (same and include_default)) and \
                    render(owner_kind, "Форма", item) == base_form:
                continue
            result.append(item)
    return result


def _element_domain(kind: str, prop: dict, limit: int | None) -> list[dict]:
    # Пустой тег из контрольной пробы дополняет обычный домен картинок.
    domain = form_model.domain(prop, element_kind=kind)
    for row in _observations().get("dropped", ()):
        if (kind, prop["name"], "") == (row["kind"], row["property"], row["value"]):
            return [{"described": "", "empty_tag": True},
                    *(dict(item, probe=True) for item in domain)][:limit]
    return domain[:limit]


def specs(element: str | None = None, limit: int | None = None,
          include_default: bool = False,
          owner_kind: str = "Catalog") -> list[dict]:
    form_model.require_complete()
    if element in STRUCTURAL_KINDS:
        return structural_specs(element, owner_kind=owner_kind)
    if element == "Form":
        return root_specs(owner_kind=owner_kind, limit=limit,
                          include_default=include_default)
    kinds = [element] if element else list(form_model.kinds())
    result = []
    if element is None:
        result.extend(root_specs(owner_kind=owner_kind, limit=limit,
                                 include_default=include_default))
        result.extend(structural_specs(owner_kind=owner_kind))
    for kind_name in kinds:
        base = identity.variant("Form.%s" % kind_name, None, None,
                                role="element-default")
        result.append({
            "element_kind": kind_name,
            "name": "Элемент1",
            "uuid": base["uuid"],
            "marker": base["marker"],
            "property": None,
            "value": None,
            "same_as_default": False,
        })
        for prop in form_model.properties(kind_name):
            if not form_model.is_testable(prop, kind_name):
                continue
            for value in _element_domain(kind_name, prop, limit):
                same = value["described"] == prop.get("default")
                if same and not include_default:
                    continue
                if not (value.get("empty_tag") or value.get("probe")) and _skipped_value(
                        kind_name, prop["name"], str(value["described"])):
                    continue
                case = identity.variant(
                    "Form.%s" % kind_name, prop["name"], value["described"],
                    role="element")
                result.append({
                    "element_kind": kind_name,
                    "name": "Элемент1",
                    "uuid": case["uuid"],
                    "marker": case["marker"],
                    "property": prop["name"],
                    "property_type": prop.get("form"),
                    "default": prop.get("default"),
                    "value": value,
                    "same_as_default": same,
                })
    return result


def owned_specs(owner_kind: str, limit: int | None, include_default: bool):
    """Общие кейсы пишем один раз, свойства других владельцев — у них."""
    for case in specs(limit=limit, include_default=include_default,
                      owner_kind=owner_kind):
        yield owner_kind, case
    if not values.all_values():
        return
    remaining = _owner_root_props(owner_kind)
    table = form_model.profile()["model"]["root_owner_properties"]
    for owner, names in table.items():
        if remaining.isdisjoint(names):
            continue
        for case in root_specs(owner, limit, include_default):
            if case["property"] in remaining:
                yield owner, case
        remaining.difference_update(names)


def render(kind: str, object_name: str, case: dict,
           form_kind: str = "object") -> str:
    """Тело формы с одним элементом и одним явным свойством."""
    import re

    text = forms.base(kind, object_name, form_kind)
    # Каркас `Form_Object` — форма документа с полями Номер/Дата. У других
    # видов таких реквизитов нет, поэтому оставляем пустой ChildItems и
    # добавляем только проверяемый элемент.
    text = re.sub(r"<ChildItems>.*?</ChildItems>",
                  "<ChildItems>\n\t</ChildItems>", text, flags=re.S)
    # `UseAlways/Field` в каркасе — поля документа (RegisterRecords);
    # у других видов их нет.
    text = re.sub(r"\n[ \t]*<UseAlways>.*?</UseAlways>", "", text, flags=re.S)
    if case.get("structural"):
        return forms.apply_structural_case(
            text, case["structural"], kind, object_name)
    value = case.get("value") or {}
    attrs = value.get("attrs", "")
    inner = value.get("xml")
    if inner is None and "text" in value:
        inner = escape(str(value["text"]))
    data_path = "Объект"
    if case.get("property_type") == "path" and inner:
        path_attrs = forms.settings().get("path_attributes") or {}
        root_attr = inner.split(".", 1)[0]
        if root_attr in path_attrs:
            text = forms.ensure_attribute_xml(
                text, root_attr, path_attrs[root_attr])
        if case.get("element_kind") == "Table":
            data_path = "Таблица1"
        elif case.get("property") == "DataPath":
            data_path = inner
        elif "." in inner and root_attr in path_attrs:
            data_path = root_attr
    if (case.get("element_kind") == "Button"
            and case.get("property") == "CommandName"
            and inner and inner.startswith("Form.Command.")):
        text = forms.ensure_command(text, inner.split(".", 2)[2])
    if case.get("element_kind") == "Form":
        return forms.set_root_property(text, case.get("property"), inner)
    return forms.add_model_element(text, case["element_kind"], case["name"],
                                   case.get("property"),
                                   None if value.get("empty_tag") else inner or "",
                                   data_path=data_path, attrs=attrs)


def count(limit: int | None = None) -> dict:
    rows = {"Form": len(root_specs(limit=limit)) - 1}
    for kind_name in form_model.kinds():
        rows[kind_name] = len(specs(kind_name, limit)) - 1
    return {
        "kinds": len(rows),
        "cases": sum(rows.values()),
        "by_kind": rows,
    }
