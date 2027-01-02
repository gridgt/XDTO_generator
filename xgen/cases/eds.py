"""Дети ExternalDataSource: таблицы, кубы, таблицы измерений и поля.

В выгрузке это не inline-дети, а отдельные файлы:
`Tables/<T>.xml`, `Cubes/<C>.xml`,
`Cubes/<C>/DimensionTables/<DT>.xml`. Поэтому матрица возвращает не только
текст родителя, но и тела вложенных объектов.

Свойства называются как в эталоне: `Table.<prop>`, `Table.Field.<prop>`,
`Cube.<prop>`, `Cube.DimensionTable.<prop>`, `Cube.DimensionTable.Field.<prop>`,
`Function.<prop>`.
"""

from __future__ import annotations

import json

from .. import children, generate, identity, languages, paths, values, versioning
from ..bodies import files as body_files
from ..render import det_uuid, template_set
from . import variants

TABLE = "Table_1"
CUBE = "Cube_1"
DIMTABLE = "DimensionTable_1"
DIMENSION = "Dimension_1"
RESOURCE = "Resource_1"
FUNCTION = "Function_1"
FIELD = "Field_1"

# Свойства-пути EDS: значение — путь к полю, а не стандартный реквизит вида.
EDS_PATH_PROPS = {"KeyFields", "InputByString", "DataLockFields",
                  "PresentationField", "ParentField", "DataVersionField"}


def _text(template: str) -> str:
    return template_set(paths.TEMPLATES).partials.get(template, "")


def _present(text: str, prop) -> bool:
    import re

    if re.search(r"<(?:xr:)?%s\b" % re.escape(prop.name), text):
        return True
    key = r"\{\{\{?\s*\w+\.%s\s*\}\}\}?" % re.escape(values.camel(prop.name))
    return re.search(key, text) is not None


def _field(kind: str, owner: str, name: str = FIELD) -> dict:
    data = children.child_data("Field", name, kind, owner)
    data["synonym"] = languages.items("Поле update DBCfg")
    data["type"] = values.fragment("string_type")
    data["fillValue"] = '<FillValue xsi:type="xs:string"/>'
    # Поле EDS обязано иметь имя в источнике данных.
    data["nameInDataSource"] = "UpdateDBCfg"
    return data


def _generated(kind: str, owner: str, name: str) -> list[dict]:
    """Типы вложенного объекта: имя включает владельца, иначе дубли."""
    result = []
    for prefix, category in generate.descriptor_roles(kind):
        result.append({
            "name": "%s.%s.%s" % (prefix, owner, name),
            "category": category,
            "typeId": det_uuid(prefix, "%s.%s.TypeId" % (owner, name)),
            "valueId": det_uuid(prefix + ".Value", "%s.%s" % (owner, name)),
        })
    return result


def _table_data(eds: str) -> dict:
    data = generate.object_data("Table", TABLE)["table"]
    # uuid вложенного объекта обязан зависеть от владельца: иначе платформа
    # схлопывает таблицы разных EDS в одну.
    data["uuid"] = det_uuid("Table", "%s.%s" % (eds, TABLE))
    data["generatedTypes"] = _generated("Table", eds, TABLE)
    field = _field("Table", "%s.%s" % (eds, TABLE))
    data.update({
        "nameInDataSource": "UpdateDBCfg",
        "expressionInDataSource": "UpdateDBCfg",
        "fields": [field],
        "keyFields": ["ExternalDataSource.%s.Table.%s.Field.%s"
                      % (eds, TABLE, FIELD)],
        "inputByString": [],
        "presentationField": "", "parentField": "",
        "defaultObjectForm": "", "defaultRecordForm": "",
        "defaultListForm": "", "defaultChoiceForm": "",
    })
    return data


def _cube_data(eds: str) -> dict:
    data = generate.object_data("Cube", CUBE)["cube"]
    data["uuid"] = det_uuid("Cube", "%s.%s" % (eds, CUBE))
    data["generatedTypes"] = _generated("Cube", eds, CUBE)
    data.update({
        "nameInDataSource": "UpdateDBCfg",
        "expressionInDataSource": "UpdateDBCfg",
        "dimensionTables": [{"name": DIMTABLE}],
        "dimensions": [], "resources": [],
        "defaultRecordForm": "", "defaultListForm": "",
        "defaultChoiceForm": "",
    })
    return data


def _dimtable_data(eds: str) -> dict:
    data = generate.object_data("DimensionTable", DIMTABLE)["dimensionTable"]
    data["uuid"] = det_uuid("DimensionTable",
                            "%s.%s.%s" % (eds, CUBE, DIMTABLE))
    data["generatedTypes"] = _generated("DimensionTable",
                                        "%s.%s" % (eds, CUBE), DIMTABLE)
    data.update({
        "nameInDataSource": "UpdateDBCfg",
        "expressionInDataSource": "UpdateDBCfg",
        "fields": [_field("DimensionTable",
                          "%s.%s.%s" % (eds, CUBE, DIMTABLE))],
        "inputByString": [],
        "presentationField": "",
        "defaultObjectForm": "", "defaultRecordForm": "",
        "defaultListForm": "", "defaultChoiceForm": "",
    })
    return data


TABLE_FORM = "ФормаТаблицы"
CUBE_FORM = "ФормаКуба"
DIMTABLE_FORM = "ФормаТаблицыИзмерения"
TABLE_TEMPLATE = "МакетТаблицы"
CUBE_TEMPLATE = "МакетКуба"
DIMTABLE_TEMPLATE = "МакетТаблицыИзмерения"


def _form_files(files: dict, parent_kind: str, parent_data: dict,
                parent_path: str, owner: str, form_name: str,
                prop: str, value) -> None:
    parent_data["forms"] = [{"name": form_name}]
    files[parent_path] = generate.render_child(
        "ExternalDataSource", parent_kind, parent_data)
    child = _form_data(parent_kind, owner, form_name)
    child_text = generate.render_child(parent_kind, "Form", child)
    child_text = values.write_in_properties(child_text, prop, value)
    # Значение варианта записывается после фильтрации; для старых форматов
    # повторно применяем совместимость перечислений (`UsePurposes`).
    child_text = generate.filter_model(child_text,
                                       versioning.current_model(),
                                       kind="Form")
    form_type = ("Ordinary" if prop == "FormType"
                 and values.describe(value) == "Ordinary" else "Managed")
    asset, body = body_files.form_asset(form_type, parent_kind)
    suffix = ".bin" if asset.endswith(".bin") else ".xml"
    base = parent_path[:-4] if parent_path.endswith(".xml") else parent_path
    files[base + "/Forms/%s.xml" % form_name] = child_text
    files[base + "/Forms/%s/Ext/Form%s" % (form_name, suffix)] = body


def _template_files(files: dict, parent_kind: str, parent_data: dict,
                    parent_path: str, owner: str, template_name: str,
                    prop: str, value) -> None:
    parent_data["templates"] = [{"name": template_name}]
    files[parent_path] = generate.render_child(
        "ExternalDataSource", parent_kind, parent_data)
    child = _template_data(parent_kind, owner, template_name)
    child_text = generate.render_child(parent_kind, "Template", child)
    if prop == "TemplateType":
        child_text = values.write_in_properties(child_text, prop, value)
    template_type = (values.describe(value)
                     if prop == "TemplateType" else "SpreadsheetDocument")
    extension, body = _template_body(template_type)
    base = parent_path[:-4] if parent_path.endswith(".xml") else parent_path
    files[base + "/Templates/%s.xml" % template_name] = child_text
    files[base + "/Templates/%s/Ext/%s" % (template_name, extension)] = body


def _command_data(parent_kind: str, owner: str, name: str) -> dict:
    data = children.child_data("Command", name, parent_kind, owner)
    data["commandParameterType"] = ""
    return data


def _form_data(parent_kind: str, owner: str, name: str) -> dict:
    data = children.child_data("Form", name, parent_kind, owner)
    data["formType"] = "Managed"
    data["usePurposes"] = ["PlatformApplication"]
    # ExtendedPresentation не входит в состав Form; шаблон его не пишет.
    data["extendedPresentation"] = False
    return data


def _template_data(parent_kind: str, owner: str, name: str) -> dict:
    data = children.child_data("Template", name, parent_kind, owner)
    data["templateType"] = "SpreadsheetDocument"
    return data


def _template_body(template_type: str) -> tuple[str, bytes]:
    if template_type == "TextDocument":
        return "Template.txt", b"\xef\xbb\xbf"
    if template_type == "HTMLDocument":
        return "Template.html", b""
    if template_type == "BinaryData":
        return "Template.bin", b""
    body = (paths.BODIES / "sheets" / "Template_Spreadsheet.xml").read_bytes()
    return "Template.xml", body


def _dimension_data(eds: str) -> dict:
    owner = "%s.%s" % (eds, CUBE)
    data = children.child_data("Dimension", DIMENSION, "Cube", owner)
    data["uuid"] = det_uuid("Dimension", "%s.%s" % (owner, DIMENSION))
    # Измерение куба EDS типизируется определённым типом (или ссылкой
    # на таблицу измерений), а не примитивом: иначе «Не указан тип измерения».
    # 8.3.27/2.20 не принимает TypeSet/DefinedType в измерении куба:
    # допустим только ссылочный тип на таблицу измерений.
    data["type"] = (
        "<v8:Type>cfg:ExternalDataSourceCubeDimensionTableRef.%s.%s.%s</v8:Type>"
        % (eds, CUBE, DIMTABLE))
    data["fillValue"] = '<FillValue xsi:nil="true"/>'
    # До 2.17 платформа не пишет FillFromFillingValue/FillValue у измерения
    # куба со ссылочным типом на таблицу измерений.
    data["showFillFields"] = versioning.at_least(versioning.current(),
                                                 "2.17")
    data["choiceParameterLinks"] = []
    return data


def _resource_data(eds: str) -> dict:
    owner = "%s.%s" % (eds, CUBE)
    data = children.child_data("Resource", RESOURCE, "Cube", owner)
    data["uuid"] = det_uuid("Resource", "%s.%s" % (owner, RESOURCE))
    data["type"] = values.fragment("string_type")
    data["nameInDataSource"] = "UpdateDBCfg"
    data["choiceParameterLinks"] = []
    return data


def table_variant(eds_name: str, table: str = TABLE,
                  field: str = FIELD) -> dict:
    """Данные таблицы с другим именем (для кейса «один → два»)."""
    data = _table_data(eds_name)
    if table != TABLE:
        owner = "%s.%s" % (eds_name, table)
        data["name"] = table
        data["uuid"] = det_uuid("Table", owner)
        data["generatedTypes"] = _generated("Table", eds_name, table)
        data["fields"] = [_field("Table", owner, field)]
        data["keyFields"] = ["ExternalDataSource.%s.Table.%s.Field.%s"
                             % (eds_name, table, field)]
    return data


def cube_variant(eds_name: str, cube: str = CUBE) -> dict:
    """Данные куба с другим именем; без таблиц измерений."""
    data = _cube_data(eds_name)
    if cube != CUBE:
        data["name"] = cube
        data["uuid"] = det_uuid("Cube", "%s.%s" % (eds_name, cube))
        data["generatedTypes"] = _generated("Cube", eds_name, cube)
        data["dimensionTables"] = []
    return data


def refusal(spec: dict, version: str | None) -> dict | None:
    """В реестре хранится класс типа, в манифесте — конкретное значение."""
    if spec["eds_property"] != "Type":
        return None
    value = values.describe(spec["value"])
    if value.count("<v8:Type>") < 2:
        return None
    path = paths.DATA / "refused.json"
    rules = json.loads(path.read_text(encoding="utf-8"))["refused"]
    sample = versioning.sample_profile()
    if version and version == sample.get("platform_version"):
        rules.extend(sample.get("refused", []))
    for rule in rules:
        if (rule.get("platform_version", version) == version
                and rule["kind"] == spec["kind"] and rule["property"] == spec["property"]
                and rule["value"] == "composite"):
            return dict(rule, name=spec["name"], value=value)
    return None


def specs(model, rules: dict, limit: int | None = None) -> list[dict]:
    """Кейсы по свойствам Table/Cube/DimensionTable/Field/Function."""
    cap = (int(limit) if limit is not None
           else (None if values.all_values()
                 else int(rules.get("maxValuesPerProperty") or 6)))
    result = []

    def emit(model_kind: str, target: str, template: str,
             property_prefix: str, name_for_uuid: str):
        excluded = set((rules.get("excludedChildByKind") or {}).get(
            "ExternalDataSource", {}).get(model_kind, []))
        for prop in values.testable(model, model_kind, rules):
            if prop.name in excluded or not _present(template, prop):
                continue
            # Тип измерения куба — фиксированная ссылка на таблицу измерений,
            # пара «другой тип» платформой не поддерживается.
            if model_kind == "Dimension" and target == "Cube.Dimension" \
                    and prop.name == "Type":
                continue
            # В 8.3.27 измерение куба — только ссылка на таблицу измерений:
            # строковый FillValue не сохраняется, а FillFromFillingValue=true
            # валит импорт.
            if model_kind == "Dimension" and target == "Cube.Dimension" \
                    and prop.name in ("FillValue", "FillFromFillingValue"):
                continue


            # ExtendedPresentation не входит в состав Form (ошибка платформы).
            if model_kind == "Form" and prop.name == "ExtendedPresentation":
                continue
            if prop.name in EDS_PATH_PROPS and target in ("Table",
                                                          "Cube.DimensionTable"):
                domain = [{"attrs": {}, "inner": ""},
                          {"attrs": {}, "inner": "<xr:Field>field</xr:Field>"}]
            elif model_kind == "Template" and prop.name == "TemplateType":
                # Тип макета меняет расширение тела: проверяем два реальных.
                domain = [values.text("SpreadsheetDocument"),
                          values.text("TextDocument")]
            else:
                domain = variants._domain(model, target, name_for_uuid, prop,
                                          rules)
            if cap is not None:
                domain = domain[:cap]
            for raw in domain:
                value = raw
                style_type = None
                if isinstance(raw, tuple):
                    style_type, value = raw
                # Платформа хранит `-1` в беззнаковом поле как максимум
                # (`18446744073709551615`), а строковое значение —
                # с `xsi:type="xs:string"`.
                if prop.name == "LevelNumber" and values.describe(value) == "-1":
                    value = {"attrs": {}, "inner": "18446744073709551615"}
                if prop.name == "UnfilledParentValue":
                    inner = value.get("inner") if isinstance(value, dict) else ""
                    value = {"attrs": {"xsi:type": "xs:string"},
                             "inner": inner or ""}
                described = values.describe(value)
                property_name = "%s.%s" % (property_prefix, prop.name)
                case = identity.variant("ExternalDataSource", property_name,
                                        described, role="child")
                result.append({
                    "kind": "ExternalDataSource",
                    "name": case["name"], "uuid": case["uuid"],
                    "marker": case["marker"],
                    "property": property_name, "value": value,
                    "type": style_type,
                    "eds_target": target,
                    "eds_property": prop.name,
                    "synonym": {"kind": "ExternalDataSource",
                                "property": property_name,
                                "value": described, "role": "child"},
                })

    emit("Table", "Table", _text("Table_template.xml"), "Table", TABLE)
    emit("Field", "Table.Field", _text("TableField_template.xml"),
         "Table.Field", FIELD)
    emit("Cube", "Cube", _text("Cube_template.xml"), "Cube", CUBE)
    emit("Dimension", "Cube.Dimension", _text("CubeDimension_template.xml"),
         "Cube.Dimension", DIMENSION)
    emit("Resource", "Cube.Resource", _text("CubeResource_template.xml"),
         "Cube.Resource", RESOURCE)
    emit("Command", "Table.Command", _text("Command_template.xml"),
         "Table.Command", TABLE)
    emit("Command", "Cube.Command", _text("Command_template.xml"),
         "Cube.Command", CUBE)
    emit("Command", "Cube.DimensionTable.Command", _text("Command_template.xml"),
         "Cube.DimensionTable.Command", DIMTABLE)
    emit("Form", "Table.Form", _text("Form_template.xml"),
         "Table.Form", TABLE)
    emit("Form", "Cube.Form", _text("Form_template.xml"),
         "Cube.Form", CUBE)
    emit("Form", "Cube.DimensionTable.Form", _text("Form_template.xml"),
         "Cube.DimensionTable.Form", DIMTABLE)
    emit("Template", "Table.Template", _text("Template_template.xml"),
         "Table.Template", TABLE)
    emit("Template", "Cube.Template", _text("Template_template.xml"),
         "Cube.Template", CUBE)
    emit("Template", "Cube.DimensionTable.Template",
         _text("Template_template.xml"), "Cube.DimensionTable.Template",
         DIMTABLE)
    emit("DimensionTable", "Cube.DimensionTable",
         _text("DimensionTable_template.xml"), "Cube.DimensionTable", DIMTABLE)
    emit("Field", "Cube.DimensionTable.Field",
         _text("DimensionTableField_template.xml"),
         "Cube.DimensionTable.Field", FIELD)
    function = _text("ExternalDataSourceFunction_template.xml")
    for prop in values.testable(model, "Function", rules) if "Function" in model.kinds else []:
        if not _present(function, prop):
            continue
        domain = variants._domain(model, "Function", FUNCTION, prop, rules)
        if cap is not None:
            domain = domain[:cap]
        for raw in domain:
            described = values.describe(raw)
            property_name = "Function.%s" % prop.name
            case = identity.variant("ExternalDataSource", property_name,
                                    described, role="child")
            result.append({
                "kind": "ExternalDataSource", "name": case["name"],
                "uuid": case["uuid"], "marker": case["marker"],
                "property": property_name, "value": raw,
                "eds_target": "Function", "eds_property": prop.name,
                "synonym": {"kind": "ExternalDataSource",
                            "property": property_name,
                            "value": described, "role": "child"},
            })
    return result


def render(eds_name: str, spec: dict) -> tuple[str, dict]:
    """(текст родителя, {путь: тело}) с одной правкой в нужном ребёнке."""
    parent = generate.render_object(
        "ExternalDataSource", eds_name,
        children={"tables": [{"name": TABLE}],
                  "cubes": [{"name": CUBE}],
                  "functions": [{"uuid": det_uuid("Function", eds_name,
                                                  FUNCTION),
                                 "name": FUNCTION,
                                 "synonym": languages.items(FUNCTION),
                                 "type": values.fragment("string_type")}]})
    files = {}
    target = spec["eds_target"]
    prop = spec["eds_property"]
    value = spec["value"]
    if prop in EDS_PATH_PROPS and target in ("Table", "Cube.DimensionTable"):
        empty = values.describe(value) in ("", "empty")
        if empty:
            # Явно пустое свойство должно остаться `<KeyFields/>`, а не
            # подмениться путём к полю.
            value = {"attrs": {}, "inner": ""}
        else:
            if target == "Table":
                path = "ExternalDataSource.%s.Table.%s.Field.%s" % (
                    eds_name, TABLE, FIELD)
            else:
                path = ("ExternalDataSource.%s.Cube.%s.DimensionTable.%s.Field.%s"
                        % (eds_name, CUBE, DIMTABLE, FIELD))
            if prop in ("KeyFields", "InputByString", "DataLockFields"):
                value = values.field(path)
            else:
                value = values.text(path)
    if target == "Table":
        text = values.write_in_properties(
            generate.render_child("ExternalDataSource", "Table",
                                  _table_data(eds_name)), prop, value)
        # До 2.20 платформа при заполненном PresentationField сама
        # добавляет его в InputByString; в 2.20 этого уже не делает.
        if (prop == "PresentationField"
                and values.describe(value) not in ("", "empty")
                and not versioning.at_least(versioning.current(), "2.20")):
            path = "ExternalDataSource.%s.Table.%s.Field.%s" % (
                eds_name, TABLE, FIELD)
            text = values.write_in_properties(
                text, "InputByString", values.field(path))
        # При заполненном `ParentField` платформа хранит пустое
        # `UnfilledParentValue` типизированной строкой, а не `xsi:nil`.
        if prop == "ParentField" and values.describe(value) not in ("",
                                                                   "empty"):
            text = values.write_in_properties(
                text, "UnfilledParentValue",
                {"attrs": {"xsi:type": "xs:string"}, "inner": ""})
        files["Tables/%s.xml" % TABLE] = text
    elif target == "Table.Field":
        files["Tables/%s.xml" % TABLE] = values.write_in_child(
            generate.render_child("ExternalDataSource", "Table",
                                  _table_data(eds_name)),
            [{"tag": "Field", "name": FIELD}], prop, value)
    elif target == "Cube.DimensionTable.Field":
        files["Cubes/%s/DimensionTables/%s.xml" % (CUBE, DIMTABLE)] = \
            values.write_in_child(
                generate.render_child("ExternalDataSource", "DimensionTable",
                                      _dimtable_data(eds_name)),
                [{"tag": "Field", "name": FIELD}], prop, value)
    elif target == "Table.Command":
        data = _table_data(eds_name)
        data["commands"] = [_command_data("Table",
                                          "%s.%s" % (eds_name, TABLE),
                                          "Command_1")]
        text = values.write_in_child(
            generate.render_child("ExternalDataSource", "Table", data),
            [{"tag": "Command", "name": "Command_1"}], prop, value)
        files["Tables/%s.xml" % TABLE] = text
    elif target == "Cube.Command":
        data = _cube_data(eds_name)
        data["commands"] = [_command_data("Cube",
                                          "%s.%s" % (eds_name, CUBE),
                                          "Command_1")]
        text = values.write_in_child(
            generate.render_child("ExternalDataSource", "Cube", data),
            [{"tag": "Command", "name": "Command_1"}], prop, value)
        files["Cubes/%s.xml" % CUBE] = text
    elif target == "Cube.DimensionTable.Command":
        data = _dimtable_data(eds_name)
        data["commands"] = [_command_data(
            "DimensionTable",
            "%s.%s.%s" % (eds_name, CUBE, DIMTABLE), "Command_1")]
        text = values.write_in_child(
            generate.render_child("ExternalDataSource", "DimensionTable", data),
            [{"tag": "Command", "name": "Command_1"}], prop, value)
        files["Cubes/%s/DimensionTables/%s.xml" % (CUBE, DIMTABLE)] = text
    elif target == "Table.Form":
        _form_files(files, "Table", _table_data(eds_name),
                    "Tables/%s.xml" % TABLE,
                    "%s.%s" % (eds_name, TABLE), TABLE_FORM, prop, value)
    elif target == "Cube.Form":
        _form_files(files, "Cube", _cube_data(eds_name),
                    "Cubes/%s.xml" % CUBE,
                    "%s.%s" % (eds_name, CUBE), CUBE_FORM, prop, value)
    elif target == "Cube.DimensionTable.Form":
        _form_files(files, "DimensionTable", _dimtable_data(eds_name),
                    "Cubes/%s/DimensionTables/%s.xml" % (CUBE, DIMTABLE),
                    "%s.%s.%s" % (eds_name, CUBE, DIMTABLE),
                    DIMTABLE_FORM, prop, value)
    elif target == "Table.Template":
        _template_files(files, "Table", _table_data(eds_name),
                        "Tables/%s.xml" % TABLE,
                        "%s.%s" % (eds_name, TABLE), TABLE_TEMPLATE,
                        prop, value)
    elif target == "Cube.Template":
        _template_files(files, "Cube", _cube_data(eds_name),
                        "Cubes/%s.xml" % CUBE,
                        "%s.%s" % (eds_name, CUBE), CUBE_TEMPLATE,
                        prop, value)
    elif target == "Cube.DimensionTable.Template":
        _template_files(files, "DimensionTable", _dimtable_data(eds_name),
                        "Cubes/%s/DimensionTables/%s.xml" % (CUBE, DIMTABLE),
                        "%s.%s.%s" % (eds_name, CUBE, DIMTABLE),
                        DIMTABLE_TEMPLATE, prop, value)
    elif target == "Cube.Dimension":
        data = _cube_data(eds_name)
        data["dimensions"] = [_dimension_data(eds_name)]
        text = values.write_in_child(
            generate.render_child("ExternalDataSource", "Cube", data),
            [{"tag": "Dimension", "name": DIMENSION}], prop, value)
        files["Cubes/%s.xml" % CUBE] = text
    elif target == "Cube.Resource":
        data = _cube_data(eds_name)
        data["resources"] = [_resource_data(eds_name)]
        text = values.write_in_child(
            generate.render_child("ExternalDataSource", "Cube", data),
            [{"tag": "Resource", "name": RESOURCE}], prop, value)
        files["Cubes/%s.xml" % CUBE] = text
    elif target == "Cube":
        files["Cubes/%s.xml" % CUBE] = values.write_in_properties(
            generate.render_child("ExternalDataSource", "Cube",
                                  _cube_data(eds_name)), prop, value)
    elif target in ("DimensionTable", "Cube.DimensionTable"):
        files["Cubes/%s/DimensionTables/%s.xml" % (CUBE, DIMTABLE)] = \
            values.write_in_properties(
                generate.render_child("ExternalDataSource", "DimensionTable",
                                      _dimtable_data(eds_name)), prop, value)
    elif target == "Function":
        parent = values.write_in_child(
            parent, [{"tag": "Function", "name": FUNCTION}], prop, value)
    files.setdefault("Tables/%s.xml" % TABLE, generate.render_child(
        "ExternalDataSource", "Table", _table_data(eds_name)))
    files.setdefault("Cubes/%s.xml" % CUBE, generate.render_child(
        "ExternalDataSource", "Cube", _cube_data(eds_name)))
    files.setdefault("Cubes/%s/DimensionTables/%s.xml" % (CUBE, DIMTABLE),
                     generate.render_child("ExternalDataSource",
                                           "DimensionTable",
                                           _dimtable_data(eds_name)))
    return parent, files
