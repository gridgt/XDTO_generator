"""Варианты корня конфигурации: одна отдельная конфигурация на свойство.

Для видов-объектов варианты живут в одной конфигурации. Для `Configuration`
так нельзя: свойства корня меняют всю конфигурацию. Поэтому каждый вариант —
свой каталог; для ссылочных свойств в него добавляются минимальные объекты-
адресаты (формы, хранилища, роли, стиль, состав плана обмена).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from .. import defaults, identity, languages, paths, textio, values, versioning
from ..errors import XgenError
from ..modelfilter import filter_model
from . import variants

EXTERNAL_PROPERTIES_NS = "http://v8.1c.ru/8.3/xcf/extrnprops"

# Свойства-ссылки на объекты в минимальной конфигурации не удовлетворить:
# в наборе только Configuration и Language. Для них создаётся пустое
# состояние; списки значений (URL, разрешения, функциональности) заполняются
# ниже.
REFERENCE_TYPES = frozenset({"MDObjectRef", "MDListType", "FieldList",
                             "RequiredPermissions", "UsedFunctionality"})

FORMS = (("CommonForm", "ОбщаяФорма_UpdateDBCfg"),
         ("CommonForm", "ОбщаяФорма2_UpdateDBCfg"))
CONTENT = (("Catalog", "Справочник_UpdateDBCfg"),
           ("Catalog", "Справочник2_UpdateDBCfg"),
           ("Document", "Документ_UpdateDBCfg"),
           ("Document", "Документ2_UpdateDBCfg"))
STORAGE = (("SettingsStorage", "ХранилищеНастроек_Конфигурация"),)
ROLES = (("Role", "Роль_Конфигурация"), ("Role", "Роль2_Конфигурация"))
STYLE = (("Style", "Стиль_Конфигурация"),)
COMMON_TEMPLATES = (("CommonTemplate", "Макет_Конфигурация"),)
CONSTANTS = (("Constant", "Константа_Конфигурация"),
             ("Constant", "Константа2_Конфигурация"))
INTERFACES = (("Interface", "Интерфейс_Конфигурация"),)
STORAGE_PROPERTIES = frozenset({
    "CommonSettingsStorage", "ReportsUserSettingsStorage",
    "ReportsVariantsStorage", "FormDataSettingsStorage",
    "DynamicListsUserSettingsStorage", "URLExternalDataStorage",
})
ROLE_PROPERTIES = frozenset({
    "DefaultRoles", "StandaloneConfigurationRestrictionRoles",
})
ALL_HELPERS = tuple(dict.fromkeys(
    FORMS + CONTENT + STORAGE + ROLES + STYLE
    + COMMON_TEMPLATES + CONSTANTS + INTERFACES))

EXPECTED = {
    "Content": "stored_external",
    "DatabaseTablespacesUseMode": "dropped",
    "DefaultConstantsForm": "stored_in_section_header",
    "DefaultConstantForm": "stored_in_section_header",
}
# Платформа не сохраняет значение (input_only): не делаем вид, что
# проверяем вариант, — такие свойства в матрицу не попадают.
UNSTORED_PROPERTIES = frozenset({"RequiredMobileApplicationPermissions"})
EXTENSION_ROOT = frozenset({
    "ConfigurationExtensionPurpose",
    "KeepMappingToExtendedConfigurationObjectsByIDs",
    "ConfigurationExtensionCompatibilityMode",
})


def _expected(prop) -> str:
    return EXPECTED.get(prop.name, "stored")


def _root_fields() -> dict:
    path = paths.DATA / "root_fields.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("fields") or {}




class ConfigurationCaseError(XgenError):
    """Вариант корня не собрался."""


def _markup(inner: str) -> dict:
    return {"attrs": {}, "inner": inner}


def _ref_items(kind: str, names) -> str:
    return "".join(
        '<xr:Item xsi:type="xr:MDObjectRef">%s.%s</xr:Item>' % (kind, name)
        for name in names)


def _form_states(model, prop, rules: dict) -> list[dict]:
    """Пусто и формы-адресаты: в наборе есть минимальные CommonForm."""
    ctx = variants.context("Configuration", "Конфигурация", rules)
    domain = list(values.domains(model, prop, ctx))
    result = []
    for value in domain[:3]:
        result.append({"value": value, "described": values.describe(value)})
    return result or [{"value": _markup(""), "described": "empty"}]


def _content_states(limit: int | None = None, model=None) -> list[dict]:
    """Состав автономной конфигурации — внешнее тело, не XML-тег.

    Файл `StandaloneConfigurationContent.bin` пишется только если модель
    знает глобальное свойство `StandaloneContent` (с формата 2.9.1).
    """
    from ..bodies import files as body_files

    supported = (model is None or model.has_package_property(
        "StandaloneContent", EXTERNAL_PROPERTIES_NS))
    states = []
    for state in ("empty", "minimal", "filled", "varied"):
        files = {}
        if state != "empty" and supported:
            files["Ext/StandaloneConfigurationContent.bin"] = (
                body_files.standalone_content_bytes(state, model=model))
        states.append({"value": _markup(""), "described": state,
                       "root_files": files})
    if limit is not None:
        states = states[:max(0, limit)]
    return states


SKIP_OVERRIDE_PROPERTIES = EXTENSION_ROOT | {
    "SynchronousExtensionAndAddInCallUseMode",
    "DatabaseTablespacesUseMode",
}
SKIP_OVERRIDE_VALUES = {
    "CompatibilityMode": {"DontUse"},
}
OMIT_PROPERTY_VALUES = {
    "BinaryDataStorageMode": {"DontUse"},
    "BinaryDataBlockStorageUseMode": {"DontUse"},
}
# DESIGNER запрещает старое время совместимости 8.1 с управляемым
# приложением (ошибка загрузки, хотя ibcmd принимает).
COMPATIBILITY_RUN_MODE = {
    "Version8_1": "OrdinaryApplication",
}


def _functionalities_markup(model, selected) -> dict:
    selected = set(selected)
    base = defaults.configuration(name="Конфигурация", model=model)
    inner = []
    for item in base.get("mobileFunctionalities", []):
        use = str(item.get("use", "false")).lower() == "true"
        if item["name"] in selected:
            use = True
        inner.append(
            "<app:functionality>"
            "<app:functionality>%s</app:functionality>"
            "<app:use>%s</app:use>"
            "</app:functionality>"
            % (item["name"], "true" if use else "false"))
    return _markup("".join(inner))


def _functionality_states(model) -> list[dict]:
    """Различные состояния функциональностей: база, +1 и +2 не по умолчанию."""
    base = defaults.configuration(name="Конфигурация", model=model)
    disabled = [item["name"] for item in base.get("mobileFunctionalities", [])
                if str(item.get("use", "false")).lower() != "true"]
    # BackgroundLocation платформа включает только вместе с Geofences и
    # сама меняет соседний флаг при выгрузке.
    enabled_choices = [name for name in disabled
                       if name != "BackgroundLocation"]
    result, seen = [], set()
    for selected in ((), tuple(enabled_choices[:1]),
                     tuple(enabled_choices[:2])):
        markup = _functionalities_markup(model, selected)
        if markup["inner"] not in seen:
            seen.add(markup["inner"])
            result.append(markup)
    return result


def _special_states(prop, model=None) -> list[dict] | None:
    """Значения списков, которые можно заполнить без дочерних объектов."""
    empty = _markup("")
    if prop.name == "DefaultLanguage":
        return [_markup("Language." + languages.default_name())]
    if prop.name == "AdditionalFullTextSearchDictionaries":
        one = _markup(_ref_items("Constant", ["Константа_Конфигурация"]))
        two = _markup(_ref_items(
            "Constant", ["Константа_Конфигурация", "Константа2_Конфигурация"]))
        return [empty, one, two]
    if prop.name == "DefaultInterface":
        return [empty, _markup("Interface.Интерфейс_Конфигурация")]
    if prop.name == "DefaultReportAppearanceTemplate":
        return [empty, _markup("CommonTemplate.Макет_Конфигурация")]
    if prop.name in STORAGE_PROPERTIES:
        return [empty, _markup("SettingsStorage.ХранилищеНастроек_Конфигурация")]
    if prop.name in ROLE_PROPERTIES:
        one = _markup(_ref_items("Role", ["Роль_Конфигурация"]))
        two = _markup(_ref_items(
            "Role", ["Роль_Конфигурация", "Роль2_Конфигурация"]))
        return [empty, one, two]
    if prop.name == "DefaultStyle":
        return [empty, _markup("Style.Стиль_Конфигурация")]
    if prop.name == "MobileApplicationURLs":
        one = _markup(
            '<v8:Value xsi:type="app:MobileApplicationURL">'
            "<app:baseUrl>https://example.org</app:baseUrl>"
            "<app:useAndroid>true</app:useAndroid>"
            "<app:useIOS>false</app:useIOS>"
            "<app:useWindows>false</app:useWindows>"
            "</v8:Value>")
        four = _markup(
            one["inner"]
            + '<v8:Value xsi:type="app:MobileApplicationURL">'
              "<app:baseUrl>https://example.org/mobile</app:baseUrl>"
              "<app:useAndroid>false</app:useAndroid>"
              "<app:useIOS>true</app:useIOS>"
              "<app:useWindows>false</app:useWindows>"
              "</v8:Value>"
            + '<v8:Value xsi:type="app:MobileApplicationURL">'
              "<app:baseUrl>https://example.org/windows</app:baseUrl>"
              "<app:useAndroid>false</app:useAndroid>"
              "<app:useIOS>false</app:useIOS>"
              "<app:useWindows>true</app:useWindows>"
              "</v8:Value>"
            + '<v8:Value xsi:type="app:MobileApplicationURL">'
              "<app:baseUrl>https://example.org/all</app:baseUrl>"
              "<app:useAndroid>true</app:useAndroid>"
              "<app:useIOS>true</app:useIOS>"
              "<app:useWindows>true</app:useWindows>"
              "</v8:Value>")
        return [empty, one, four]
    if prop.name == "AllowedIncomingShareRequestTypes":
        one = _markup(
            '<v8:Value xsi:type="app:AllowedIncomingShareRequestType">'
            "<app:mime>text/plain</app:mime>"
            "<app:uti>public.text</app:uti>"
            "<app:ext>txt</app:ext>"
            '<app:processingVariant xsi:type="xs:decimal">0</app:processingVariant>'
            "<app:isCustom>false</app:isCustom>"
            "</v8:Value>")
        two = _markup(
            one["inner"]
            + '<v8:Value xsi:type="app:AllowedIncomingShareRequestType">'
              "<app:mime>image/png</app:mime>"
              "<app:uti>public.png</app:uti>"
              "<app:ext>png</app:ext>"
              '<app:processingVariant xsi:type="xs:decimal">1</app:processingVariant>'
              "<app:isCustom>true</app:isCustom>"
              "</v8:Value>")
        return [empty, one, two]
    if prop.name == "UsedMobileApplicationFunctionalities":
        return _functionality_states(model)
    return None



def _body_properties(model) -> list[str]:
    from . import bodies as body_cases

    return body_cases.properties(model, "Configuration")


def _body_specs(model, limit: int | None, names: list[str]) -> list[dict]:
    from . import bodies as body_cases

    result = []
    for prop_name in names:
        states = body_cases.states_for(prop_name)
        if limit is not None:
            states = states[:max(0, limit)]
        for state in states:
            case = identity.variant(
                "Configuration", "Body.%s" % prop_name, state, role="body")
            found = body_cases.content(
                model, "Configuration", case["name"], prop_name, state)
            result.append({
                "kind": "Configuration",
                "name": case["name"],
                "uuid": case["uuid"],
                "property": prop_name,
                "value": state,
                "described": state,
                "overrides": [],
                "marker": case["marker"],
                "helpers": list(ALL_HELPERS),
                "expected": ("absent" if state == "absent"
                             else "stored_external"),
                "root_field": _root_fields().get(prop_name),
                "root_files": dict(found or {}),
                "body": {"property": prop_name, "state": state},
            })
    return result


def _base_spec() -> dict:
    base = identity.variant("Configuration", None, None, role="default")
    return {
        "kind": "Configuration",
        "name": base["name"],
        "uuid": base["uuid"],
        "property": None,
        "value": None,
        "overrides": [],
        "described": "default",
        "marker": base["marker"],
        "helpers": list(ALL_HELPERS),
        "expected": "stored",
        "root_field": None,
        "root_files": {},
    }


def _property_specs(model, limit: int | None,
                    rules: dict) -> list[dict]:
    result = []
    name = "Конфигурация"
    for prop in values.testable(model, "Configuration", rules):
        if not variants.present("Configuration", prop):
            continue
        if prop.name in UNSTORED_PROPERTIES:
            continue
        special = _special_states(prop, model)
        if prop.name == "Content":
            states = _content_states(limit, model)
        elif special is not None:
            values_for_prop = list(special)
            if limit is not None:
                values_for_prop = values_for_prop[:max(0, limit)]
            states = [{"value": value, "described": values.describe(value)}
                      for value in values_for_prop]
        elif prop.name.endswith("Form"):
            states = _form_states(model, prop, rules)
            if limit is not None:
                states = states[:max(0, limit)]
        elif prop.type_name in REFERENCE_TYPES:
            states = ([{"value": _markup(""), "described": "empty"}]
                      if limit is None or limit > 0 else [])
        else:
            states = variants._states(model, "Configuration", name, prop,
                                      rules, limit)
        for state in states:
            described = state.get("described") or values.describe(
                state["value"])
            case = identity.variant("Configuration", prop.name, described,
                                    role="property")
            result.append({
                "kind": "Configuration",
                "name": case["name"],
                "uuid": case["uuid"],
                "property": prop.name,
                "value": state["value"],
                "described": described,
                "overrides": ([] if prop.name == "Content" else
                              [{"property": prop.name,
                                "value": state["value"]}]),
                "marker": case["marker"],
                "helpers": list(ALL_HELPERS),
                "expected": _expected(prop),
                "root_field": _root_fields().get(prop.name),
                "root_files": dict(state.get("root_files") or {}),
            })
    return result


def specs(model, *, limit: int | None = 2, rules: dict | None = None,
          bodies: bool = True, body: str | None = None) -> list[dict]:
    """Спецификации: база + свойства + корневые тела по правилам `body_cases`."""
    rules = rules or variants.load_rules()
    result = [_base_spec()]
    if body is None:
        result.extend(_property_specs(model, limit, rules))
    body_names = _body_properties(model)
    if body is not None:
        if body not in body_names:
            raise ConfigurationCaseError(
                "неизвестное корневое тело Configuration: %s" % body)
        selected_bodies = [body]
    elif bodies:
        selected_bodies = body_names
    else:
        selected_bodies = []
    result.extend(_body_specs(model, limit, selected_bodies))
    return result


def write_root_files(base_dir, files: dict | None) -> None:
    """Записать `root_files` кейса с учётом текстовых и бинарных тел."""
    for relative, data in (files or {}).items():
        target = Path(base_dir) / relative
        if isinstance(data, bytes):
            textio.write_binary(target, data)
        else:
            textio.write_body(target, data)


def build_matrix(dst, model, *, version: str | None = None,
                 xml_version: str = "2.20", limit: int | None = 2,
                 compatibility: str | None = None,
                 bodies: bool = True, body: str | None = None,
                 platform_cases: bool = False) -> dict:
    """Собрать по каталогу на каждый вариант корня."""
    from .. import versioning

    with versioning.use(xml_version):
        return _build_matrix(dst, model, version=version,
                             xml_version=xml_version, limit=limit,
                             compatibility=compatibility,
                             bodies=bodies, body=body,
                             platform_cases=platform_cases)


def _apply_case_overrides(case_dir: Path, item: dict, model,
                          platform_cases: bool = False, aliases: dict | None = None) -> None:
    prop_name = item["property"]
    described = item.get("described")
    skip_override = (
        prop_name in SKIP_OVERRIDE_PROPERTIES
        or described in SKIP_OVERRIDE_VALUES.get(prop_name, ()))
    if not item["overrides"] or prop_name == "DefaultConstantForm":
        return
    if skip_override and not platform_cases:
        return
    path = case_dir / "Configuration.xml"
    text = path.read_text(encoding="utf-8-sig")
    # В XML 2.20 платформа читает старое имя, а выгружает новое.
    if aliases:
        text = variants.use_alias(text, prop_name, aliases)
    overrides = list(item["overrides"])
    if prop_name == "CompatibilityMode":
        run_mode = COMPATIBILITY_RUN_MODE.get(described)
        if run_mode:
            overrides.append({"property": "DefaultRunMode",
                              "value": _markup(run_mode)})
    try:
        text = values.apply_overrides(text, overrides)
    except values.ValuesError as error:
        raise ConfigurationCaseError(
            "%s: %s" % (item["property"], error)) from error
    text = filter_model(text, model, kind="Configuration")
    if not platform_cases and described in OMIT_PROPERTY_VALUES.get(prop_name, ()):
        import re

        text = re.sub(
            r"\r?\n[ \t]*<%s\b[^>]*>[^<]*</%s>"
            % (re.escape(prop_name), re.escape(prop_name)),
            "", text, count=1)
    textio.write_xml(path, text)


def _reset_case_directory(root: Path, item: dict) -> Path:
    directory = root / item["name"]
    if directory.exists():
        shutil.rmtree(directory)
    return directory


def _extension_case(root: Path, item: dict, xml_version: str, model) -> dict:
    """Для проверки режима совместимости достаточно корня и основной роли."""
    from . import extensions

    prop = item["property"]
    value = item["described"]
    directory = _reset_case_directory(root, item)
    extensions.build_extension(
        directory, base_objects=[], include_own=False,
        default_run_mode=COMPATIBILITY_RUN_MODE.get(value),
        xml_version=xml_version, model=model)
    path = directory / "Configuration.xml"
    overrides = list(item["overrides"])
    if prop != "Synonym":
        overrides.append({"property": "Synonym", "value": values.local(item["marker"])})
    text = values.apply_overrides(path.read_text(encoding="utf-8-sig"), overrides)
    textio.write_xml(path, text)
    return {"name": item["name"], "property": prop, "value": value}


def _platform_items(items, root, xml_version, model, aliases):
    """Разделить варианты до создания каталогов и подсчёта объектов."""
    cases, extensions, excluded = [], [], []
    missing = {"DefaultConstantForm": "В основной конфигурации нет тега DefaultConstantForm"}
    if not aliases and not defaults.configuration(model=model)["legacySynchronousExtension"]:
        for prop in variants.platform_profile()["aliases"]["Configuration"]:
            missing[prop] = "В шаблоне нет тега, замена имени для этой сборки не проверена"
    for item in items:
        prop = item["property"]
        if prop in missing:
            excluded.append({"name": item["name"], "property": prop,
                             "value": item["described"], "reason": missing[prop]})
        elif prop in EXTENSION_ROOT:
            extensions.append(_extension_case(root, item, xml_version, model))
        else:
            cases.append(item)
    return cases, extensions, excluded


def _build_matrix(dst, model, *, version: str | None = None,
                  xml_version: str = "2.20", limit: int | None = 2,
                  compatibility: str | None = None,
                  bodies: bool = True, body: str | None = None,
                  platform_cases: bool = False) -> dict:
    """Реализация `build_matrix` под активным форматом выгрузки."""
    from .. import generate

    root = Path(dst)
    items = specs(model, limit=limit, bodies=bodies, body=body)
    aliases = {}
    if platform_cases:
        aliases = variants.platform_aliases(version).get("Configuration", {})
        items, extensions, excluded = _platform_items(items, root, xml_version, model, aliases)
    for item in items:
        case_dir = _reset_case_directory(root, item)
        objects = list(item.get("helpers") or [])
        options = {(kind, name): {"modules": False, "help": False}
                   for kind, name in objects}
        generate.build_configuration(
            case_dir, objects, name="Конфигурация", model=model,
            version=version, xml_version=xml_version,
            compatibility_mode=compatibility,
            object_options=options)
        _apply_case_overrides(case_dir, item, model, platform_cases, aliases)
        write_root_files(case_dir, item.get("root_files"))
    document = {
        "schema_version": 1,
        "kind": "Configuration",
        "objects": len(items),
        "compatibility": compatibility,
        "cases": [
            {"name": item["name"], "property": item["property"],
             "value": item["described"], "expected": item["expected"],
             "root_field": item["root_field"],
             "root_files": sorted(item.get("root_files") or {})}
            for item in items
        ],
    }
    if platform_cases:
        document["extensions"] = extensions
        document["excluded"] = excluded
    root.mkdir(parents=True, exist_ok=True)
    (root / "_manifest.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return document
