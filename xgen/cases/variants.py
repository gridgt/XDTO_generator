"""Варианты: один объект — одно проверяемое свойство (`xdto_matrix`).

Слой не рендерит XML: он отдаёт спецификации, а применяет их `generate` +
`values.apply_overrides`. Поэтому модуль маленький и не знает про шаблоны.

Правила — данные `data/templates/matrix_rules.json`; домены — реестр
`values.DOMAINS`. Новое свойство не требует правки этого файла.

Проверяются только свойства, у которых есть слот в шаблоне (перенесено из
`xdto_matrix._present`): иначе правка некуда лечь и вариант — фикция.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache

from .. import defaults, generate, identity, paths, values, versioning

RULES_FILE = "matrix_rules.json"

# Свойства, которым нужен не скаляр, а минимальный ребёнок.
MINIMAL_BY_LIST = {
    "resources": "Resource",
    "dimensions": "Dimension",
    "attributes": "Attribute",
    "tabularSections": "TabularSection",
    "addressingAttributes": "AddressingAttribute",
    "recalculations": "Recalculation",
}


@lru_cache(maxsize=None)
def load_rules(template_root=None) -> dict:
    root = template_root or paths.TEMPLATES
    path = root / RULES_FILE
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def platform_profile() -> dict:
    return json.loads((paths.DATA / "platform_matrix.json").read_text(encoding="utf-8"))


def platform_aliases(version: str | None) -> dict:
    sample = versioning.sample_profile()
    if version and version == sample.get("platform_version") and "aliases" in sample:
        return sample["aliases"]
    profile = platform_profile()
    return profile["aliases"] if version == profile["platform_version"] else {}


def platform_rules(model, version: str | None = None) -> dict:
    """Отдельная копия правил для матрицы с явными значениями."""
    rules = load_rules()
    profile = platform_profile()
    aliases_by_kind = platform_aliases(version)
    excluded = dict(rules["excludedByKind"])
    for kind, aliases in aliases_by_kind.items():
        excluded[kind] = [p for p in excluded.get(kind, []) if p not in aliases]
    by_kind = dict(rules["propertyValuesByKind"])
    available = model.enum_values("TemplateType")
    types = [t for t in profile["declarations"] if t in available]
    common = by_kind["CommonTemplate"]
    common_types = common["TemplateType"] + types
    if values.all_values():
        common_types = list(available)
        types = [t for t in available if t != "SpreadsheetDocument"]
    by_kind["CommonTemplate"] = dict(common, TemplateType=common_types)
    return dict(rules, platformCases=True, excludedByKind=excluded,
                platformMatrix=profile, aliases=aliases_by_kind,
                propertyValuesByKind=by_kind, declarations=types)


def use_alias(text: str, prop: str, aliases: dict) -> str:
    """Старое имя заменяет новое только в тегах свойства."""
    source = aliases.get(prop)
    if not source or "<%s>" % prop in text:
        return text
    return re.sub(r"(</?)%s(?=>)" % re.escape(source), r"\g<1>" + prop, text)


@lru_cache(maxsize=None)
def template_text(kind: str) -> str:
    """Текст шаблона вида или его детей (`*<Kind>_template.xml`)."""
    own = paths.TEMPLATES / ("%s_template.xml" % kind)
    paths_list = [own] if own.is_file() else sorted(
        paths.TEMPLATES.rglob("%s_template.xml" % kind))
    paths_list += [path for path in sorted(paths.TEMPLATES.rglob(
        "*%s_template.xml" % kind)) if path not in paths_list]
    return "\n".join(path.read_text(encoding="utf-8") for path in paths_list)


def present(kind: str, prop) -> bool:
    """Есть ли для свойства слот: тег `<Prop>` или подстановка `{{ctx.prop}}`."""
    text = template_text(kind)
    if re.search(r"<(?:xr:)?%s\b" % re.escape(prop.name), text):
        return True
    key = r"\{\{\{?\s*\w+\.%s\s*\}\}\}?" % re.escape(values.camel(prop.name))
    return re.search(key, text) is not None


# Типы-множества: для них мало двух значений (пусто/элемент). Перебираем
# комбинации состава, поэтому лимит выше обычного.
LIST_TYPES = frozenset({
    "MDListType", "FieldList", "Picture", "TypeDescription",
    "FixedArray", "ValueList", "ChoiceParameters",
})


def limit_for(kind: str, prop, rules: dict) -> int | None:
    """Сколько состояний перебирать: свойство приоритетнее вида."""
    if values.all_values():
        return None
    by_property = (rules.get("maxValuesByProperty") or {}).get(prop.name)
    if by_property is not None:
        return int(by_property)
    by_kind = (rules.get("maxValuesByKind") or {}).get(kind)
    if by_kind is not None:
        return int(by_kind)
    if prop.type_name in LIST_TYPES:
        return int(rules.get("maxValuesByList") or 10)
    return int(rules.get("maxValuesPerProperty") or 6)


def field_names_for(kind: str, rules: dict) -> list[str]:
    """Поля для FieldList: из правил, иначе стандартные реквизиты вида.

    Исходный генератор брал поля из самого эталона (`InputByString`).
    Наш аналог — реальные стандартные реквизиты вида: `Number` есть не у
    всех, и путь к несуществующему полю платформа отвергает.
    """
    configured = rules.get("fieldNames") or {}
    if isinstance(configured, dict):
        configured = configured.get(kind)
    if configured:
        return list(configured)
    try:
        names = [item["name"] for item in generate.standard_attributes(kind)]
    except generate.GenerateError:
        # Вид-ребёнок (Attribute, Dimension, …) без собственного дескриптора:
        # стандартных реквизитов у него нет.
        names = []
    preferred = [name for name in ("Description", "Code", "Number")
                 if name in names]
    return preferred or names[:2] or ["Number"]


def context(kind: str, name: str, rules: dict,
            owns_forms: bool = False, form_name: str | None = None,
            objects=None):
    field_names = field_names_for(kind, rules)
    return values.Context(
        objects=objects or [{"kind": kind, "name": name}],
        kind=kind,
        owner=name,
        ref_targets=rules.get("refTargets") or {},
        ref_pool=rules.get("refPool") or {},
        ref_fields=rules.get("refFields") or {},
        # В данных — словарь вид → список полей; в тестах допустим список.
        field_names=field_names or ["Number"],
        choice_parameter_name=rules.get("choiceParameterName"),
        choice_data_path=rules.get("choiceParameterDataPath"),
        form_name=form_name,
        owns_forms=owns_forms,
        defaults=defaults.kind_properties(kind),
    )


def explicit_values(kind: str, prop_name: str, rules: dict):
    """Явные значения свойства из правил — приоритетнее домена."""
    by_kind = (rules.get("propertyValuesByKind") or {}).get(kind, {})
    raw = by_kind.get(prop_name)
    if raw is None:
        raw = (rules.get("propertyValues") or {}).get(prop_name)
    return raw


def companions(kind: str, prop_name: str, value_text: str,
               rules: dict) -> dict:
    """Парные свойства: значение допустимо только вместе с соседним.

    Источник — `matrix_rules.json`: `propertyCompanions` (для всех значений)
    и `propertyDependencies` (для конкретного значения).

    Компаньон может сам потребовать соседнего свойства, поэтому два прохода
    (перенесено из `_apply_dependencies`).
    """
    result = dict((rules.get("propertyCompanions") or {}).get(prop_name) or {})
    dependency = (rules.get("propertyDependencies") or {}).get(kind, {})
    result.update((dependency.get(prop_name) or {}).get(value_text) or {})
    return result


def expand_companions(kind: str, prop_name: str, value_text: str,
                      rules: dict) -> dict:
    """Транзитивное замыкание компаньонов за два прохода."""
    result = {prop_name: value_text}
    for _ in range(2):
        for name, value in list(result.items()):
            for extra, raw in companions(kind, name, str(value), rules).items():
                result.setdefault(extra, raw)
    result.pop(prop_name, None)
    return result


def companion_value(model, kind: str, name: str, raw):
    """Значение соседнего свойства: текст, ссылка-элемент или готовый словарь."""
    if isinstance(raw, dict):
        return raw
    prop = next((item for item in model.properties(kind) if item.name == name),
                None)
    return values.item(raw) if prop is not None and prop.is_list else values.text(raw)


def _self_supported(self_path: dict) -> bool:
    """Ссылка на собственного ребёнка возможна, если ребёнок собирается.

    `Template` (схема компоновки) требует внешнего файла тела — это отдельный
    продюсер, поэтому здесь он не поддерживается и не выдаётся за поддержку.
    """
    return self_path.get("tag") in ("AddressingAttribute", "Template")


def _domain(model, kind: str, name: str, prop, rules: dict, objects=None):
    """Значения свойства по правилам; приоритет — как в `_values`."""
    ctx = context(kind, name, rules, objects=objects)
    if kind == "StyleItem" and prop.name == "Value":
        return list(values.domains(model, prop, ctx))
    if prop.name in (rules.get("requiredProperties") or []):
        return [values.text(prop.name), values.text(prop.name + "2")]
    types = (rules.get("typeDescriptions") or {}).get(prop.name)
    if types:
        return [{"attrs": {}, "inner": value} for value in types]
    explicit = explicit_values(kind, prop.name, rules)
    domain = ([values.text(str(item)) for item in explicit] if explicit
              else values.domains(model, prop, ctx))
    cap = (None if values.all_values()
           else (rules.get("maxValuesByProperty") or {}).get(prop.name))
    if cap:
        domain = domain[:int(cap)]
    if prop.name in (rules.get("requiredValues") or []):
        domain = [item for item in domain if item.get("inner")]
    return domain


def _minimal_children(kind: str, name: str, rules: dict) -> dict:
    """Дети, без которых вид не загрузится (`minimalChildren`)."""
    from .. import children as child_data

    result = {}
    for key in (rules.get("minimalChildren") or {}).get(kind, []):
        child_kind = MINIMAL_BY_LIST.get(key)
        if not child_kind:
            continue
        child = child_data.child_data(child_kind, child_kind + "1", kind, name)
        result[key] = [child]
    return result


def _standard_attributes(kind: str, prop_name: str, described: str,
                         pair: dict, rules: dict):
    """Стандартные реквизиты: убрать недопустимые, добавить зависимые.

    `PeriodAdjustment` у регистра бухгалтерии появляется, когда
    `PeriodAdjustmentLength` не `-1`: это не отдельный шаблон, а следствие
    свойства, поэтому правило живёт в данных.
    """
    items = generate.standard_attributes(kind)
    names = [item["name"] for item in items]
    base = defaults.kind_properties(kind)
    table = (rules.get("standardAttributeExclusions") or {}).get(kind) or {}
    for excluded_prop, by_value in table.items():
        if excluded_prop == prop_name:
            value = described
        elif excluded_prop in pair:
            value = str(pair[excluded_prop])
        else:
            value = base.get(values.camel(excluded_prop))
        for drop in (by_value or {}).get(value, []):
            if drop in names:
                names.remove(drop)
    items = [item for item in items if item["name"] in names]
    additions = (rules.get("standardAttributeAdditions") or {}).get(kind) or []
    added = [defaults.standard_attribute({"name": item["name"]})
             for item in additions
             if item.get("property") == prop_name
             and described not in (item.get("absent") or [])
             and (not item.get("since")
                  or versioning.at_least(versioning.current(),
                                         item["since"]))]
    if added:
        present = {item["name"] for item in added}
        items = added + [item for item in items if item["name"] not in present]
    if len(items) == len(generate.standard_attributes(kind)):
        return None
    return items


def specs(model, kind: str, base_name: str | None = None,
          rules: dict | None = None,
          limit: int | None = None,
          all_values: bool = False) -> list[dict]:
    """База + варианты по одному свойству. Детерминированный порядок."""
    if all_values:
        with values.use_all_values(True):
            return _specs(model, kind, base_name, rules, limit)
    return _specs(model, kind, base_name, rules, limit)


def _specs(model, kind: str, base_name: str | None = None,
           rules: dict | None = None,
           limit: int | None = None) -> list[dict]:
    """Реализация `specs` под текущим режимом `--all-values`."""
    rules = rules or load_rules()
    base = identity.variant(kind, None, None, role="default")
    name = base_name or base["name"]
    base_children = _minimal_children(kind, name, rules)
    result = [{"kind": kind, "name": name,
               "uuid": base["uuid"], "marker": base["marker"],
               "property": None, "value": None,
               "children": base_children or None,
               "synonym": {"kind": kind, "role": "default"}}]
    self_paths = rules.get("selfPaths") or {}
    aliases = rules.get("aliases", {}).get(kind, {})
    for prop in values.testable(model, kind, rules):
        if not present(kind, prop) and prop.name not in aliases:
            continue
        self_path = self_paths.get(prop.name)
        variants_for_prop = (_self_states(kind, prop, self_path)
                             if self_path else _states(model, kind, name,
                                                       prop, rules, limit))
        form_emitted = False
        for state in variants_for_prop:
            value, described = state["value"], state["described"]
            style_type = state.get("type")
            pair = expand_companions(kind, prop.name, described, rules)
            style_key = style_type
            if style_type:
                attrs = value.get("attrs") or {}
                detail = (attrs.get("kind") or attrs.get("faceName")
                          or attrs.get("ref") or "")
                style_key = "%s:%s" % (style_type, detail)
            case = state.get("case") or identity.variant(
                kind, prop.name, described, companions=pair or None,
                style=style_key)
            if (prop.type_name in ("FieldList", "MDObjectRef", "MDListType")
                    and not self_path):
                # Ссылки и поля должны указывать на сам вариант, а не на
                # базовый объект (иначе «неизвестное поле» на загрузке).
                fresh = _domain(model, kind, case["name"], prop, rules)
                index = next((i for i, item in enumerate(variants_for_prop)
                              if item is state), 0)
                if index < len(fresh):
                    value = fresh[index]
                    described = values.describe(value)
            form_name = None
            if prop.name.endswith("Form") and not self_path:
                form_name = form_for_property(prop.name, kind, rules)
                # Пустое состояние остаётся пустым. Непустое — ровно одно:
                # все непустые состояния указывают на одну свою форму и
                # иначе дают дубли пар с разными именами вариантов.
                if form_name and described != "empty":
                    if form_emitted:
                        continue
                    form_emitted = True
                    value = values.text("%s.%s.Form.%s"
                                        % (kind, case["name"], form_name))
                    described = values.describe(value)
            overrides = [(prop.name, value)]
            overrides += [(key, companion_value(model, kind, key, val))
                          for key, val in pair.items()]
            children = dict(state.get("children") or {})
            children.update(_minimal_children(kind, case["name"], rules))
            if form_name:
                from .. import children as child_data

                children["forms"] = [child_data.child_data(
                    "Form", form_name, kind, case["name"])]
            if not self_path:
                standard = _standard_attributes(kind, prop.name, described,
                                                pair, rules)
                if standard is not None:
                    children["standardAttributes"] = standard
            result.append({
                "kind": kind,
                "name": case["name"],
                "uuid": case["uuid"],
                "marker": case["marker"],
                "property": prop.name,
                "value": value,
                "type": style_type,
                "companions": pair,
                "overrides": overrides,
                "children": children or None,
                "form_name": form_name,
                "self_template": bool(state.get("self_template")),
                "same_as_default": _same_as_default(kind, prop.name, described),
                "synonym": {"kind": kind, "property": prop.name,
                            "value": described, "role": "variant"},
            })
    from . import standard

    result.extend(standard.attribute_variants(model, kind, name, rules, limit))
    result.extend(standard.tabular_section_variants(model, kind, name, rules,
                                                    limit))
    from . import blocks, predefined

    result.extend(predefined.specs(kind, name, rules))
    result.extend(blocks.specs(kind, name, rules))
    return result


def _states(model, kind: str, base_name: str, prop, rules: dict,
            limit: int | None) -> list[dict]:
    """Состояния свойства: домен, обрезанный лимитом вида/свойства."""
    domain = _domain(model, kind, base_name, prop, rules)
    cap = limit if limit is not None else limit_for(kind, prop, rules)
    states = []
    for raw in domain[:cap]:
        style_type = None
        value = raw
        if isinstance(raw, tuple):
            style_type, value = raw
        states.append({"value": value, "described": values.describe(value),
                       "type": style_type})
    # Одно состояние — тоже вариант (явное значение, `limit=1`, узкий домен):
    # полный набор для пары всё равно остаётся в матрице без лимита.
    return states


def _self_states(kind: str, prop, self_path: dict) -> list[dict]:
    """Два состояния ссылки на собственного ребёнка: пусто и на себя."""
    if not _self_supported(self_path):
        return []
    empty = identity.variant(kind, prop.name, "empty")
    marker_value = "self:%s" % self_path["tag"]
    case = identity.variant(kind, prop.name, marker_value)
    child = _declared_child(kind, case["name"], self_path)
    return [
        {"value": {"attrs": {}, "inner": ""}, "described": "empty",
         "case": empty},
        {"value": values.text("%s.%s.%s.%s" % (kind, case["name"],
                                               self_path["tag"],
                                               self_path["name"])),
         "described": marker_value, "case": case,
         "self_template": bool(self_path.get("extra", {}).get(
             "templateType")),
         "children": {self_path["list"]: [child]}},

    ]


def _declared_child(kind: str, name: str, self_path: dict) -> dict:
    """Объявление собственного ребёнка для значения `selfPaths`."""
    from .. import children as child_data

    child = child_data.child_data(self_path["tag"], self_path["name"],
                                  kind, name)
    child.update(self_path.get("extra") or {})
    return child


FORM_SUFFIX = (
    ("FolderChoiceForm", "folderchoice"),
    ("FolderForm", "folder"),
    ("ObjectForm", "object"),
    ("ListForm", "list"),
    ("ChoiceForm", "choice"),
    ("RecordForm", "record"),
    ("SettingsForm", "settings"),
    ("VariantForm", "variant"),
    ("SaveForm", "save"),
    ("LoadForm", "load"),
)


def form_for_property(prop_name: str, kind: str, rules: dict):
    """Имя формы из `formSets` для свойства `Default*Form`."""
    forms = (rules.get("formSets") or {}).get(kind) or []
    if not forms:
        return None
    for suffix, form_kind in FORM_SUFFIX:
        if prop_name.endswith(suffix):
            for form in forms:
                if form.get("kind") == form_kind:
                    return form["name"]
            break
    return forms[0]["name"]


def _same_as_default(kind: str, prop_name: str, described: str) -> bool:
    default = defaults.kind_properties(kind).get(values.camel(prop_name))
    return default is not None and described == str(default)


def manifest(specs_list) -> dict:
    """Сводка матрицы: объекты, свойства, значения и записи для сверки."""
    by_property: dict[str, int] = {}
    same = 0
    entries = []
    for item in specs_list:
        if item.get("same_as_default"):
            same += 1
        if item.get("property"):
            by_property[item["property"]] = by_property.get(item["property"], 0) + 1
            entries.append({
                "kind": item["kind"],
                "name": item["name"],
                "property": item["property"],
                "value": item["synonym"]["value"],
            })
    return {
        "objects": len(specs_list),
        # Как в старом `xdto_matrix.manifest`: список записей, не число.
        "variants": entries,
        "count": len(entries),
        "properties": len(by_property),
        "same_as_default": same,
        "by_property": by_property,
        "entries": entries,
    }
