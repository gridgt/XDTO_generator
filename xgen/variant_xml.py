"""Сопоставление объектов и элементов в парах исходных и выгруженных XML."""

from __future__ import annotations

import hashlib
import os
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from .errors import XgenError
from .model.xdto import MDCLASSES

_V8 = "{http://v8.1c.ru/8.1/data/core}"
_XSI = "{http://www.w3.org/2001/XMLSchema-instance}"
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def _files(folder: Path):
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                yield from _files(Path(entry.path))
            elif (entry.name.lower().endswith(".xml")
                  and entry.name != "ConfigDumpInfo.xml" and entry.is_file()):
                yield Path(entry.path)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _qname(value, scope):
    prefix, _, name = value.strip().rpartition(":")
    uri = scope.get(prefix)
    return "{%s}%s" % (uri, name) if uri and name else value


def _parse(stream):
    """Развернуть QName, пока доступны объявления префиксов самого узла."""
    scopes = [{}]
    pending = {}
    events = ET.iterparse(stream, events=("start-ns", "start", "end"))
    for event, node in events:
        if event == "start-ns":
            pending[node[0]] = node[1]
        elif event == "start":
            if len(scopes) == 1 and node.tag not in (
                    "MetaDataObject", "{%s}MetaDataObject" % MDCLASSES,
                    "Form", "{http://v8.1c.ru/8.3/xcf/logform}Form"):
                return None
            scopes.append(scopes[-1] | pending if pending else scopes[-1])
            pending.clear()
        else:
            scope = scopes.pop()
            if _XSI + "type" in node.attrib:
                node.set(_XSI + "type", _qname(node.get(_XSI + "type"), scope))
            if node.tag in (_V8 + "Type", _V8 + "TypeSet") and node.text:
                node.text = _qname(node.text, scope)
    return events.root


def _normalize(root):
    """Убрать отступы между тегами. В тексте и при xml:space="preserve" пробелы значимы."""
    pending = [(root, "default")]
    while pending:
        node, inherited = pending.pop()
        space = node.get(_SPACE, inherited)
        if not len(node):
            if space != "preserve" and not (node.text or "").strip(" \t\r\n"):
                node.text = None
            continue
        pending.extend((child, space) for child in node)
        if space == "preserve" or (node.text or "").strip(" \t\r\n"):
            continue
        if not any((child.tail or "").strip(" \t\r\n") for child in node):
            node.text = None
            for child in node:
                child.tail = None
            if len(node) > 1 and all(child.tag == _V8 + "item"
                                     and child.findtext(_V8 + "lang")
                                     and child.find(_V8 + "content") is not None
                                     for child in node):
                node[:] = sorted(node, key=lambda child: child.findtext(_V8 + "lang"))


def _equal(left, right):
    return (left.tag == right.tag and left.attrib == right.attrib
            and left.text == right.text and len(left) == len(right)
            and all(a.tail == b.tail and _equal(a, b) for a, b in zip(left, right)))


def scalar(nodes):
    # У полей формы одно значение может повторяться. Для сравнения XML
    # сохраняем все вхождения, для ключа варианта берём общее значение.
    if nodes and all(_equal(nodes[0], other) for other in nodes[1:]):
        node = nodes[0]
        if len(node):
            node = node.find("{*}Common")
        if node is not None and not len(node) and node.get(_XSI + "nil") not in ("true", "1"):
            return node.text or ""
    return None


def normalize_boolean(nodes):
    """У булевых свойств формы бывают общее значение и значения по ролям."""
    for node in nodes:
        for item in node if len(node) else (node,):
            if item is node or _local(item.tag) in ("Common", "Value"):
                if item.text in ("1", "0"):
                    item.text = "true" if item.text == "1" else "false"


def _has_value(node):
    if node.get(_XSI + "nil") in ("true", "1") or node.tag == _V8 + "lang":
        return False
    if (node.text or "").strip():
        return True
    for name, value in node.attrib.items():
        if name in (_XSI + "type", _XSI + "nil", _SPACE):
            continue
        if value.strip() and not (name == "formatted" and value in ("false", "0")):
            return True
    return any(_has_value(child) or (child.tail or "").strip() for child in node)


def empty(nodes):
    return not any(_has_value(node) for node in nodes)


def compare(source, native):
    """Вердикт и пример возвращённого значения. Повторные теги сравниваем по порядку."""
    if native is None:
        return "omitted", "Элемент вернулся без свойства"
    if len(source) == len(native) and all(_equal(a, b) for a, b in zip(source, native)):
        if empty(source):
            return "empty only", "Совпало только пустое значение"
        return "written", ""
    if empty(native):
        value = "пустое значение"
    else:
        value = "".join(ET.tostring(node, encoding="unicode") for node in native)
        if len(value) > 300:
            value = value[:300] + "…"
    return "changed", "В выгрузке — " + value


def _identity(node, name):
    uuid = (node.get("uuid") or "").strip()
    if uuid:
        return "uuid", uuid.lower()
    if name and name.strip():
        return "name", name
    raise XgenError("У %s нет имени или UUID" % _local(node.tag))


def _attributes(node, props):
    for name, value in node.attrib.items():
        item = ET.Element(name)
        item.text = value
        props[name].append(item)


def _standard(node, parent):
    """У стандартных частей собственные типы XDTO и пространство имён."""
    for child in node:
        tag = _local(child.tag)
        if tag not in ("StandardAttribute", "StandardTabularSection"):
            continue
        key = parent + ((tag, _identity(child, child.get("name"))),)
        props = defaultdict(list)
        _attributes(child, props)
        for prop in child:
            name = _local(prop.tag)
            props[name].append(prop)
            if name == "StandardAttributes":
                yield from _standard(prop, key)
        yield ("md", tag + "Description", key), props, ()


def _external(folder, names, props):
    """Сопоставить одноимённые внешние файлы по пути и SHA-256."""
    from .coverage_set import _expected_groups

    if not names or not (folder / "Ext").is_dir():
        return
    for name in dict.fromkeys(names):
        files = set()
        for group in _expected_groups(name, folder):
            files.update(folder / path for path in group)
        if name == "Template":
            # Проверяем и MXL, хотя сам генератор пишет таблицы в XML.
            files.add(folder / "Ext/Template.mxl")
        for path in sorted(files, key=lambda p: p.as_posix()):
            if path.is_file():
                item = ET.Element(name, path=path.relative_to(folder).as_posix())
                item.text = hashlib.sha256(path.read_bytes()).hexdigest()
                props[name].append(item)


def _metadata(node, ns, parent=(), bodies=None, folder=None):
    props = node.find(ns + "Properties")
    kind = _local(node.tag)
    if props is None or node.tag != ns + kind:
        return
    identity = _identity(node, props.findtext(ns + "Name", ""))
    key = parent + ((kind, identity),)
    values = defaultdict(list)
    for prop in props:
        if prop.tag == ns + _local(prop.tag):
            values[_local(prop.tag)].append(prop)
    if bodies is not None:
        base = defaultdict(list)
        _attributes(node, base)
        info = node.find(ns + "InternalInfo")
        if info is not None:
            base["InternalInfo"].append(info)
        yield ("md", "MDObjectBase", key), base, ()
        if not parent:
            yield ("md", "MetaDataObject", key), {kind: [node]}, ()
        for group in ("StandardAttributes", "StandardTabularSections"):
            for container in values.get(group, ()):
                yield from _standard(container, key)
        if parent and bodies.get(kind):
            folder = folder / (kind + "s") / props.findtext(ns + "Name")
        _external(folder, bodies.get(kind), values)
    yield ("md", kind, key), values, ()
    for child in node.findall(ns + "ChildObjects/*"):
        yield from _metadata(child, ns, key, bodies, folder)


def _form(node, ns, kinds, parent=(), complete=False):
    tag = _local(node.tag)
    # Числовой id при выгрузке может измениться. Имена уникальны в форме.
    if tag == "Form" and not (node.get("name") or node.get("uuid")):
        identity = ("root", "")
    elif (tag == "AutoCommandBar" and node.get("name") == "" and node.get("id") == "-1"
          and not node.get("uuid")):
        # Даже без вложенных тегов у панели бывают явные атрибуты.
        # Обычный счётчик по-прежнему пропускает пустой каркас.
        if not len(node) and not complete:
            return
        identity = ("auto", _path(parent))
    else:
        identity = _identity(node, node.get("name"))
    owner = parent + ((tag, identity),)
    props = defaultdict(list)
    if complete:
        _attributes(node, props)
    for child in node:
        name = _local(child.tag)
        if child.tag != ns + name:
            continue
        if complete:
            props[name].append(child)
        if name == "ChildItems":
            for item in child:
                if item.tag == ns + _local(item.tag):
                    yield from _form(item, ns, kinds, owner, complete)
        elif name in kinds and ("name" in child.attrib or child.get("uuid")):
            yield from _form(child, ns, kinds, owner, complete)
        elif not complete:
            props[name].append(child)
    yield ("form", tag, ((tag, identity),)), props, parent


def _read(path, kinds, bodies=None):
    """Чужие тела (например, большие макеты) отсекаем по корневому тегу."""
    try:
        with path.open("rb") as f:
            root = _parse(f)
            if root is None:
                return {}
            tag = _local(root.tag)
            ns = root.tag[:-len(tag)]
    except ET.ParseError as error:
        raise XgenError("Ошибка XML в %s — %s" % (path, error)) from error
    _normalize(root)
    if tag == "Form":
        items = _form(root, ns, kinds, complete=bodies is not None)
    else:
        folder = path.parent if path.name == "Configuration.xml" else path.with_suffix("")
        items = (item for node in root for item in _metadata(node, ns, bodies=bodies, folder=folder))
    result = {}
    for key, properties, parent in items:
        if key in result:
            raise XgenError("Неоднозначный элемент %s в %s" % (key, path))
        result[key] = properties, parent
    return result


def _path(parts):
    return "/".join(tag + ("." + name if name else "") for tag, (_, name) in parts)


def observations(pairs, kinds, bodies=None):
    """В памяти только текущая пара файлов. None означает потерю всего объекта."""
    for number, (source, export) in enumerate(pairs, 1):
        for folder in (source, export):
            if not folder.is_dir():
                raise XgenError("Нет каталога %s" % folder)
        if source.samefile(export):
            raise XgenError("Исходный каталог и выгрузка совпадают")
        for path in _files(source):
            original = _read(path, kinds, bodies)
            if not original:
                continue
            relative = path.relative_to(source)
            target = export / relative
            try:
                native = _read(target, kinds, bodies)
            except FileNotFoundError:
                native = {}
            place = "%d/%s" % (number, relative.as_posix())
            for key, (props, parent) in original.items():
                area, kind, identity = key
                result, owner = native.get(key, (None, ()))
                status = "element missing" if bodies is not None else "lost"
                missing = status, "В выгрузке нет объекта или элемента"
                if bodies is not None and identity[0][0] in ("ExternalReport", "ExternalDataProcessor"):
                    missing = "not checked", "Внешний файл не входит в конфигурацию. Загрузка EPF и ERF не проверялась"
                if result is not None and parent != owner:
                    missing = "lost", "Элемент перенесён из %s в %s" % (_path(parent), _path(owner))
                    result = None
                yield area, kind, props, result, place, _path(parent + identity), missing
