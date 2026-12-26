"""Разворачивание «сырых» описаний детей в данные рендера.

Исходный проект (`template_object._child`/`_data`) принимал детей как
короткие словари (`{"name": …, "type": …}`) и достраивал uuid, синоним,
тип и значения заполнения. Наши шаблоны ждут уже готовые данные, поэтому
этот слой возвращает ту же возможность: короткое описание → полный ребёнок.

Правило: имя и uuid — из `children.child_data`; остальные ключи — данные:
`type`/`length` дают тип, `resources`/`dimensions`/`attributes`/`enumValues`
разворачиваются рекурсивно, прочие ключи переносятся в camelCase.
"""

from __future__ import annotations

from .. import children, values

# Коллекция -> вид ребёнка.
CHILD_KINDS = {
    "attributes": "Attribute",
    "dimensions": "Dimension",
    "resources": "Resource",
    "fields": "Field",
    "columns": "Column",
    "enumValues": "EnumValue",
    "tabularSections": "TabularSection",
    "forms": "Form",
    "templates": "Template",
    "commands": "Command",
    "addressingAttributes": "AddressingAttribute",
    "accountingFlags": "AccountingFlag",
    "extDimensionAccountingFlags": "ExtDimensionAccountingFlag",
    "recalculations": "Recalculation",
    "urlTemplates": "URLTemplate",
    "methods": "Method",
    "operations": "Operation",
    "parameters": "Parameter",
}

STRING_FILL = '<FillValue xsi:type="xs:string"/>'
NIL_FILL = '<FillValue xsi:nil="true"/>'


def string_type(length: int = 10) -> str:
    return values.fragment("string_type").replace(
        "<v8:Length>10</v8:Length>", "<v8:Length>%d</v8:Length>" % int(length))


def child_data(kind: str, item: dict, parent_kind: str,
               parent_name: str) -> dict:
    """Короткое описание ребёнка → данные шаблона."""
    item = item if isinstance(item, dict) else {"name": item}
    name = item["name"]
    data = children.child_data(kind, name, parent_kind, parent_name)
    if item.get("uuid"):
        data["uuid"] = item["uuid"]
    data["synonym"] = _synonym(item.get("synonym"), name)
    item_type = item.get("type")
    if item_type is None and "length" in item:
        item_type = string_type(item["length"])
    if item_type is not None:
        data["type"] = item_type
        data["fillValue"] = (STRING_FILL if "xs:string" in item_type
                             else NIL_FILL)
    if item.get("fillValue"):
        data["fillValue"] = item["fillValue"]
    if "enumValues" in item:
        data["enumValues"] = [child_data("EnumValue", value, kind, name)
                              for value in item["enumValues"]]
    if kind == "URLTemplate":
        data["template"] = item.get("template") or "/" + name
    elif kind == "Method":
        data["httpMethod"] = item.get("httpMethod") or "POST"
        data["handler"] = item.get("handler") or name
    elif kind == "Operation":
        data.update({
            "returningValueType": item.get("returningValueType") or "xs:string",
            "nillable": "true" if item.get("nillable") else "false",
            "transactioned": "true" if item.get("transactioned") else "false",
            "procedureName": item.get("procedureName") or name,
            "dataLockControlMode": item.get("dataLockControlMode") or "Managed",
        })
    elif kind == "Parameter":
        data.update({
            "valueType": item.get("valueType") or "xs:string",
            "nillable": "true" if item.get("nillable") else "false",
            "transferDirection": item.get("transferDirection") or "In",
        })
    for key, value in item.items():
        if key in ("name", "uuid", "synonym", "type", "length", "enumValues"):
            continue
        child_kind = CHILD_KINDS.get(key)
        if child_kind:
            # Тот же владелец реквизита, что в nested и при сортировке прав.
            owner = ((name, parent_name)
                     if kind == "TabularSection" and child_kind == "Attribute"
                     else (kind, name))
            data[key] = [child_data(child_kind, entry, *owner)
                         for entry in (value or [])]
        else:
            data[values.camel(key)] = text_value(value)
    return data


def text_value(value):
    """Python bool → значение, которое ждёт платформа (`true`/`false`)."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    return value


def _synonym(raw, name: str) -> list[dict]:
    if raw is None:
        return [{"lang": "ru", "content": name}]
    if isinstance(raw, str):
        return [{"lang": "ru", "content": raw}]
    return list(raw)
