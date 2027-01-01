"""Каталог кейсов режима `gen variants`: дельта поверх базовой идентичности.

Модуль не рендерит XML и не пишет файлы: он собирает нормализованные
описания кейсов (key, family, property, value, overrides) из существующих
продюсеров (`cases/variants.py` и далее по семействам). Фактическая дельта и
её совпадение с заявленной проверяются сборщиком `xgen/variants/build.py`.
"""

from __future__ import annotations

import re

from .. import children as child_nodes
from .. import generate, identity, languages, paths, values
from ..bodies import files as body_files
from ..errors import XgenError
from ..render import det_uuid, template_set
from . import bodies as body_cases
from . import children as child_cases
from . import eds as eds_cases
from . import nested as nested_cases
from . import recalculations as recalc_cases
from . import variants

_UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _normalize_children(value, name: str):
    """Сравнить структуру детей независимо от имени и uuid владельца."""
    if isinstance(value, str):
        return _UUID.sub("@", value.replace(name, "@"))
    if isinstance(value, tuple):
        return tuple(_normalize_children(item, name) for item in value)
    if isinstance(value, list):
        return [_normalize_children(item, name) for item in value]
    if isinstance(value, dict):
        return {key: _normalize_children(item, name)
                for key, item in value.items()}
    return value


class VariantCatalogError(XgenError):
    """Каталог вариантов вида не собрался."""


def base_identity(kind: str) -> dict:
    return identity.base_identity(kind)


def _described(spec: dict) -> str:
    synonym = spec.get("synonym") or {}
    if synonym.get("value") is not None:
        return str(synonym["value"])
    return values.describe(spec.get("value"))


def _family(spec: dict) -> str:
    prop = str(spec.get("property") or "")
    if spec.get("predefined"):
        return "predefined"
    if prop.startswith(("StandardAttributes.", "StandardTabularSections.")):
        return "standard"
    if spec.get("recalculation"):
        return "child"
    if prop.startswith(("Chain.", "Recalculation.", "TabularSection.", "EDS.")):
        return "child"
    return "property"


def _overrides(spec: dict) -> list[dict]:
    result = []
    for item in spec.get("overrides") or []:
        if isinstance(item, dict):
            entry = dict(item)
        elif len(item) >= 2:
            entry = {"property": item[0], "value": item[1]}
        else:
            continue
        result.append(entry)
    return result


def _excluded(property_name: str | None, family: str, reason: str,
              value: str | None = None) -> dict:
    key = "%s:%s" % (family, property_name or "base")
    if value is not None:
        key += "=" + value
    return {"key": key, "family": family, "property": property_name,
            "value": value, "reason": reason}


def family_requested(family_filter: str | None, family: str) -> bool:
    if not family_filter:
        return False
    return family in {item.strip()
                      for item in str(family_filter).split(",")
                      if item.strip()}


def _replace_text(value, old: str, new: str):
    if not old or old == new:
        return value
    if isinstance(value, str):
        return value.replace(old, new)
    if isinstance(value, dict):
        return {key: _replace_text(item, old, new)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_text(item, old, new) for item in value]
    if isinstance(value, tuple):
        return tuple(_replace_text(item, old, new) for item in value)
    return value


def property_cases(model, kind: str, base_name: str, *,
                   rules: dict | None = None,
                   limit: int | None = None,
                   all_values: bool = False,
                   base_children: dict | None = None,
                   include_standard: bool = False,
                   include_default: bool = False):
    """Кейсы свойств объекта (и стандартных реквизитов) из `variants.specs`."""
    rules = rules or variants.load_rules()
    specs = variants.specs(model, kind, base_name, rules, limit,
                           all_values=all_values)
    normalized_base = _normalize_children(base_children, base_name)
    cases, excluded = [], []
    for spec in specs[1:]:
        prop = spec.get("property")
        if not prop:
            continue
        family = _family(spec)
        described = _described(spec)
        if family == "standard" and not include_standard:
            excluded.append(_excluded(
                prop, family,
                "семейство standard отключено по умолчанию; "
                "включите --family standard или --with-standard",
                described))
            continue
        if family not in ("property", "standard"):
            excluded.append(_excluded(
                prop, family,
                "семейство %s подключается отдельным этапом" % family,
                described))
            continue
        if spec.get("same_as_default") and not include_default:
            excluded.append(_excluded(
                prop, family, "значение совпадает с базовым", described))
            continue
        overrides = _replace_text(
            _overrides(spec), str(spec.get("name") or ""), base_name)
        if not overrides:
            excluded.append(_excluded(
                prop, family, "нет XML-правки для кейса", described))
            continue
        if family == "property" and any(item.get("owner")
                                       for item in overrides):
            excluded.append(_excluded(
                prop, family, "вложенная правка подключается отдельным этапом",
                described))
            continue
        children = spec.get("children")
        if children:
            normalized = _normalize_children(children, spec["name"])
            if normalized != normalized_base:
                excluded.append(_excluded(
                    prop, family, "кейс меняет состав детей", described))
                continue
        if spec.get("self_template"):
            excluded.append(_excluded(
                prop, family, "selfPath подключается отдельным этапом",
                described))
            continue
        cases.append({
            "key": "%s:%s=%s" % (family, prop, described),
            "family": family,
            "property": prop,
            "value": described,
            "mode": "",
            "baseline": "base",
            "overrides": overrides,
            "expected_status": ("same_as_default" if spec.get("same_as_default")
                                else "stored"),
        })
    return cases, excluded


def _overrides_from_parent(raw) -> list[dict]:
    result = []
    for item in raw or []:
        if isinstance(item, dict):
            result.append(dict(item))
        elif len(item) >= 2:
            result.append({"property": item[0], "value": item[1]})
    return result


def child_property_cases(model, kind: str, base: dict,
                         base_children: dict | None, *,
                         rules: dict, limit: int | None = None):
    """Свойства inline-детей: baseline-профиль с тем же ребёнком."""
    order = getattr(model, "child_object_order", lambda name: [])(kind)
    cases, excluded, profiles = [], [], {}
    for child_kind in order:
        if child_kind not in child_nodes.LISTS:
            continue
        if child_kind in ("Form", "Template"):
            continue
        try:
            specs = child_cases.specs(
                model, kind, child_kind, parent_name=base["name"],
                rules=rules, limit=limit)
        except (KeyError, ValueError, XgenError) as error:
            excluded.append(_excluded(child_kind, "child", str(error)))
            continue
        if len(specs) < 2:
            continue
        base_child = specs[0]
        child_name = base_child["name"]
        data = child_nodes.child_data(
            child_kind, child_name, kind, base["name"])
        data["uuid"] = base_child["uuid"]
        mapping = {key: list(value)
                   for key, value in (base_children or {}).items()}
        list_key = child_nodes.LISTS[child_kind]
        entries = list(mapping.get(list_key) or [])
        if not any(item.get("name") == child_name for item in entries):
            entries.append(data)
        mapping[list_key] = entries
        profile_path = "b/%02d" % (len(profiles) + 1)
        local_cases = []
        local_excluded = []
        for spec in specs[1:]:
            prop = spec.get("property")
            if not prop:
                continue
            described = str((spec.get("synonym") or {}).get("value")
                            or values.describe(spec.get("value")))
            if spec.get("standard_attributes") is not None:
                local_excluded.append(_excluded(
                    "%s.%s" % (child_kind, prop), "child",
                    "меняет стандартные реквизиты", described))
                continue
            overrides = _overrides_from_parent(spec.get("parent_overrides"))
            overrides.append({
                "owner": [{"tag": child_kind, "name": child_name}],
                "property": prop,
                "value": spec["value"],
            })
            local_cases.append({
                "key": "child:%s.%s=%s" % (child_kind, prop, described),
                "family": "child",
                "property": "%s.%s" % (child_kind, prop),
                "value": described,
                "mode": "",
                "baseline": profile_path,
                "overrides": overrides,
                "expected_status": "stored",
            })
        if local_cases:
            profiles[profile_path] = {"children": mapping}
            cases.extend(local_cases)
        excluded.extend(local_excluded)
    return cases, excluded, profiles


def _with_child(base_children: dict | None, list_key: str,
                data: dict) -> dict:
    mapping = {key: list(value)
               for key, value in (base_children or {}).items()}
    entries = list(mapping.get(list_key) or [])
    if not any(item.get("name") == data["name"] for item in entries):
        entries.append(data)
    mapping[list_key] = entries
    return mapping


def nested_property_cases(model, kind: str, base: dict,
                          base_children: dict | None, *,
                          rules: dict, limit: int | None = None,
                          profiles: dict | None = None):
    """Свойства реквизитов ТЧ и сервисных цепочек."""
    profiles = profiles if profiles is not None else {}
    cases, excluded = [], []
    ts_specs = nested_cases.tabular_attribute_specs(
        model, kind, rules, limit)
    if ts_specs:
        section = child_nodes.child_data(
            "TabularSection", nested_cases.TS_NAME, kind, base["name"])
        attribute = child_nodes.child_data(
            "Attribute", nested_cases.ATTR_NAME, nested_cases.TS_NAME,
            base["name"])
        section["attributes"] = [attribute]
        mapping = _with_child(
            base_children, "tabularSections", section)
        profile_path = "b/%02d" % (len(profiles) + 1)
        local = []
        for spec in ts_specs:
            prop = spec.get("property")
            if not prop:
                continue
            described = str((spec.get("synonym") or {}).get("value")
                            or values.describe(spec.get("value")))
            local.append({
                "key": "nested:%s=%s" % (prop, described),
                "family": "nested",
                "property": prop,
                "value": described,
                "mode": "",
                "baseline": profile_path,
                "overrides": _overrides_from_parent(spec.get("overrides")),
                "expected_status": "stored",
            })
        if local:
            profiles[profile_path] = {"children": mapping}
            cases.extend(local)

    chains = (rules.get("nestedChains") or {}).get(kind) or []
    chain_profiles = {}
    for chain in chains:
        parent_kind, child_kind = chain["parent"], chain["child"]
        parent_name = parent_kind + "_1"
        child_name = child_kind + "_1"
        child = nested_cases._service_child(child_kind, child_name)
        parent = nested_cases._service_parent(
            parent_kind, parent_name, child_kind, child)
        mapping = _with_child(
            base_children, chain["key"], parent)
        profile_path = "b/%02d" % (len(profiles) + len(chain_profiles) + 1)
        chain_profiles[parent_kind] = (profile_path, mapping)
    specs = nested_cases.nested_chain_specs(model, kind, rules, limit)
    chain_cases = {}
    for spec in specs:
        prop = spec.get("property")
        if not prop:
            continue
        overrides = _overrides_from_parent(spec.get("overrides"))
        owner = next((item.get("owner") for item in overrides
                      if item.get("owner")), [])
        if not owner:
            continue
        parent_kind = owner[0].get("tag")
        chain_info = chain_profiles.get(parent_kind)
        if chain_info is None:
            continue
        profile_path, _ = chain_info
        described = str((spec.get("synonym") or {}).get("value")
                        or values.describe(spec.get("value")))
        chain_cases.setdefault(profile_path, []).append({
            "key": "nested:%s=%s" % (prop, described),
            "family": "nested",
            "property": prop,
            "value": described,
            "mode": "",
            "baseline": profile_path,
            "overrides": overrides,
            "expected_status": "stored",
        })
    for parent_kind, (profile_path, mapping) in chain_profiles.items():
        local = chain_cases.get(profile_path) or []
        if not local:
            continue
        # Профиль мог быть уже добавлен секцией ТС с тем же номером.
        while profile_path in profiles:
            profile_path = "b/%02d" % (len(profiles) + 1)
            for item in local:
                item["baseline"] = profile_path
        profiles[profile_path] = {"children": mapping}
        cases.extend(local)
    return cases, excluded


def body_cases_for(model, kind: str, base: dict,
                   *, config_name: str = "Конфигурация"):
    """Внешние тела: каждое состояние — отдельная дельта к base."""
    cases, excluded = [], []
    if kind in ("CommonForm", "CommonTemplate"):
        return cases, excluded
    data = body_cases.rules()
    equal_all = {tuple(pair) for pair in data.get("equal") or []}
    not_equal = {
        prop: {tuple(pair) for pair in pairs}
        for prop, pairs in ((data.get("not_equal_bodies") or {})
                            .get(kind) or {}).items()
    }
    for prop in body_cases.properties(model, kind):
        equal = equal_all - not_equal.get(prop, set())
        for state in body_cases.states_for(prop):
            if state == "absent":
                continue
            described = state
            if ("absent", state) in equal:
                excluded.append(_excluded(
                    "Body.%s" % prop, "body",
                    "платформа нормализует пустое тело в отсутствие",
                    described))
                continue
            try:
                files = body_cases.content(
                    model, kind, base["name"], prop, state,
                    config_name=config_name)
            except (body_cases.BodyCaseError, XgenError) as error:
                excluded.append(_excluded(
                    "Body.%s" % prop, "body", str(error), described))
                continue
            if files is None:
                continue
            overrides = []
            if prop == "Form" and state in ("ordinary", "managed"):
                overrides.append({
                    "property": "FormType",
                    "value": values.text(
                        "Ordinary" if state == "ordinary" else "Managed"),
                })
            cases.append({
                "key": "body:%s=%s" % (prop, described),
                "family": "body",
                "property": "Body.%s" % prop,
                "value": described,
                "mode": "",
                "baseline": "base",
                "overrides": overrides,
                "target_files": files,
                "expected_status": "stored",
            })
    return cases, excluded


def recalculation_cases(model, kind: str, base: dict,
                        base_children: dict | None, *,
                        rules: dict, limit: int | None,
                        profiles: dict) -> tuple[list[dict], list[dict]]:
    """Свойства перерасчёта и его измерения (`CalculationRegister`)."""
    if kind != "CalculationRegister":
        return [], []
    specs = recalc_cases.specs(model, kind, rules, limit)
    if len(specs) < 2:
        return [], []
    _, base_recalc = recalc_cases.render_case(
        base["name"], None, None, rules,
        uuid=base["uuid"], marker=base["marker"])
    mapping = {key: list(value)
               for key, value in (base_children or {}).items()}
    mapping["recalculations"] = [{"name": recalc_cases.RECALC_NAME}]
    profile_path = "b/%02d" % (len(profiles) + 1)
    cases = []
    for spec in specs[1:]:
        prop = spec.get("property")
        if not prop:
            continue
        described = str((spec.get("synonym") or {}).get("value")
                        or values.describe(spec.get("value")))
        dimension = prop.startswith("Recalculation.Dimension.")
        child_prop = prop.rsplit(".", 1)[-1]
        raw = spec.get("value")
        if dimension:
            _, recalc_text = recalc_cases.render_case(
                base["name"], child_prop, raw, rules,
                uuid=base["uuid"], marker=base["marker"])
        else:
            _, recalc_text = recalc_cases.render_case(
                base["name"], None, raw, rules,
                uuid=base["uuid"], marker=base["marker"],
                recalc_prop=child_prop)
        cases.append({
            "key": "nested:%s=%s" % (prop, described),
            "family": "nested",
            "property": prop,
            "value": described,
            "mode": "",
            "baseline": profile_path,
            "overrides": [],
            "target_files": {recalc_cases.RECALC_PATH: recalc_text},
            "expected_status": "stored",
        })
    if cases:
        profiles[profile_path] = {
            "children": mapping,
            "target_files": {recalc_cases.RECALC_PATH: base_recalc},
        }
    return cases, []


def eds_cases_for(model, kind: str, base: dict,
                  base_children: dict | None, *, rules: dict,
                  limit: int | None, profiles: dict):
    """Свойства таблиц/кубов/полей/форм ExternalDataSource."""
    if kind != "ExternalDataSource":
        return [], []
    specs = eds_cases.specs(model, rules, limit)
    if not specs:
        return [], []
    function = {
        "uuid": det_uuid("Function", base["name"], eds_cases.FUNCTION),
        "name": eds_cases.FUNCTION,
        "synonym": languages.items(eds_cases.FUNCTION),
        "type": values.fragment("string_type"),
    }
    mapping = {key: list(value)
               for key, value in (base_children or {}).items()}
    mapping.update({
        "tables": [{"name": eds_cases.TABLE}],
        "cubes": [{"name": eds_cases.CUBE}],
        "functions": [function],
    })
    base_files = {
        "Tables/%s.xml" % eds_cases.TABLE: generate.render_child(
            "ExternalDataSource", "Table",
            eds_cases._table_data(base["name"])),
        "Cubes/%s.xml" % eds_cases.CUBE: generate.render_child(
            "ExternalDataSource", "Cube",
            eds_cases._cube_data(base["name"])),
        "Cubes/%s/DimensionTables/%s.xml"
        % (eds_cases.CUBE, eds_cases.DIMTABLE): generate.render_child(
            "ExternalDataSource", "DimensionTable",
            eds_cases._dimtable_data(base["name"])),
    }
    profile_path = "b/%02d" % (len(profiles) + 1)
    cases, excluded = [], []
    for spec in specs:
        prop = spec.get("property")
        if not prop:
            continue
        described = str((spec.get("synonym") or {}).get("value")
                        or values.describe(spec.get("value")))
        target = spec.get("eds_target")
        overrides = []
        if target == "Function":
            overrides.append({
                "owner": [{"tag": "Function",
                           "name": eds_cases.FUNCTION}],
                "property": spec["eds_property"],
                "value": spec["value"],
            })
            files = dict(base_files)
        else:
            try:
                _, files = eds_cases.render(base["name"], spec)
            except Exception as error:  # noqa: BLE001 - кейс отвергнется
                excluded.append(_excluded(
                    prop, "nested", str(error), described))
                continue
        cases.append({
            "key": "nested:%s=%s" % (prop, described),
            "family": "nested",
            "property": prop,
            "value": described,
            "mode": "",
            "baseline": profile_path,
            "overrides": overrides,
            "target_files": files,
            "expected_status": "stored",
        })
    if cases:
        profiles[profile_path] = {
            "children": mapping,
            "target_files": base_files,
        }
    return cases, excluded


def external_child_cases(model, kind: str, base: dict,
                         base_children: dict | None, *,
                         rules: dict, limit: int | None,
                         profiles: dict):
    """Свойства внешних детей Form/Template в их собственных файлах."""
    order = getattr(model, "child_object_order", lambda name: [])(kind)
    cases, excluded = [], []

    def files_for(child_kind: str, child_name: str, prop=None,
                  value=None) -> dict:
        data = child_nodes.child_data(
            child_kind, child_name, kind, base["name"])
        if prop is not None:
            described = values.describe(value)
            if child_kind == "Form" and prop == "FormType":
                data["formType"] = described
        text = generate.render_child(kind, child_kind, data)
        if prop is not None:
            text = values.write_in_properties(text, prop, value)
        if child_kind == "Form":
            form_type = data.get("formType", "Managed")
            asset, body = body_files.form_asset(form_type, kind)
            suffix = ".bin" if asset.endswith(".bin") else ".xml"
            return {
                "Forms/%s.xml" % child_name: text,
                "Forms/%s/Ext/Form%s" % (child_name, suffix): body,
            }
        body = (paths.BODIES / "sheets"
                / "Template_Spreadsheet.xml").read_bytes()
        return {
            "Templates/%s.xml" % child_name: text,
            "Templates/%s/Ext/Template.xml" % child_name: body,
        }

    for child_kind in order:
        if child_kind not in ("Form", "Template"):
            continue
        try:
            template = generate.child_template(kind, child_kind)
            template_text = template_set(paths.TEMPLATES).partials[template]
        except generate.GenerateError as error:
            excluded.append(_excluded(
                "%s.properties" % child_kind, "child", str(error)))
            continue
        child_name = child_cases.child_name(child_kind)
        base_files = files_for(child_kind, child_name)
        profile_path = "b/%02d" % (len(profiles) + 1)
        data = child_nodes.child_data(
            child_kind, child_name, kind, base["name"])
        profile_children = {key: list(value)
                            for key, value in (base_children or {}).items()}
        list_key = child_nodes.LISTS[child_kind]
        profile_children[list_key] = [data]
        local = []
        for prop in values.testable(model, child_kind, rules):
            if not child_cases._in_template(template_text, prop):
                continue
            if child_kind == "Template" and prop.name == "TemplateType":
                excluded.append(_excluded(
                    "Template.TemplateType", "child",
                    "смена типа макета требует другого тела"))
                continue
            domain = variants._domain(
                model, child_kind, child_name, prop, rules,
                objects=[{"kind": kind, "name": base["name"]}])
            if not domain:
                continue
            cap = limit if limit is not None else variants.limit_for(
                child_kind, prop, rules)
            for value in domain[:cap]:
                described = values.describe(value)
                try:
                    files = files_for(child_kind, child_name, prop.name,
                                      value)
                except Exception as error:  # noqa: BLE001
                    excluded.append(_excluded(
                        "%s.%s" % (child_kind, prop.name), "child",
                        str(error), described))
                    continue
                local.append({
                    "key": "child:%s.%s=%s"
                           % (child_kind, prop.name, described),
                    "family": "child",
                    "property": "%s.%s" % (child_kind, prop.name),
                    "value": described,
                    "mode": "",
                    "baseline": profile_path,
                    "overrides": [],
                    "target_files": files,
                    "expected_status": "stored",
                })
        if local:
            profiles[profile_path] = {
                "children": profile_children,
                "target_files": base_files,
            }
            cases.extend(local)
    return cases, excluded


def presence_cases(model, kind: str, base: dict,
                   base_children: dict | None, *,
                   rules: dict, profiles: dict):
    """Наличие детей: absent→present и 1→2."""
    order = getattr(model, "child_object_order", lambda name: [])(kind)
    cases, excluded = [], []

    def mapping_with(child_kind: str, names: list[str]) -> dict:
        mapping = {key: list(value)
                   for key, value in (base_children or {}).items()}
        mapping[child_nodes.LISTS[child_kind]] = [
            child_nodes.child_data(
                child_kind, name, kind, base["name"])
            for name in names
        ]
        return mapping

    def command_files(child_kind: str, names: list[str]) -> dict:
        if child_kind != "Command":
            return {}
        template = body_files.settings()["external"]["module"]
        return {
            "Commands/%s/Ext/CommandModule.bsl" % name:
                template.format(property="CommandModule", kind=kind,
                                name="%s.%s" % (base["name"], name))
            for name in names
        }

    for child_kind in order:
        if child_kind not in child_nodes.LISTS:
            continue
        if child_kind in ("Form", "Template"):
            excluded.append(_excluded(
                "%s.presence" % child_kind, "child",
                "внешний ребёнок подключается отдельным этапом"))
            continue
        name = child_cases.child_name(child_kind)
        second = name + "2"
        if not (child_kind == "Resource"
                and kind in ("AccumulationRegister", "AccountingRegister")):
            profile_path = "b/%02d" % (len(profiles) + 1)
            profiles[profile_path] = {
                "children": mapping_with(child_kind, []),
                "target_files": command_files(child_kind, []),
            }
            cases.append({
                "key": "child:%s.absent-present" % child_kind,
                "family": "child",
                "property": "%s.absent-present" % child_kind,
                "value": "present",
                "mode": "absent-present",
                "baseline": profile_path,
                "overrides": [],
                "children": mapping_with(child_kind, [name]),
                "target_files": command_files(child_kind, [name]),
                "presence": [{"action": "add", "tag": child_kind,
                              "name": name}],
                "expected_status": "stored",
            })
        profile_path = "b/%02d" % (len(profiles) + 1)
        profiles[profile_path] = {
            "children": mapping_with(child_kind, [name]),
            "target_files": command_files(child_kind, [name]),
        }
        cases.append({
            "key": "child:%s.1-2" % child_kind,
            "family": "child",
            "property": "%s.1-2" % child_kind,
            "value": "two",
            "mode": "1-2",
            "baseline": profile_path,
            "overrides": [],
            "children": mapping_with(child_kind, [name, second]),
            "target_files": command_files(child_kind, [name, second]),
            "presence": [{"action": "add", "tag": child_kind,
                          "name": second}],
            "expected_status": "stored",
        })
    return cases, excluded


def _default_profiles(cases: list[dict], profiles: dict, base_children: dict | None):
    """Сравниваем умолчание с базой, где заданы те же связанные свойства."""
    for case in cases:
        if case["family"] != "property" or case["expected_status"] != "same_as_default":
            continue
        companions = [item for item in case["overrides"]
                      if item["property"] != case["property"]]
        if companions:
            path = "b/%02d" % (len(profiles) + 1)
            profiles[path] = {"children": base_children or None, "overrides": companions}
            case["baseline"] = path


def collect(model, kind: str, *, rules: dict | None = None,
            limit: int | None = None,
            all_values: bool = False, bodies: bool = False,
            config_name: str = "Конфигурация",
            include_standard: bool = False,
            include_default: bool = False) -> dict:
    """Полный (до фильтров) каталог кандидатов одного вида."""
    rules = rules or variants.load_rules()
    if not generate.has_template(kind):
        raise VariantCatalogError("нет шаблона вида: %s" % kind)
    base = base_identity(kind)
    base_children = variants._minimal_children(kind, base["name"], rules)
    cases, excluded = property_cases(
        model, kind, base["name"], rules=rules, limit=limit,
        all_values=all_values, base_children=base_children or None,
        include_standard=include_standard, include_default=include_default)
    child_cases_list, child_excluded, profiles = child_property_cases(
        model, kind, base, base_children or None, rules=rules, limit=limit)
    cases.extend(child_cases_list)
    excluded.extend(child_excluded)
    nested_list, nested_excluded = nested_property_cases(
        model, kind, base, base_children or None, rules=rules,
        limit=limit, profiles=profiles)
    cases.extend(nested_list)
    excluded.extend(nested_excluded)
    recalc_list, recalc_excluded = recalculation_cases(
        model, kind, base, base_children or None, rules=rules,
        limit=limit, profiles=profiles)
    cases.extend(recalc_list)
    excluded.extend(recalc_excluded)
    eds_list, eds_excluded = eds_cases_for(
        model, kind, base, base_children or None, rules=rules,
        limit=limit, profiles=profiles)
    cases.extend(eds_list)
    excluded.extend(eds_excluded)
    presence_list, presence_excluded = presence_cases(
        model, kind, base, base_children or None, rules=rules,
        profiles=profiles)
    cases.extend(presence_list)
    excluded.extend(presence_excluded)
    external_list, external_excluded = external_child_cases(
        model, kind, base, base_children or None, rules=rules,
        limit=limit, profiles=profiles)
    cases.extend(external_list)
    excluded.extend(external_excluded)
    if bodies:
        body_list, body_excluded = body_cases_for(
            model, kind, base, config_name=config_name)
        cases.extend(body_list)
        excluded.extend(body_excluded)
    if include_default:
        _default_profiles(cases, profiles, base_children)
    return {
        "kind": kind,
        "collection": generate.collection_of(kind),
        "identity": {"name": base["name"], "uuid": base["uuid"],
                     "marker": base["marker"]},
        "base_children": base_children or None,
        "baselines": profiles,
        "cases": cases,
        "excluded": excluded,
    }


def match_property(prop: str | None, wanted: str | None) -> bool:
    if not wanted:
        return True
    if not prop:
        return False
    return prop == wanted or prop.startswith(wanted)


def select(cases: list[dict], *, property_filter: str | None = None,
           family_filter: str | None = None) -> list[dict]:
    """Отфильтровать уже пронумерованный каталог, сохраняя номера."""
    families = None
    if family_filter:
        families = {item.strip() for item in str(family_filter).split(",")
                    if item.strip()}
    result = []
    for item in cases:
        if families is not None and item["family"] not in families:
            continue
        if not match_property(item["property"], property_filter):
            continue
        result.append(item)
    return result
