"""Варианты дочерних объектов: реквизит, ТЧ, форма, макет, команда.

Правило то же, что для свойств объекта: вариант отличается от базового
ребёнка только проверяемым свойством. Ребёнок рендерится внутри родителя,
правка идёт по пути `[{"tag": …, "name": …}]` (`values.write_in_child`).
"""

from __future__ import annotations

import re

from .. import children, defaults, generate, identity, paths, values, versioning
from ..cases import variants
from ..modelfilter import parent_property_allowed
from ..render import template_set

# Имена детей по видам: короткие, валидные, читаемые.
NAMES = {
    "Attribute": "Атрибут1",
    "TabularSection": "ТабличнаяЧасть1",
    "Form": "Форма1",
    "Template": "Макет1",
    "Command": "Команда1",
    "EnumValue": "Значение1",
    "Column": "Графа1",
    "Dimension": "Измерение1",
    "Resource": "Ресурс1",
    "Field": "Поле1",
    "AddressingAttribute": "РеквизитАдресации1",
    "IntegrationServiceChannel": "Канал1",
}


def child_name(child_kind: str) -> str:
    return NAMES.get(child_kind, child_kind + "1")


def _in_template(text: str, prop) -> bool:
    """Есть ли у свойства слот в шаблоне ребёнка (`_present`)."""
    if re.search(r"<(?:xr:)?%s\b" % re.escape(prop.name), text):
        return True
    key = r"\{\{\{?\s*\w+\.%s\s*\}\}\}?" % re.escape(values.camel(prop.name))
    return re.search(key, text) is not None


def specs(model, parent_kind: str, child_kind: str,
          parent_name: str = "Родитель", rules: dict | None = None,
          limit: int | None = None) -> list[dict]:
    """База ребёнка + варианты по каждому его свойству."""
    rules = rules or variants.load_rules()
    base_name = child_name(child_kind)
    base_marker = identity.marker("%s.%s" % (parent_kind, child_kind),
                                  role="child-default")
    result = [{
        "parent_kind": parent_kind,
        "child_kind": child_kind,
        "tag": child_kind,
        "name": base_name,
        "uuid": identity.uuid_of(base_marker),
        "marker": base_marker,
        "property": None,
        "value": None,
        "overrides": [],
    }]
    if (child_kind == "Template" and rules.get("platformCases")
            and parent_kind == rules["platformMatrix"]["templateOwner"]
            and any(p.name == "TemplateType" for p in model.properties(child_kind))):
        for value in rules["declarations"][:limit]:
            case = identity.variant("%s.Template" % parent_kind, "TemplateType",
                                    value, role="child")
            result.append(dict(result[0], uuid=case["uuid"], marker=case["marker"],
                               property="TemplateType", value=values.text(value)))
    if child_kind not in children.INLINE:
        return result  # форма/макет: свойства правятся в их собственном файле

    if (child_kind == "TabularSection" and rules.get("platformCases")
            and values.all_values() and limit != 0
            and any(p.name == "StandardAttributes" for p in model.properties(child_kind))):
        for item in rules["platformMatrix"]["sectionAttributes"].get(parent_kind, [])[:limit]:
            case = identity.variant(parent_kind + "." + child_kind,
                                    "StandardAttributes", item["name"], role="child")
            result.append(dict(result[0], uuid=case["uuid"], marker=case["marker"],
                               property="StandardAttributes", value=values.text(item["name"]),
                               child_standard=defaults.standard_attribute(item)))

    # Пул ссылок тот же, что у объекта: без него ссылочные свойства ребёнка
    # молча выпадали. Ссылки адресуются объектам конфигурации, а не самому
    # ребёнку (`Resource.Ресурс1` — не метаданные).
    objects = [{"kind": parent_kind, "name": parent_name}]
    template = template_set(paths.TEMPLATES).partials[
        generate.child_template(parent_kind, child_kind)]
    excluded = set((rules.get("excludedChildByKind") or {})
                   .get(parent_kind, {}).get(child_kind, []))
    version_rules = ((rules.get("excludedChildByXmlVersion") or {})
                     .get(versioning.current()) or {})
    excluded.update((version_rules.get(parent_kind) or {})
                    .get(child_kind, []))
    for prop in values.testable(model, child_kind, rules):
        if prop.name in excluded:
            continue
        if (parent_kind == "Cube" and child_kind == "Dimension"
                and prop.name in ("FillFromFillingValue", "FillValue")
                and not versioning.at_least(versioning.current(), "2.17")):
            continue
        if not parent_property_allowed(model, parent_kind, child_kind,
                                       prop.name):
            continue
        if not _in_template(template, prop):
            continue  # свойства нет в шаблоне ребёнка этого вида
        # Те же правила значений, что у объекта: `propertyValues`,
        # `maxValuesByProperty`, `requiredValues` и т.д.
        # Связи выбора адресуют поле объекта-владельца, а его имя на этом
        # шаге ещё неизвестно: подставляем маркер, его заменит рендер.
        domain_objects = (objects if prop.name not in
                          ("ChoiceParameterLinks", "LinkByType")
                          else [{"kind": parent_kind,
                                 "name": values.OWNER_TOKEN}])
        domain = variants._domain(model, child_kind, base_name, prop, rules,
                                  objects=domain_objects)
        if not domain:
            continue
        # 8.5.4 DESIGNER падает (access violation) на ссылочном типе
        # `Dimension`/`Attribute` очереди: проверено на CatalogRef/Object/
        # Selection/List, ConstantManager и DocumentRef. У очереди оставляем
        # только примитивные типы (xs:*).
        primitive_types = (rules.get("primitiveTypeChildren") or {}).get(
            parent_kind) or []
        if prop.name == "Type" and child_kind in primitive_types:
            domain = [value for value in domain
                      if "<v8:Type>xs:" in str(value.get("inner", ""))
                      and not re.search(
                          r"<v8:TypeSet>|<v8:Type>(?:cfg:|v8:)",
                          str(value.get("inner", "")))]
            if not domain:
                continue
        cap = limit if limit is not None else variants.limit_for(
            child_kind, prop, rules)
        for value in domain[:cap]:
            described = values.describe(value)
            case = identity.variant(child_kind, prop.name, described,
                                    role="child")
            # Парные свойства родителя (например, для `UseInTotals`
            # измерения накопления нужен оборотный регистр).
            pair = variants.expand_companions(parent_kind, prop.name,
                                              described, rules)
            parent_overrides = [
                (key, variants.companion_value(model, parent_kind, key, raw))
                for key, raw in pair.items()
            ]
            standard_attributes = (
                variants._standard_attributes(parent_kind, prop.name,
                                              described, pair, rules)
                if pair else None
            )
            result.append({
                "parent_kind": parent_kind,
                "child_kind": child_kind,
                "tag": child_kind,
                "name": base_name,
                "uuid": case["uuid"],
                "marker": case["marker"],
                "property": prop.name,
                "value": value,
                "overrides": [(prop.name, value)],
                "parent_overrides": parent_overrides,
                "standard_attributes": standard_attributes,
            })
    return result


def render(parent_kind: str, parent_name: str, spec: dict,
           extra: dict | None = None, *, scoped: bool = False) -> str:
    """Родитель с одним ребёнком; правки — внутри ребёнка."""
    data = children.child_data(spec["child_kind"], spec["name"], parent_kind,
                               parent_name)
    # В общей матрице один маркер ребёнка встречается у разных владельцев.
    # Для них сохраняем UUID из child_data, который учитывает владельца.
    if scoped and spec["child_kind"] in children.INLINE:
        spec["child_uuids"] = {spec["uuid"]: data["uuid"]}
    else:
        data["uuid"] = spec["uuid"]
    if spec.get("child_standard"):
        data["standardAttributes"] = [spec["child_standard"]]
    mapping = children.children_map(spec["child_kind"], data)
    if spec.get("standard_attributes") is not None:
        mapping["standardAttributes"] = spec["standard_attributes"]
    for key, entries in (extra or {}).items():
        if key not in mapping:
            mapping[key] = entries
    text = generate.render_object(
        parent_kind, parent_name, children=mapping)
    for prop, value in spec.get("parent_overrides") or []:
        text = values.write_in_properties(text, prop, value)
    for prop, value in spec["overrides"]:
        text = values.write_in_child(
            text, [{"tag": spec["tag"], "name": spec["name"]}], prop, value)
    return text.replace(values.OWNER_TOKEN, parent_name)


def child_file(parent_kind: str, parent_name: str, spec: dict) -> str:
    """Файл ребёнка для внешних детей (форма, макет)."""
    data = children.child_data(spec["child_kind"], spec["name"], parent_kind,
                               parent_name)
    data["uuid"] = spec["uuid"]
    return generate.render_child(parent_kind, spec["child_kind"], data)
