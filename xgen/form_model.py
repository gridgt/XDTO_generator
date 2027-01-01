"""Модель элементов управляемой формы из XSD (`data/forms_model.json`).

XSD `v8.1c.ru-8.3-xcf-logform.xsd` задаёт 36 видов элементов, их свойства
(с наследованием `Field`/`Group`/`Decoration`) и значения по умолчанию.
Это тот же принцип, что XDTO для метаданных: вид → свойства → домен.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Literal

from . import paths, values, versioning
from .errors import XgenError

# Сложные/структурные свойства без автономного скалярного домена.
# `path` разблокирован через `model.path_values` / `skipped_path_properties`.
SKIP_FORMS: set[str] = set()

# Все строковые свойства элементов разблокированы (включая `Button.CommandName`
# через правило `string_values` в `data/forms_profile.json` и объявление команды).
SKIP_NAMES: set[str] = set()


class FormModelError(XgenError):
    """Модель элементов формы из ресурса платформы неполная."""


@lru_cache(maxsize=None)
def document() -> dict:
    return json.loads((paths.DATA / "forms_model.json").read_text(
        encoding="utf-8"))


@lru_cache(maxsize=None)
def profile() -> dict:
    return json.loads((paths.DATA / "forms_profile.json").read_text(
        encoding="utf-8"))


def active_document() -> dict:
    model = versioning.current_model()
    active = getattr(model, "form_model", None)
    return active if active else document()


def kinds() -> tuple[str, ...]:
    return tuple(item["element"] for item in active_document()["kinds"])


def kind(name: str) -> dict:
    for item in active_document()["kinds"]:
        if item["element"] == name:
            return item
    raise KeyError("нет вида элемента формы: %s" % name)


def properties(name: str) -> list[dict]:
    return list(kind(name)["properties"])


def root_properties() -> list[dict]:
    """Свойства корня управляемой формы (`Form`)."""
    return list(active_document().get("root_properties")
                or document().get("root_properties") or [])


def enums() -> dict:
    return active_document().get("enums") or {}


def predefined_children() -> list[str]:
    return list(active_document().get("predefined_children") or [])


def _local_type(qualified: str | None) -> str:
    return (qualified or "").split(":")[-1]


_LOGFORM_NS = "http://v8.1c.ru/8.3/xcf/logform"
_XDTO = "{http://v8.1c.ru/8.1/xdto}"
_VERSION_PART = re.compile(r"^\d+(?:\.\d+){2,}$")


def _read_form_xdto(bin_dir):
    """Байты `model.xdto` из `mngbase_root.res` каталога платформы."""
    from .model.res import ResBundle

    path = Path(bin_dir) / "mngbase_root.res"
    data = ResBundle(path.read_bytes(), str(path)).find_binary("model.xdto")
    if data is None:
        raise ValueError("в %s нет model.xdto" % path)
    return path, data


def _parse_form_xdto(root):
    """Разобрать package logform в типы, перечисления и предопределённых детей."""
    types, local_enums, predefined = {}, {}, []
    for package in root.findall(_XDTO + "package"):
        if package.get("targetNamespace") != _LOGFORM_NS:
            continue
        for value_type in package.findall(_XDTO + "valueType"):
            name = value_type.get("name")
            values = [item.text for item in
                      value_type.findall(_XDTO + "enumeration")]
            if name and values:
                local_enums[name] = values
        for object_type in package.findall(_XDTO + "objectType"):
            name = object_type.get("name")
            if not name:
                continue
            if name == "PredefinedChildItems":
                predefined = [prop.get("name") for prop in
                              object_type.findall(_XDTO + "property")]
            base = _local_type(object_type.get("base")) or None
            props = [
                (prop.get("name"), _local_type(prop.get("type")),
                 prop.get("default"))
                for prop in object_type.findall(_XDTO + "property")
                if prop.get("form") != "Attribute"
            ]
            attributes = {p.get("name"): _local_type(p.get("type"))
                          for p in object_type.findall(_XDTO + "property")
                          if p.get("form") == "Attribute"}
            types[name] = {"base": base, "props": props, "attributes": attributes}
    return types, local_enums, predefined


def _form_of_type(type_name, all_enums):
    """Форма значения свойства по XSD-типу."""
    simple = profile()["model"].get("simple_types") or {}
    if type_name in simple:
        return simple[type_name]
    if type_name in all_enums:
        return "enum"
    return None


def _flatten_props(types, all_enums, name, seen=None, skipped=None):
    """Свойства типа с наследованием; порядок — базовый тип, затем свои."""
    seen = set(seen or ())
    info = types.get(name)
    if not info:
        return []
    seen.add(name)
    result = []
    base = info["base"]
    if base and base in types and base not in seen:
        result.extend(_flatten_props(types, all_enums, base, seen, skipped))
    if skipped is not None:
        skipped.update(info.get("attributes", {}))
    known = {item["name"] for item in result}
    for prop_name, prop_type, default in info["props"]:
        if prop_name in known:
            continue
        form = _form_of_type(prop_type, all_enums)
        if form is None or prop_name in ("id", "name"):
            if skipped is not None:
                skipped[prop_name] = prop_type if form else None
            continue
        prop = {"name": prop_name, "type": prop_type or "",
                "form": form, "default": default}
        if default is None and form == "enum" and prop_type in all_enums:
            prop["default"] = all_enums[prop_type][0]
            prop["inferred_default"] = True
        result.append(prop)
        known.add(prop_name)
    return result


def _ignored_props(rules, predefined):
    """Свойства, которые платформа не пишет в выгрузке формы."""
    ignored = {key: set(values)
               for key, values in rules.get("ignored", {}).items()}
    for marker, extra in rules.get("ignored_when", {}).items():
        if marker not in predefined:
            continue
        for key, values in extra.items():
            ignored.setdefault(key, set()).update(values)
    return ignored


def _apply_removed_enums(all_enums, removed):
    """Убрать значения перечислений, которые платформа не принимает."""
    result = dict(all_enums)
    for name, values in removed.items():
        if name in result:
            drop = set(values)
            result[name] = [value for value in result[name]
                            if value not in drop]
    return result


def _build_form_model(path, types, all_enums, predefined, rules):
    """Собрать итоговую модель из разобранных типов и профиля данных."""
    model_rules = rules.get("model", {})
    ignored = _ignored_props(model_rules, predefined)
    removed = model_rules.get("removed_enum_values") or {}
    excluded = Counter()

    def value_count(typ):
        return 2 if typ == "boolean" else len(all_enums.get(typ, ()))

    def properties_of(name):
        skip = ignored.get("*", set()) | ignored.get(name, set())
        skipped = {}
        props = _flatten_props(types, all_enums, name, skipped=skipped)
        kept = []
        for prop in props:
            skipped.pop(prop["name"], None)
            typ = prop["type"]
            if prop["name"] in skip:
                excluded["form"] += 1
                excluded["form_values"] += value_count(typ)
            else:
                kept.append(prop)
                if typ in removed:
                    excluded["removed"] += len(set(all_enums.get(typ, ())) & set(removed[typ]))
        for typ in skipped.values():
            if typ is None:
                excluded["complex"] += 1
            else:
                excluded["attribute"] += 1
                excluded["attribute_values"] += value_count(typ)
        return kept

    kinds_list = []
    for kind_name in [item["element"] for item in document()["kinds"]]:
        if kind_name not in types:
            continue
        kinds_list.append({"element": kind_name, "type": kind_name,
                           "properties": properties_of(kind_name)})
    root_props = properties_of("Form")
    all_enums = _apply_removed_enums(all_enums, removed)
    return {"schema_version": 1, "source": str(path), "kinds": kinds_list,
            "root_properties": root_props, "ignored_count": excluded["form"],
            "excluded": dict(excluded),
            "predefined_children": predefined, "enums": all_enums}


def _platform_version(bin_dir):
    """Версия платформы из пути каталога bin (если она в пути есть)."""
    for part in reversed(Path(bin_dir).parts):
        if _VERSION_PART.match(part):
            return part
    return None


def _expected_kinds(platform_version):
    """Какие виды статической модели обязательны для версии платформы."""
    introduced = profile().get("model", {}).get("kinds_since") or {}
    result = []
    for item in document()["kinds"]:
        name = item["element"]
        since = introduced.get(name)
        if (since and platform_version
                and not versioning.at_least(platform_version, since)):
            continue
        result.append(name)
    return result


def require_complete(model_doc=None):
    """Проверить, что модель форм содержит ожидаемые виды элементов."""
    current = versioning.current_model()
    if model_doc is None and getattr(current, "form_model_state", None) == "incomplete":
        raise FormModelError(
            getattr(current, "form_model_error", None)
            or "неполная модель элементов формы")
    model_doc = model_doc if model_doc is not None else active_document()
    platform_version = model_doc.get("platform_version")
    by_name = {item.get("element"): item
               for item in model_doc.get("kinds") or []}
    missing = [name for name in _expected_kinds(platform_version)
               if not (by_name.get(name) or {}).get("properties")]
    if not model_doc.get("kinds") or missing:
        raise FormModelError(
            "неполная модель элементов формы: нет видов %s"
            % (", ".join(missing) or "нет данных"))
    return model_doc


def from_platform_bin(bin_dir, enums_in: dict | None = None) -> dict:
    """Модель элементов формы из `mngbase_root.res` выбранной платформы."""
    path, data = _read_form_xdto(bin_dir)
    types, local_enums, predefined = _parse_form_xdto(ET.fromstring(data))
    if not types and not local_enums:
        raise FormModelError("в %s нет пакета форм %s" % (path, _LOGFORM_NS))
    all_enums = dict(local_enums)
    for key, value in (enums_in or {}).items():
        all_enums.setdefault(key, value)
    result = _build_form_model(path, types, all_enums, predefined, profile())
    result["platform_version"] = _platform_version(bin_dir)
    return require_complete(result)


def _path_value(prop: dict, element_kind: str | None = None) -> str | None:
    """Тестовое значение path-свойства из `forms_profile.json`."""
    mapping = (profile().get("model") or {}).get("path_values") or {}
    name = prop.get("name") or ""
    if element_kind and "%s.%s" % (element_kind, name) in mapping:
        return mapping["%s.%s" % (element_kind, name)]
    return mapping.get(name)


def _is_skipped_path(prop: dict, element_kind: str | None = None) -> bool:
    """Проверка, кодирует ли 1С это path-свойство внутренним числовым ID."""
    skipped = (profile().get("model") or {}).get("skipped_path_properties") or {}
    name = prop.get("name")
    return name in (skipped.get(element_kind or "") or ()) or name in (
        skipped.get("*") or ())


def domain(prop: dict, limit: int | None | Literal["auto"] = "auto",
           element_kind: str | None = None) -> list[dict]:
    """Значения свойства: `[{text, xml, described}]`."""
    if limit == "auto":
        limit = None if values.all_values() else 4
    form = prop.get("form")
    default = prop.get("default")
    if form == "boolean":
        return [{"text": "true", "described": "true"},
                {"text": "false", "described": "false"}]
    if form == "number":
        try:
            base = int(default)
        except (TypeError, ValueError):
            base = 0
        first = base + 1 if base < 4294967293 else 1
        if first == base:
            first += 1
        second = first + 1 if first < 4294967293 else 1
        return [{"text": str(first), "described": str(first)},
                {"text": str(second), "described": str(second)}]
    if form == "enum":
        items = enums().get(prop.get("type")) or []
        return [{"text": value, "described": value} for value in items[:limit]]
    if form == "localized":
        from . import languages

        xml = "".join(
            "<v8:item><v8:lang>%s</v8:lang>"
            "<v8:content>Значение</v8:content></v8:item>" % code
            for code in languages.current())
        return [
            {"text": "", "xml": "", "described": "empty"},
            {"text": "", "described": "localized", "xml": xml},
        ]
    if form == "string":
        overrides = (profile().get("model") or {}).get("string_values") or {}
        key = "%s.%s" % (element_kind, prop.get("name"))
        custom_str = overrides.get(key) or overrides.get(prop.get("name"))
        if custom_str:
            return [dict(item) for item in custom_str[:limit]]
        return [{"text": "Значение", "described": "Значение"},
                {"text": "Значение2", "described": "Значение2"}]
    if form == "path":
        if _is_skipped_path(prop, element_kind):
            return []
        value = _path_value(prop, element_kind)
        return [{"text": value, "described": value}] if value else []
    custom = (profile().get("model") or {}).get("domains") or {}
    if form in custom:
        return [dict(item) for item in custom[form][:limit]]
    return []


def is_testable(prop: dict, element_kind: str | None = None) -> bool:
    if prop.get("name") in SKIP_NAMES:
        return False
    form = prop.get("form")
    if form == "path":
        return (not _is_skipped_path(prop, element_kind)
                and bool(_path_value(prop, element_kind)))
    return form in ("boolean", "number", "enum", "localized",
                    "string", "color", "font", "picture")
