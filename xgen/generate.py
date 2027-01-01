"""Сборка объекта из шаблона и платформенных данных.

Спецификация здесь не нужна: состав свойств, порядок и умолчания берутся из
`data/templates` (дескриптор) и `data/defaults/kinds` (проба платформы).
Всё, чего нет в данных, остаётся пустым — это и есть пустышка.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from . import defaults, languages, paths, textio, versioning
from .errors import GenerateError, ValuesError
from .modelfilter import filter_model
from .render import TemplateError, det_uuid, template_set

# Подвиды ExternalDataSource, которые не являются самостоятельными корневыми видами.
EDS_SUBKINDS = frozenset({"Table", "Cube", "DimensionTable"})

# Коллекции и скалярные списки, которые шаблоны ожидают в контексте.
LIST_KEYS = (
    "attributes", "tabularSections", "forms", "templates", "commands",
    "basedOn", "owners", "dataLockFields", "dimensions", "resources",
    "columns", "fields", "enumValues", "addressingAttributes",
    "recalculations", "tables", "cubes", "dimensionTables",
    "urlTemplates", "operations", "integrationServiceChannels", "content",
    "inputByString", "choiceParameterLinks", "standardTabularSections",
)


@lru_cache(maxsize=None)
def descriptors() -> dict[str, dict]:
    result = {}
    for path in sorted(paths.TEMPLATES.rglob("*.json")):
        if "assets" in (part.lower() for part in path.parts):
            continue
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if "kind" in document and "context" in document:
            result[document["kind"]] = document
    return result


def descriptor(kind: str) -> dict:
    document = descriptors().get(kind)
    if document is None:
        raise GenerateError("вид не описан дескриптором: %s" % kind)
    return document


def descriptor_roles(kind: str) -> list[tuple[str, str]]:
    """Роли вида с учётом версионных ограничений `roleSince`."""
    roles = descriptor(kind).get("roles", [])
    since = descriptor(kind).get("roleSince") or {}
    current = versioning.current()
    return [pair for pair in roles
            if not since.get(pair[1])
            or versioning.at_least(current, since[pair[1]])]


def generated_types(kind: str, name: str, marker: str | None = None,
                    model=None) -> list[dict]:
    from . import identity

    roles = descriptor_roles(kind)
    if model is not None:
        # Старые платформы не знают часть категорий (ValueKey до 2.7):
        # фильтруем по перечислению TypeCategories активной XDTO-модели.
        allowed = set(getattr(model, "enum_values",
                              lambda name: [])("TypeCategories"))
        if allowed:
            roles = [item for item in roles if item[1] in allowed]
    if marker:
        return identity.generated_types(marker, roles, name)
    result = []
    for prefix, category in roles:
        result.append({
            "name": "%s.%s" % (prefix, name),
            "category": category,
            "typeId": det_uuid(kind, name, category + ".TypeId"),
            "valueId": det_uuid(kind, name, category + ".ValueId"),
        })
    return result


def standard_attributes(kind: str) -> list[dict]:
    """Стандартные реквизиты: из defaults/standard, иначе из дескриптора."""
    document = defaults.kind_document(kind)
    items = document.get("standardAttributes")
    if items is None:
        items = descriptor(kind).get("standardAttributes", [])
    removed = set((defaults.standard_versions().get(
        "standardAttributesRemove") or {}).get(versioning.current(), {}
    ).get(kind, []))
    if removed:
        items = [item for item in items if item.get("name") not in removed]
    return [defaults.standard_attribute(item) for item in items]


def object_data(kind: str, name: str, uuid: str | None = None,
                synonym: list | None = None,
                marker: str | None = None,
                children: dict | None = None,
                xml_version: str | None = None, model=None) -> dict:
    """Данные рендера одного объекта."""
    xml_version = xml_version or versioning.current()
    if model is None:
        model = versioning.current_model()
    context = descriptor(kind)["context"]
    data = dict(defaults.kind_properties(kind))
    data.update(defaults.kind_constants(kind))
    data.update({
        "name": name,
        "uuid": uuid or det_uuid(kind, name),
        "synonym": (languages.items(
                        "Макет" if kind == "CommonTemplate" else name)
                    if synonym is None
                    else languages.expand_items(synonym)),
        "generatedTypes": generated_types(kind, name, marker, model),
        "standardAttributes": standard_attributes(kind),
        "standardTabularSections":
            defaults.standard_tabular_sections(kind),
        "xmlVersion": xml_version,
    })
    if "classId" in data:
        data.setdefault("objectId",
                        det_uuid("%s.ContainedObject" % kind, name))
    for key in LIST_KEYS:
        data.setdefault(key, [])
    for key in list(data):
        if key.startswith(("default", "auxiliary")) and key.endswith("Form"):
            data.setdefault(key, "")
    for key in ("commandParameterType", "type", "formType", "templateType",
                "rootURL", "namespace", "descriptorFileName", "comment"):
        data.setdefault(key, "")
    # Уникальные служебные поля: два сервиса с одним URL/именем публикации
    # платформа не принимает.
    if kind == "HTTPService":
        data["rootURL"] = name.lower()
    elif kind == "WebService":
        data["namespace"] = "urn:matrix:%s" % name.lower()
        data["descriptorFileName"] = name.lower() + ".1cws"
    for key, value in (children or {}).items():
        data[key] = value
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    item.setdefault("xmlVersion", xml_version)
    # Дети могли быть собраны до включения контекста версии (служебные
    # объекты в CLI): дозаполняем умолчания новых свойств; если модель
    # версии их не знает, modelfilter удалит их из XML.
    for item in data.get("enumValues") or []:
        if isinstance(item, dict) and not item.get("color"):
            item["color"] = defaults.kind_properties(
                "EnumValue").get("color", "")
    form_props = defaults.kind_properties("Form")
    for item in data.get("forms") or []:
        if not isinstance(item, dict):
            continue
        for key in ("useInInterfaceCompatibilityMode",
                    "usingInInterfaceCompatibilityMode"):
            if not item.get(key):
                camel = key[0].lower() + key[1:]
                item[key] = form_props.get(camel, "")
    return {context: data}


def apply_xml_version(text: str, xml_version: str = "2.20") -> str:
    """Подставить формат выгрузки и его пространства имён в готовый XML."""
    return textio.format_version(text, xml_version)


def render_object(kind: str, name: str, uuid: str | None = None,
                  synonym: list | None = None,
                  marker: str | None = None,
                  children: dict | None = None,
                  xml_version: str | None = None, model=None) -> str:
    xml_version = xml_version or versioning.current()
    template = "%s_template.xml" % kind
    try:
        with versioning.use(xml_version):
            text = template_set(paths.TEMPLATES).render(
                template, object_data(kind, name, uuid, synonym, marker,
                                      children, xml_version, model))
            text = filter_model(text, model or versioning.current_model(),
                                kind=kind)
        return apply_xml_version(text, xml_version)
    except TemplateError as error:
        raise GenerateError(str(error)) from error


def child_template(parent_kind: str, child_kind: str) -> str:
    """Шаблон ребёнка: `<Вид><Child>_template.xml`, иначе `<Child>_template.xml`."""
    templates = template_set(paths.TEMPLATES).partials
    prefixes = [parent_kind]
    alias = (descriptors().get(parent_kind) or {}).get("childTemplatePrefix")
    if alias and alias != parent_kind:
        prefixes.append(alias)
    for prefix in prefixes:
        name = "%s%s_template.xml" % (prefix, child_kind)
        if name in templates:
            return name
    name = "%s_template.xml" % child_kind
    if name in templates:
        return name
    raise GenerateError("нет шаблона ребёнка %s.%s" % (parent_kind, child_kind))


def render_child(parent_kind: str, child_kind: str, data: dict,
                 xml_version: str | None = None, model=None) -> str:
    """Отрендерить объявление ребёнка по его шаблону."""
    import re

    xml_version = xml_version or versioning.current()
    name = child_template(parent_kind, child_kind)
    text = template_set(paths.TEMPLATES).partials[name]
    root = re.search(r"\{\{(\w+)\.", text)
    context = root.group(1) if root else child_kind.lower()
    data = dict(data)
    data.setdefault("xmlVersion", xml_version)
    with versioning.use(xml_version):
        text = template_set(paths.TEMPLATES).render(name, {context: data})
        text = filter_model(text, model or versioning.current_model(),
                            kind=child_kind)
    return apply_xml_version(text, xml_version)


def has_template(kind: str) -> bool:
    """Есть ли у вида дескриптор и шаблон: без них вид не собрать."""
    if kind not in descriptors():
        return False
    own = paths.TEMPLATES / ("%s_template.xml" % kind)
    return own.is_file() or next(
        paths.TEMPLATES.rglob("%s_template.xml" % kind), None) is not None


def matrix(model, kind: str, base_name: str, limit: int | None = None,
           rules: dict | None = None, bodies: bool = False,
           xml_version: str = "2.20",
           excluded: list | None = None,
           config_name: str = "Конфигурация") -> list[tuple[dict, str]]:
    """Матрица вида или пустой список, если для вида нет шаблона.

    Пропуск диагностируется в `excluded`, а не падением: новая платформа
    может добавить вид раньше, чем для него появится шаблон.
    """
    if not has_template(kind):
        if excluded is not None:
            excluded.append({"kind": kind, "property": None,
                             "reason": "нет шаблона вида"})
        return []
    with versioning.use(xml_version), versioning.use_model(model):
        result = _matrix(model, kind, base_name, limit, rules, bodies,
                         config_name=config_name)
        if bodies or any(spec_writes_form_or_body(spec)
                         for spec, _ in result):
            from . import form_model

            form_model.require_complete()
        return result


def _matrix(model, kind: str, base_name: str, limit: int | None = None,
            rules: dict | None = None,
            bodies: bool = False,
            config_name: str = "Конфигурация") -> list[tuple[dict, str]]:
    """Матрица: база + по варианту на значение свойства. Возвращает (спека, XML).

    `bodies=True` добавляет отдельные объекты-кейсы тел (`Ext/*`): тело
    пишется только у них, у остальных объектов матрицы тел нет.
    """
    from . import values
    from .cases import variants

    rules = rules or variants.load_rules()
    specs = variants.specs(model, kind, base_name, rules, limit)
    result = []
    for spec in specs:
        # Маркер кейса — в <Synonym>, как в исходном проекте: по нему вариант
        # отличается без разбора имени файла.
        children = dict(spec.get("children") or {})
        if spec.get("type"):
            children["type"] = spec["type"]
        text = render_object(
            kind, spec["name"], uuid=spec["uuid"],
            synonym=languages.items(spec["marker"]),
            marker=spec["marker"], children=children or None)
        if spec["property"]:
            if rules.get("platformCases"):
                text = variants.use_alias(text, spec["property"],
                                          rules["aliases"].get(kind, {}))
            text = values.apply_overrides(text, [
                override if isinstance(override, dict)
                else {"property": override[0], "value": override[1]}
                for override in spec.get("overrides", [])])
            # Значение переопределения пишется после первичной фильтрации;
            # совместимость перечислений и свойств модели нужна и для него.
            text = filter_model(text, model or versioning.current_model(),
                                kind=kind)
        # Путь поля в связях выбора зависит от имени объекта, которое
        # известно только здесь.
        text = text.replace(values.OWNER_TOKEN, spec["name"])
        if spec.get("predefined"):
            body = template_set(paths.TEMPLATES).render(
                "Predefined_template.xml",
                {"predefined": spec["predefined"]}).rstrip("\r\n")
            spec = dict(spec)
            spec["extra_files"] = {"Ext/Predefined.xml": body}
        if spec.get("form_name"):
            from . import children as child_data
            from .bodies import forms

            form = child_data.child_data("Form", spec["form_name"], kind,
                                         spec["name"])
            metadata = render_child(kind, "Form", form)
            body = forms.base(kind, spec["name"], "empty")
            spec = dict(spec)
            files = dict(spec.get("extra_files") or {})
            files["Forms/%s.xml" % spec["form_name"]] = metadata
            files["Forms/%s/Ext/Form.xml" % spec["form_name"]] = body
            files["Forms/%s/Ext/Form/Module.bsl" % spec["form_name"]] = \
                forms.module_text(spec["form_name"])
            spec["extra_files"] = files
        result.append((spec, text))
    result.extend(_child_matrix(model, kind, base_name, rules, limit))
    if bodies:
        from .cases import bodies as body_cases

        if rules.get("platformCases") and values.all_values():
            _attach_template_bodies(result)
        for spec in body_cases.matrix_specs(model, kind, base_name,
                                             config_name=config_name):
            text = render_object(
                kind, spec["name"], uuid=spec["uuid"],
                synonym=languages.items(spec["marker"]),
                marker=spec["marker"], children=spec.get("children"))
            if spec.get("overrides"):
                from . import values

                normalized = [
                    item if isinstance(item, dict)
                    else {"property": item[0], "value": item[1]}
                    for item in spec["overrides"]]
                text = values.apply_overrides(text, normalized)
            result.append((spec, text))
    return result


def _attach_template_bodies(cases):
    """Для типов без продюсера проверяем только декларацию макета."""
    from .bodies import templates
    from .cases import children

    supported = {"SpreadsheetDocument", *templates.template_types()}
    for spec, _ in cases:
        if spec.get("property") not in ("TemplateType", "Template.TemplateType"):
            continue
        template_type = spec["synonym"]["value"]
        if template_type not in supported:
            continue
        name = spec["name"]
        prefix = ""
        if spec["property"] == "Template.TemplateType":
            name = children.child_name("Template")
            prefix = "Templates/%s/" % name
        files = templates.template_files(template_type, name=name)
        spec.setdefault("extra_files", {}).update(
            (prefix + path, body) for path, body in files.items())


def _child_matrix(model, kind: str, base_name: str, rules, limit):
    """Варианты свойств детей: ребёнок рендерится внутри родителя.

    Имя родителя выводится из uuid кейса (как в исходнике): каждый вариант —
    отдельный объект, отличается от базового ребёнка только свойством.
    """
    from . import children as child_data
    from . import values
    from .cases import children as child_cases
    from .cases import variants as variant_cases

    result = []
    order = getattr(model, "child_object_order", lambda name: [])
    for child_kind in order(kind):
        if child_kind not in child_data.LISTS:
            continue
        # Форма без тела не грузится; макет теперь получает тело табличного
        # документа, поэтому остаётся в матрице.
        if child_kind == "Form":
            continue
        try:
            cases = child_cases.specs(model, kind, child_kind,
                                      parent_name=base_name, rules=rules,
                                      limit=limit)
        except (KeyError, ValueError, GenerateError):
            continue
        for case in cases:
            parent = "%s_%s" % (kind, case["uuid"].replace("-", "")[:32])
            # Регистру нужен ресурс, даже когда вариант проверяет реквизит:
            # без `minimalChildren` платформа отвергает объект.
            extra = variant_cases._minimal_children(kind, parent, rules)
            text = child_cases.render(kind, parent, case, extra=extra,
                                      scoped=rules.get("platformCases", False))
            spec = dict(case)
            spec.update({"kind": kind, "name": parent,
                         "parent_name": parent,
                         "uuid": det_uuid(kind, parent)})
            if child_kind == "Command":
                from .bodies import files as body_files

                module = body_files.settings()["external"]["module"].format(
                    property="CommandModule", kind=kind,
                    name="%s.%s" % (parent, case["name"]))
                spec["extra_files"] = {
                    "Commands/%s/Ext/CommandModule.bsl" % case["name"]: module}
            elif child_kind == "Template":
                data = child_data.child_data("Template", case["name"], kind,
                                             parent)
                if case["property"] == "TemplateType":
                    data["templateType"] = values.describe(case["value"])
                spec["extra_files"] = {
                    "Templates/%s.xml" % case["name"]: render_child(
                        kind, "Template", data),
                }
                if data["templateType"] == "SpreadsheetDocument":
                    path = "Templates/%s/Ext/Template.xml" % case["name"]
                    spec["extra_files"][path] = (
                        paths.BODIES / "sheets" / "Template_Spreadsheet.xml"
                    ).read_text(encoding="utf-8-sig")
            if case["property"]:
                spec["property"] = "%s.%s" % (child_kind, case["property"])
                spec["synonym"] = {
                    "kind": kind, "property": spec["property"],
                    "value": values.describe(case["value"]),
                    "role": "child"}
            result.append((spec, text))
    result.extend(_tabular_attribute_matrix(model, kind, rules, limit))
    result.extend(_nested_chain_matrix(model, kind, rules, limit))
    result.extend(_eds_matrix(model, kind, rules, limit))
    result.extend(_self_path_matrix(model, kind, rules))
    if kind == "CalculationRegister":
        from .cases import recalculations

        for spec in recalculations.specs(model, kind, rules, limit):
            text = spec.pop("parent_text")
            result.append((spec, text))
    return result


def _self_path_matrix(model, kind: str, rules):
    """Ссылки на собственные макеты (Report.MainDataCompositionSchema)."""
    from .cases import nested

    result = []
    for case in nested.self_path_specs(model, kind, rules):
        parent = "%s_%s" % (kind, case["uuid"].replace("-", "")[:32])
        text, files = nested.self_path_render(kind, parent, case)
        spec = dict(case)
        spec.update({"kind": kind, "name": parent, "parent_name": parent,
                     "extra_files": files or None})
        result.append((spec, text))
    return result


def _eds_matrix(model, kind: str, rules, limit):
    """Дети ExternalDataSource: вложенные файлы таблиц, кубов, полей."""
    if kind != "ExternalDataSource":
        return []
    from .cases import eds

    result = []
    for case in eds.specs(model, rules, limit):
        parent = "%s_%s" % (kind, case["uuid"].replace("-", "")[:32])
        text, files = eds.render(parent, case)
        spec = dict(case)
        spec.update({"kind": kind, "name": parent, "parent_name": parent,
                     "extra_files": files})
        result.append((spec, text))
    return result


def _nested_chain_matrix(model, kind: str, rules, limit):
    from .cases import nested

    result = []
    for case in nested.nested_chain_specs(model, kind, rules, limit):
        parent = "%s_%s" % (kind, case["uuid"].replace("-", "")[:32])
        text = nested.nested_chain_render(kind, parent, case, rules)
        spec = dict(case)
        spec.update({"kind": kind, "name": parent, "parent_name": parent})
        result.append((spec, text))
    return result


def _tabular_attribute_matrix(model, kind: str, rules, limit):
    """Реквизиты ТЧ: второй уровень, путь правки — ТЧ → реквизит."""
    from .cases import nested

    result = []
    for case in nested.tabular_attribute_specs(model, kind, rules, limit):
        parent = "%s_%s" % (kind, case["uuid"].replace("-", "")[:32])
        text = nested.render(kind, parent, case, rules)
        spec = dict(case)
        spec.update({"kind": kind, "name": parent, "parent_name": parent})
        result.append((spec, text))
    return result


def collection_of(kind: str) -> str:
    return descriptor(kind)["collection"]


def spec_writes_form_or_body(spec: dict) -> bool:
    """Спецификация матрицы создаёт файл формы или внешнего тела."""
    return bool(spec.get("form_name") or spec.get("extra_files"))


def object_writes_bodies(model, kind: str, *, external: bool = False,
                         extra_files: dict | None = None,
                         children: dict | None = None) -> bool:
    """Сборка объекта создаст файл формы или внешнего тела."""
    if extra_files or (children or {}).get("forms"):
        return True
    if not external:
        return False
    from .bodies import files as body_files

    return bool(body_files.external_properties(model, kind))


def _require_complete_form_model(model):
    from . import form_model

    with versioning.use_model(model):
        form_model.require_complete()


def build_object(kind: str, name: str, dst, model=None, version: str | None = None,
                 uuid: str | None = None, synonym: list | None = None,
                 marker: str | None = None, children: dict | None = None,
                 overrides=None, extra_files: dict | None = None,
                 xml_version: str = "2.20", **options) -> list:
    """Собрать объект и внешние файлы в дерево выгрузки."""
    with versioning.use(xml_version):
        return _build_object(
            kind, name, dst, model=model, version=version, uuid=uuid,
            synonym=synonym, marker=marker, children=children,
            overrides=overrides, extra_files=extra_files,
            xml_version=xml_version, **options)


def _build_object(kind: str, name: str, dst, model=None, version: str | None = None,
                  uuid: str | None = None, synonym: list | None = None,
                  marker: str | None = None, children: dict | None = None,
                  overrides=None, extra_files: dict | None = None,
                  xml_version: str = "2.20", **options) -> list:
    """Реализация `build_object` под активным форматом выгрузки.

    Тела (`Ext/*`) по умолчанию не пишутся: они задаются спецификацией кейса
    (`extra_files`) или явным `external=True` (команда `gen build --bodies`).
    Иначе каждый объект матрицы тащил бы пустые модули/справку, которые не
    участвуют в дельте.
    """
    from . import bodies
    from .model import platform, xdto

    external = options.pop("external", False)
    if model is None:
        binary = platform.find(version)
        model = xdto.XDToModel.from_platform_bin(binary)
    if external or extra_files or (children or {}).get("forms"):
        _require_complete_form_model(model)
    text = render_object(kind, name, uuid=uuid, synonym=synonym, marker=marker,
                         children=children, xml_version=xml_version,
                         model=model)
    if overrides:
        from . import values

        # Дельты приходят из матрицы как пары `(свойство, значение)` или
        # готовые словари; `xr:OWNER` в ссылках заменяется именем объекта —
        # так же, как это делал `write_overrides` при правке на диске.
        normalized = [item if isinstance(item, dict)
                      else {"property": item[0], "value": item[1]}
                      for item in overrides]
        text = values.apply_overrides(text, normalized)
        text = text.replace(values.OWNER_TOKEN, name)
    root = Path(dst)
    file = root / collection_of(kind) / ("%s.xml" % name)
    textio.write_xml(file, text)
    written = [file]
    if external:
        # Поля индекса — реальные реквизиты/измерения/ресурсы объекта, если
        # они известны сборщику; иначе продюсер возьмёт поле из данных.
        index_fields = [
            item["name"] for key in ("attributes", "dimensions", "resources")
            for item in (children or {}).get(key) or []
            if isinstance(item, dict) and item.get("name")]
        options.setdefault("index_fields", index_fields or None)
        # Обычная форма хранится как `Ext/Form.bin`, управляемая — как
        # `Ext/Form.xml`: формат тела задаёт `FormType`, а не вид объекта.
        if "<FormType>Ordinary</FormType>" in text:
            options.setdefault("form_type", "Ordinary")
        written.extend(bodies.build(model, kind, name, file.with_suffix(""),
                                    **options))
    # Вложенные объекты (Tables/, Cubes/<K>/DimensionTables/) приходят
    # готовыми телами матрицы, а не из модели — писать их должен сам сборщик.
    for relative, body in (extra_files or {}).items():
        target = file.with_suffix("") / relative
        if isinstance(body, bytes):
            textio.write_binary(target, body)
        else:
            textio.write_body(target, body)
        written.append(target)
    # Формы, объявленные в `<ChildObjects>`, живут отдельными файлами:
    # без них платформа отвергает импорт («Файл объекта не существует»).
    for form in (children or {}).get("forms") or []:
        form_name = (form or {}).get("name")
        if not form_name:
            continue
        metadata = file.with_suffix("") / "Forms" / ("%s.xml" % form_name)
        form_text = None
        if not metadata.exists():
            form_text = render_child(kind, "Form", form, xml_version,
                                     model=model)
            textio.write_xml(metadata, form_text)
            written.append(metadata)
        if form_text is None:
            form_text = metadata.read_text(encoding="utf-8-sig")
        # Формат тела задаёт `FormType`: у обычной формы это `Form.bin`,
        # у управляемой — `Form.xml`. Лишний файл платформа отбрасывает,
        # и он расходится с её выгрузкой.
        ordinary = "<FormType>Ordinary</FormType>" in form_text
        body = file.with_suffix("") / "Forms" / form_name / "Ext" / (
            "Form.bin" if ordinary else "Form.xml")
        if not body.exists():
            if ordinary:
                from .bodies import files as body_files

                _, data = body_files.form_asset("Ordinary", kind)
                textio.write_binary(body, data)
            else:
                from .bodies import forms as form_bodies

                textio.write_xml(body, form_bodies.base(kind, name, "empty"))
            written.append(body)
    return written


DEFAULT_LANGUAGE = "Русский"


@lru_cache(maxsize=None)
def _child_order_rules() -> dict:
    path = paths.DATA / "kinds" / "child_order.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _child_order(xml_version: str, model=None) -> list[str]:
    from . import schema

    # Порядок выгрузки — данные версии; снят с платформенного экспорта.
    version_file = (paths.DATA / "kinds" / "child_order"
                    / (xml_version + ".json"))
    if version_file.is_file():
        order = json.loads(version_file.read_text(encoding="utf-8"))["order"]
        child_order = getattr(model, "child_object_order", None)
        if child_order is not None:
            allowed = set(child_order("Configuration"))
            order = [kind for kind in order if kind in allowed]
            order += [kind for kind in allowed if kind not in order]
        return order
    child_order = getattr(model, "child_object_order", None)
    if child_order is not None:
        allowed = child_order("Configuration")
        canonical_path = (paths.DATA / "kinds" / "child_order"
                          / "2.22.json")
        if allowed and canonical_path.is_file():
            canonical = json.loads(
                canonical_path.read_text(encoding="utf-8"))["order"]
            allowed_set = set(allowed)
            order = [kind for kind in canonical if kind in allowed_set]
            order += [kind for kind in allowed if kind not in order]
            return order
    path = paths.DATA / "schema" / (xml_version + ".json")
    if not path.is_file():
        # Молчаливый входной порядок платформа может отвергнуть: лучше явно.
        raise GenerateError("нет схемы выгрузки %s: %s" % (xml_version, path))
    order = schema.kind_child_order(schema.load(path), "Configuration")
    rules = _child_order_rules()
    # Полный порядок снят с выгрузки платформы: схема 2.20 ставит новые
    # виды не туда (Bot/WebSocketClient), а платформа — на свои места.
    canonical = rules.get("order") or []
    if canonical and set(canonical) == set(order):
        return list(canonical)
    result = list(order)
    for kind, anchor in (rules.get("after") or {}).items():
        if kind in result and anchor in result:
            result.remove(kind)
            result.insert(result.index(anchor) + 1, kind)
    return result


def resolve_kinds(kind: str | None, model=None,
                  xml_version: str = "2.20") -> list[str]:
    """Единый выбор видов для режимов `matrix` и `pair`.

    `None`/`all` — все корневые виды формата; иначе ровно один вид.
    `--kind` — фильтр, а не отдельный режим.
    """
    if not kind or str(kind).strip().lower() == "all":
        return _child_order(xml_version, model)
    return [str(kind).strip()]


def _declarations(objects, xml_version: str, model=None) -> str:
    order = _child_order(xml_version, model)
    position = {kind: index for index, kind in enumerate(order)}
    unknown = sorted({kind for kind, _ in objects if kind not in position})
    if unknown:
        raise GenerateError("нет в ConfigurationChildObjects: %s"
                            % ", ".join(unknown))
    # Дедупликация обязательна: повтор `--object` иначе даёт два объявления.
    items = sorted(set(objects), key=lambda item: (position[item[0]], item[1]))
    # Отступ даёт шаблон (`{{{configuration.childObjects}}}` стоит на 3 таба):
    # абсолютные табы здесь сложились бы с отступом вставки.
    return "".join("<%s>%s</%s>\n" % (kind, name, kind)
                   for kind, name in items)


def build_configuration(dst, objects, name: str = "Конфигурация",
                        model=None, version: str | None = None,
                        xml_version: str = "2.20", language: str = DEFAULT_LANGUAGE,
                        uuid: str | None = None, object_uuids: dict | None = None,
                        object_synonyms: dict | None = None,
                        object_markers: dict | None = None,
                        object_children: dict | None = None,
                        object_options: dict | None = None,
                        object_files: dict | None = None,
                        object_overrides: dict | None = None,
                        failures: list | None = None,
                        compatibility_mode: str | None = None,
                        extension_compatibility_mode: str | None = None,
                        **options) -> list:
    """Собрать дерево выгрузки: корень, язык, объекты и их тела.

    `object_overrides` — дельты по объекту (`{(вид, имя): overrides}`);
    применяются при рендере, до записи (см. `build_object`). Если передан
    `failures`, отказ правки (нет узла в шаблоне) не прерывает сборку:
    запись `{"kind", "name", "reason"}` складывается туда, объект не
    пишется, и вызывающий исключает кейс.
    """
    with versioning.use(xml_version):
        return _build_configuration(
            dst, objects, name=name, model=model, version=version,
            xml_version=xml_version, language=language, uuid=uuid,
            object_uuids=object_uuids, object_synonyms=object_synonyms,
            object_markers=object_markers, object_children=object_children,
            object_options=object_options, object_files=object_files,
            object_overrides=object_overrides, failures=failures,
            compatibility_mode=compatibility_mode,
            extension_compatibility_mode=extension_compatibility_mode,
            **options)


def write_languages(root: Path, xml_version: str, model=None,
                    codes=None, single_name: str | None = None
                    ) -> tuple[list[tuple[str, str]], str, list[Path]]:
    """Записать `Languages/*.xml` и вернуть декларации и основной язык."""
    languages_dir = root / "Languages"
    written: list[Path] = []
    if single_name is not None:
        entries = [(single_name, "ru", [{"lang": "ru", "content": single_name}])]
    else:
        active = tuple(codes) if codes is not None else languages.current()
        entries = [
            (languages.info(code)["name"], code,
             languages.language_synonym(code, active))
            for code in active
        ]
    for lang_name, lang_code, synonym in entries:
        text = filter_model(apply_xml_version(
            template_set(paths.TEMPLATES).render(
                "Language_template.xml", {"language": {
                    "uuid": det_uuid("Language", lang_name),
                    "name": lang_name,
                    "synonym": synonym,
                    "languageCode": lang_code}}),
            xml_version), model)
        target = languages_dir / ("%s.xml" % lang_name)
        textio.write_xml(target, text)
        written.append(target)
    declarations = [("Language", name) for name, _, _ in entries]
    return declarations, entries[0][0], written


def _build_configuration(dst, objects, name: str = "Конфигурация",
                         model=None, version: str | None = None,
                         xml_version: str = "2.20",
                         language: str = DEFAULT_LANGUAGE,
                         uuid: str | None = None, object_uuids: dict | None = None,
                         object_synonyms: dict | None = None,
                         object_markers: dict | None = None,
                         object_children: dict | None = None,
                         object_options: dict | None = None,
                         object_files: dict | None = None,
                         object_overrides: dict | None = None,
                         failures: list | None = None,
                         compatibility_mode: str | None = None,
                         extension_compatibility_mode: str | None = None,
                         **options) -> list:
    """Реализация `build_configuration` под активным форматом выгрузки."""
    from .model import platform, xdto

    if model is None:
        model = xdto.XDToModel.from_platform_bin(platform.find(version))
    root = Path(dst)
    objects = list(dict.fromkeys(objects))
    single_name = language if language != DEFAULT_LANGUAGE else None
    active = languages.current()
    if single_name is not None:
        lang_decls = [("Language", single_name)]
        default_lang = single_name
    else:
        lang_decls = [("Language", languages.info(code)["name"])
                      for code in active]
        default_lang = languages.info(active[0])["name"]
    declarations = _declarations([*lang_decls, *objects], xml_version, model)
    from .model import versions as version_data

    default_compat, default_extension = version_data.compatibility(xml_version)
    if compatibility_mode is None:
        compatibility_mode = default_compat
    if extension_compatibility_mode is None:
        extension_compatibility_mode = default_extension
    configuration = defaults.configuration(
        name=name, uuid=uuid, child_objects=declarations,
        compatibility_mode=compatibility_mode,
        extension_compatibility_mode=extension_compatibility_mode,
        default_language=("Language." + default_lang
                          if single_name is not None or not languages.is_default(active)
                          else None),
        model=model)
    # Поля расширения пишутся только для конфигурации-расширения; обычная
    # конфигурация их не содержит ни в 2.20, ни в 2.21.
    configuration["hasExtensionProperties"] = False
    text = filter_model(apply_xml_version(
        template_set(paths.TEMPLATES).render(
            "Configuration_template.xml", {"configuration": configuration}),
        xml_version), model, kind="Configuration")
    root.mkdir(parents=True, exist_ok=True)
    textio.write_xml(root / "Configuration.xml", text)
    _, _, lang_files = write_languages(
        root, xml_version, model=model, codes=active, single_name=single_name)
    written = [root / "Configuration.xml", *lang_files]
    for kind, object_name in objects:
        extra = dict(options)
        extra.update((object_options or {}).get((kind, object_name)) or {})
        children = (object_children or {}).get((kind, object_name))
        if children is None:
            from .cases import variants

            children = variants._minimal_children(
                kind, object_name, variants.load_rules()) or None
        try:
            written.extend(build_object(
                kind, object_name, root, model=model,
                uuid=(object_uuids or {}).get((kind, object_name)),
                synonym=(object_synonyms or {}).get((kind, object_name)),
                marker=(object_markers or {}).get((kind, object_name)),
                children=children,
                overrides=(object_overrides or {}).get((kind, object_name)),
                extra_files=(object_files or {}).get((kind, object_name)),
                xml_version=xml_version, **extra))
        except ValuesError as error:
            # Дельта не легла в шаблон: объект не пишется вовсе, чтобы на
            # стороне не осталось файла без объявленной правки.
            if failures is None:
                raise
            failures.append({"kind": kind, "name": object_name,
                             "reason": str(error)})
    return written
