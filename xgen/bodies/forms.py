"""Тела управляемых форм: реквизиты, команды, параметры, элементы.

Каркас берётся из ассета платформы (`data/bodies/forms/Form_Object.xml`),
дополняется фрагментами из `data/forms.json`. Идентификаторы (`id`) —
детерминированные: максимум по документу + 1, поэтому повторная сборка
даёт тот же XML.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache

from .. import form_model, languages, paths, versioning
from ..errors import XgenError

MAX_ID = re.compile(r'id="(-?\d+)"')


def _localize_items(fragment: str) -> str:
    return languages.localize_xml_items(fragment)


class FormError(XgenError):
    """Тело формы не собрано."""


@lru_cache(maxsize=None)
def settings() -> dict:
    return json.loads((paths.DATA / "forms.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def assets() -> dict:
    return json.loads((paths.DATA / "bodies.json").read_text(encoding="utf-8"))["formAssets"]


def base(kind: str, name: str, form_kind: str = "object") -> str:
    """Каркас формы из ассета: подставлены вид и имя объекта."""
    asset = assets().get(form_kind, assets()["empty"])
    path = paths.BODIES / "forms" / asset
    if not path.is_file():
        raise FormError("нет ассета формы: %s" % path)
    text = path.read_text(encoding="utf-8-sig")
    if kind == "Catalog" and form_kind == "object":
        text = re.sub(
            r"\t<AutoTime>.*?</RepostOnWrite>\n",
            "\t<UseForFoldersAndItems>Items</UseForFoldersAndItems>\n",
            text, count=1, flags=re.S)
        text = re.sub(r"\n\t\t\t<UseAlways>.*?</UseAlways>",
                      "", text, flags=re.S)
    elif kind == "Report" and form_kind == "object":
        text = re.sub(
            r"\t<AutoTime>.*?</RepostOnWrite>\n",
            "\t<ReportFormType>Main</ReportFormType>\n"
            "\t<AutoShowState>Auto</AutoShowState>\n"
            "\t<ReportResultViewMode>Auto</ReportResultViewMode>\n"
            "\t<ViewModeApplicationOnSetReportResult>Auto"
            "</ViewModeApplicationOnSetReportResult>\n",
            text, count=1, flags=re.S)
        text = re.sub(r"\n\t\t\t<SavedData>.*?</SavedData>", "", text)
        text = re.sub(r"\n\t\t\t<UseAlways>.*?</UseAlways>",
                      "", text, flags=re.S)
    return text.replace("{{kind}}", kind).replace("{{object.name}}", name)


def max_id(text: str) -> int:
    values = [int(match) for match in MAX_ID.findall(text) if int(match) >= 0]
    return max(values, default=0)


def _insert_before(text: str, anchor: str, fragment: str) -> str:
    index = text.find(anchor)
    if index < 0:
        raise FormError("в форме нет %s" % anchor)
    return text[:index] + fragment + text[index:]


def _ensure_block(text: str, name: str, after: str) -> str:
    if "<%s>" % name in text or "<%s/>" % name in text:
        return text
    close = "</%s>" % after
    if close not in text:
        return _insert_before(text, "</Form>", "\t<%s>\n\t</%s>\n" % (name, name))
    return text.replace(close, close + "\n\t<%s>\n\t</%s>" % (name, name), 1)


def add_attribute(text: str, name: str, type_xml: str | None = None) -> str:
    data = settings()
    fragment = data["attribute"].format(
        name=name, id=max_id(text) + 1, type=type_xml or data["stringType"])
    if "<Attributes>" not in text:
        text = _insert_before(text, "</ChildItems>", "\t<Attributes>\n\t</Attributes>\n")
    return _insert_before(text, "</Attributes>", fragment)


def add_command(text: str, name: str, title: str | None = None) -> str:
    text = _ensure_block(text, "Commands", "Attributes")
    fragment = _localize_items(settings()["command"].format(
        name=name, id=max_id(text) + 1, title=title or name))
    anchor = "\t</Commands>" if "\t</Commands>" in text else "</Commands>"
    return _insert_before(text, anchor, fragment)


def add_parameter(text: str, name: str, type_xml: str | None = None) -> str:
    text = _ensure_block(text, "Parameters", "Commands")
    fragment = settings()["parameter"].format(
        name=name, type=type_xml or settings()["stringType"])
    return _insert_before(text, "</Parameters>", fragment)


def add_element(text: str, element: str, name: str, data_path: str = "",
                title: str | None = None) -> str:
    templates = settings()["elements"]
    if element not in templates:
        raise FormError("неизвестный элемент формы: %s" % element)
    first = max_id(text) + 1
    fragment = _localize_items(templates[element].format(
        name=name, id=first, id2=first + 1, id3=first + 2,
        dataPath=data_path, title=title or name))
    return _insert_before(text, "</ChildItems>", fragment)


def _child_line(tag, full_name, element_id, indent="\t\t\t"):
    """Строка дочернего элемента формы без содержимого."""
    return '%s<%s name="%s" id="%d"/>' % (indent, tag, full_name, element_id)


def _addition_lines(kind, name, first_id, item, item_type, context_menu,
                    tooltip, parent_id=0, addition_index=0):
    lines = ["\t\t\t<%s name=\"%s\" id=\"%d\">" % (kind, name, first_id)]
    if versioning.at_least(versioning.current(), "2.1"):
        lines.extend([
            "\t\t\t\t<AdditionSource>",
            "\t\t\t\t\t<Item>%s</Item>" % item,
            "\t\t\t\t\t<Type>%s</Type>" % item_type,
            "\t\t\t\t</AdditionSource>",
        ])
    else:
        lines.extend([
            "\t\t\t\t<Source>",
            "\t\t\t\t\t<lf:elementId>%d</lf:elementId>" % parent_id,
            "\t\t\t\t\t<lf:additionId>%d</lf:additionId>" % addition_index,
            "\t\t\t\t</Source>",
        ])
    lines.append(_child_line("ContextMenu", context_menu, first_id + 1,
                             "\t\t\t\t"))
    lines.append(_child_line("ExtendedTooltip", tooltip, first_id + 2,
                             "\t\t\t\t"))
    lines.append("\t\t\t</%s>" % kind)
    return lines, first_id + 3


def _model_rank(order, element_kind, tag, serialization):
    rank = order.get(tag, 10 ** 6)
    rules = (serialization.get("order") or {}).get(element_kind) or {}
    fixed = rules.get("fixed") or {}
    if tag in fixed:
        return fixed[tag]
    for rule in rules.get("anchored") or []:
        if tag not in rule.get("tags", []):
            continue
        anchor = rule["anchor"]
        anchor_rank = fixed.get(anchor, order.get(anchor, 10 ** 6))
        extra = rank if rule.get("add_order_rank") else 0
        return anchor_rank + rule.get("offset", 0) + extra
    return rank


def _model_value_line(prop, value_xml, attrs=""):
    if attrs:
        return "\t\t\t<%s %s/>" % (prop, attrs)
    if value_xml is None:
        return "\t\t\t<%s/>" % prop
    if "<" not in value_xml:
        return "\t\t\t<%s>%s</%s>" % (prop, value_xml, prop)
    from ..xmlwrite import inner_lines

    body = "".join("\n\t\t\t\t" + part for part in inner_lines(value_xml))
    return "\t\t\t<%s>%s\n\t\t\t</%s>" % (prop, body, prop)


def _rule_matches(rule, element_kind, prop, value_xml, props, data_path):
    if "element" in rule and rule["element"] != element_kind:
        return False
    if ("element_suffix" in rule
            and not element_kind.endswith(rule["element_suffix"])):
        return False
    if "unless_prop" in rule and prop == rule["unless_prop"]:
        return False
    if "prop" in rule and prop != rule["prop"]:
        return False
    if "value" in rule and value_xml != rule["value"]:
        return False
    if "value_not" in rule and value_xml in rule["value_not"]:
        return False
    if "has_property" in rule and rule["has_property"] not in props:
        return False
    if rule.get("require_data_path") and not data_path:
        return False
    for condition in rule.get("not_when") or []:
        if (prop == condition.get("prop")
                and value_xml == condition.get("value")):
            return False
    current = versioning.current()
    if "before" in rule and versioning.at_least(current, rule["before"]):
        return False
    if "since" in rule and not versioning.at_least(current, rule["since"]):
        return False
    return True


def _model_property_lines(element_kind, props, order, prop, value_xml,
                          data_path, serialization, attrs=""):
    regular = []

    def add(tag, line):
        rank = _model_rank(order, element_kind, tag, serialization)
        regular.append((rank, len(regular), line))

    for rule in serialization.get("property_rules") or []:
        if not _rule_matches(rule, element_kind, prop, value_xml,
                             props, data_path):
            continue
        for item in rule.get("add") or []:
            xml = (item["xml"].replace("{data_path}", data_path)
                   .replace("{value}", value_xml or ""))
            add(item["tag"], "\t\t\t" + xml)
    if prop and (value_xml != "" or attrs):
        line = _model_value_line(prop, value_xml, attrs=attrs)
        count = next((rule.get("count", 1)
                      for rule in serialization.get("property_repeat") or []
                      if _rule_matches(rule, element_kind, prop, value_xml,
                                       props, data_path)), 1)
        for _ in range(count):
            add(prop, line)
    regular.sort()
    return [line for _, _, line in regular]


def _model_addition_children(element_kind, name, first, next_id, additions):
    lines = []
    for spec in additions.get(element_kind, []):
        suffix = spec["suffix"]
        block, next_id = _addition_lines(
            spec["kind"], name + suffix, next_id, name, spec["item"],
            name + suffix + "КонтекстноеМеню",
            name + suffix + "РасширеннаяПодсказка",
            parent_id=first, addition_index=spec["index"])
        lines.extend(block)
    return lines, next_id


def _model_child_lines(element_kind, name, first, next_id, serialization):
    lines = []

    def tooltip():
        nonlocal next_id
        lines.append(_child_line("ExtendedTooltip",
                                 name + "РасширеннаяПодсказка", next_id))
        next_id += 1

    if element_kind in serialization["no_children"]:
        return lines, next_id
    if element_kind in serialization["tooltip_only"]:
        tooltip()
        return lines, next_id
    lines.append(_child_line("ContextMenu", name + "КонтекстноеМеню",
                             next_id))
    next_id += 1
    if element_kind in serialization.get("auto_command_bar", []):
        lines.append(_child_line("AutoCommandBar", name + "КоманднаяПанель",
                                 next_id))
        next_id += 1
    tooltip()
    additions, next_id = _model_addition_children(
        element_kind, name, first, next_id, serialization.get("additions") or {})
    lines.extend(additions)
    return lines, next_id


def _model_fragment(element_kind, name, first, lines):
    head = "\t\t<%(kind)s name=\"%(name)s\" id=\"%(id)d\"" % {
        "kind": element_kind, "name": name, "id": first}
    if lines:
        return head + ">\n%s\n\t\t</%s>\n" % ("\n".join(lines), element_kind)
    return head + "/>\n"


def _insert_child_before_closing(text, tag, fragment):
    anchor = "</%s>" % tag
    index = text.find(anchor)
    if index < 0:
        raise FormError("в форме нет %s" % anchor)
    line_start = text.rfind("\n", 0, index) + 1
    prefix = text[line_start:index]
    if prefix.strip():
        insert_at, closing_prefix, indent = index, "", ""
    else:
        insert_at, closing_prefix, indent = line_start, prefix, prefix
    desired = indent + "\t"
    base = re.match(r"[ \t]*", fragment).group(0)
    if base != desired:
        fragment = "".join(
            (desired + line[len(base):] if line.startswith(base) else line)
            for line in fragment.splitlines(keepends=True))
    return text[:insert_at] + fragment + closing_prefix + text[index:]


def _insert_model_fragment(text, fragment):
    if "<ChildItems>" not in text:
        text = _insert_child_before_closing(
            text, "Form", "\t<ChildItems>\n\t</ChildItems>\n")
    return _insert_child_before_closing(text, "ChildItems", fragment)


def ensure_attribute_xml(text: str, name: str, attr_xml: str) -> str:
    """Добавить готовый XML реквизита формы, если его ещё нет."""
    if '<Attribute name="%s"' % name in text:
        return text
    if "<Attributes>" not in text:
        text = _insert_before(text, "</Form>",
                              "\t<Attributes>\n\t</Attributes>\n")
    return _insert_before(text, "\t</Attributes>", attr_xml)


def ensure_command(text: str, name: str, title: str | None = None) -> str:
    """Добавить команду формы с каноническим отступом, если её ещё нет."""
    if '<Command name="%s"' % name in text:
        return text
    return add_command(text, name, title)


def apply_structural_case(text: str, spec: dict, kind: str,
                          owner_name: str) -> str:
    """Добавить структурный блок формы (реквизиты, контейнеры, события, УО)."""
    text = re.sub(r"\n?\t<ChildItems>\s*</ChildItems>", "", text)
    section = spec["section"]
    fragment = _localize_items(spec["xml"].replace("{kind}", kind)
                               .replace("{owner}", owner_name))
    if section == "CommandSet":
        match = re.search(r"<Form\b[^>]*>\r?\n", text)
        if not match:
            raise FormError("в форме нет корневого тега Form")
        text = text[:match.end()] + fragment + text[match.end():]
    elif section == "AutoCommandBar":
        match = re.search(
            r"(?m)^\t<AutoCommandBar\b[^>]*?(?:/>|>.*?</AutoCommandBar>)\r?\n",
            text, flags=re.S)
        if not match:
            raise FormError("в форме нет AutoCommandBar")
        text = text[:match.start()] + fragment + text[match.end():]
    elif section == "Events":
        match = re.search(
            r"(?m)^\t<AutoCommandBar\b[^>]*?(?:/>|>.*?</AutoCommandBar>)\r?\n",
            text, flags=re.S)
        if match:
            text = text[:match.end()] + fragment + text[match.end():]
        else:
            text = _insert_before(text, "\t<Attributes>", fragment)
    elif section == "ChildItems":
        anchor = "\t<Attributes>" if "\t<Attributes>" in text else "</Form>"
        text = _insert_before(text, anchor, fragment)
    elif section in ("Attributes", "ConditionalAppearance"):
        if "<Attributes>" not in text:
            text = _insert_before(text, "</Form>",
                                  "\t<Attributes>\n\t</Attributes>\n")
        text = _insert_before(text, "\t</Attributes>", fragment)
    elif section == "Commands":
        text = _ensure_block(text, "Commands", "Attributes")
        text = _insert_before(text, "\t</Commands>", fragment)
    elif section == "Parameters":
        anchor = "Commands" if "</Commands>" in text else "Attributes"
        text = _ensure_block(text, "Parameters", anchor)
        text = _insert_before(text, "\t</Parameters>", fragment)
    else:
        raise FormError("неизвестная секция формы: %s" % section)
    for extra in spec.get("extra") or ():
        text = apply_structural_case(text, extra, kind, owner_name)
    return text
def _insert_root_tag(text: str, tag: str, line: str, order: dict) -> str:
    text = re.sub(
        r"\n?\t<%s\b[^>]*?(?:/>|>.*?</%s>)" % (re.escape(tag), re.escape(tag)),
        "", text, count=1, flags=re.S)
    rank = order.get(tag, 10 ** 6)
    anchor_pos = text.find("\t<AutoCommandBar")
    if anchor_pos < 0:
        anchor_pos = text.find("\t<Attributes>")
    if anchor_pos < 0:
        raise FormError("в форме нет точки вставки свойства корня")
    head = text[:anchor_pos]
    for match in re.finditer(r"\n(\t<([A-Za-z0-9_]+)\b)", head):
        if order.get(match.group(2), 10 ** 6) > rank:
            return text[:match.start(1)] + line + text[match.start(1):]
    return text[:anchor_pos] + line + text[anchor_pos:]


def set_root_property(text: str, prop: str | None = None,
                      value_xml: str | None = None) -> str:
    """Поставить свойство корня `<Form>` в порядке XDTO-модели."""
    text = re.sub(r"\n?\t<ChildItems>\s*</ChildItems>", "", text)
    if not prop or value_xml == "":
        return text
    if value_xml is None:
        line = "\t<%s/>\n" % prop
    elif "<" not in value_xml:
        line = "\t<%s>%s</%s>\n" % (prop, value_xml, prop)
    else:
        from ..xmlwrite import inner_lines

        body = "".join("\n\t\t" + part for part in inner_lines(value_xml))
        line = "\t<%s>%s\n\t</%s>\n" % (prop, body, prop)
    root_props = form_model.root_properties()
    props_set = {item["name"] for item in root_props}
    order = {item["name"]: index for index, item in enumerate(root_props)}
    text = _insert_root_tag(text, prop, line, order)
    rules = form_model.profile()["serialization"].get("property_rules") or []
    for rule in rules:
        if not _rule_matches(rule, "Form", prop, value_xml, props_set, ""):
            continue
        for item in rule.get("add") or []:
            text = _insert_root_tag(
                text, item["tag"], "\t" + item["xml"] + "\n", order)
    return text


def add_model_element(text: str, element_kind: str, name: str,
                      prop: str | None = None, value_xml: str | None = "",
                      data_path: str = "Объект", attrs: str = "") -> str:
    """Элемент любого вида из XSD-модели, с одним явным свойством."""
    first = max_id(text) + 1
    model_props = form_model.properties(element_kind)
    props = {item["name"] for item in model_props}
    order = {item["name"]: index for index, item in enumerate(model_props)}
    serialization = form_model.profile()["serialization"]
    lines = _model_property_lines(
        element_kind, props, order, prop, value_xml, data_path, serialization,
        attrs=attrs)
    children, _ = _model_child_lines(element_kind, name, first, first + 1,
                                     serialization)
    lines.extend(children)
    fragment = _model_fragment(element_kind, name, first, lines)
    return _insert_model_fragment(text, fragment)


def build(kind: str, name: str, *, attributes=(), commands=(), parameters=(),
          elements=(), form_kind: str = "object") -> str:
    """Собрать тело формы: каркас + запрошенные части."""
    text = base(kind, name, form_kind)
    for attribute in attributes:
        text = add_attribute(text, attribute["name"], attribute.get("type"))
    for command in commands:
        text = add_command(text, command["name"], command.get("title"))
    for parameter in parameters:
        text = add_parameter(text, parameter["name"], parameter.get("type"))
    for element in elements:
        text = add_element(text, element["kind"], element["name"],
                           element.get("dataPath", ""), element.get("title"))
    return text


def element_block(text: str, element_kind: str, name: str) -> tuple[int, int]:
    """Границы элемента формы по виду и имени."""
    opening = re.compile(
        r'<%s\b[^>]*\bname="%s"[^>]*?(/?)>'
        % (re.escape(element_kind), re.escape(name)))
    match = opening.search(text)
    if match is None:
        raise FormError("нет элемента формы: %s %s" % (element_kind, name))
    if match.group(1) == "/":
        return match.start(), match.end()
    closing = text.find("</%s>" % element_kind, match.end())
    if closing < 0:
        raise FormError("элемент не закрыт: %s %s" % (element_kind, name))
    return match.start(), closing + len("</%s>" % element_kind)


def set_property(text: str, element_kind: str, name: str, prop: str,
                 value: str) -> str:
    """Поставить свойство элементу формы (заменить или добавить)."""
    start, end = element_block(text, element_kind, name)
    block = text[start:end]
    element = "<%s>%s</%s>" % (prop, value, prop)
    pattern = re.compile(r"<%s\b[^>]*?(?:/>|>.*?</%s>)" % (re.escape(prop),
                                                          re.escape(prop)), re.S)
    if pattern.search(block):
        block = pattern.sub(element, block, count=1)
    elif block.endswith("/>"):
        block = block[:-2].rstrip() + ">\n\t\t\t%s\n\t\t</%s>" % (element,
                                                                 element_kind)
    else:
        closing = "</%s>" % element_kind
        position = block.rfind(closing)
        line_start = block.rfind("\n", 0, position) + 1
        indent = re.match(r"[ \t]*", block[line_start:]).group(0)
        insertion = "%s\t%s\n%s%s" % (indent, element, indent, closing)
        block = block[:position] + insertion + block[position + len(closing):]
    return text[:start] + block + text[end:]


def add_event(text: str, event: str, handler: str | None = None,
              call_type: str = "Before") -> str:
    """Событие формы: блок `Events` создаётся после `AutoCommandBar`."""
    if "<Events>" not in text:
        anchor = "</AutoCommandBar>"
        if anchor in text:
            text = text.replace(anchor, anchor + "\n\t<Events>\n\t</Events>", 1)
        else:
            text = _insert_before(text, "<ChildItems>", "\t<Events>\n\t</Events>\n")
    fragment = settings()["event"].format(
        name=event, callType=call_type, handler=handler or event)
    return _insert_before(text, "</Events>", fragment)


def module_text(form_name: str) -> str:
    return "// FormModule - %s\n" % form_name
