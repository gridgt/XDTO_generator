#!/usr/bin/env python3
"""Словарь метаданных 1С из официальных XDTO-моделей платформы.

Основной источник — ресурсные бандлы установленной платформы
(``<platform>/bin``): модели читаются напрямую через ``xgen.model.res``,
без предварительной выгрузки ресурсов. Альтернатива — готовая выгрузка
ресурсов через ``from_directory``. Для матрицы свойств достаточно четырёх
моделей:

- ``backend_root/model.xdto`` — ``MDClasses`` (виды объектов и их свойства),
  ``xcf/enums`` (значения перечислений), ``roles``, ``xcf/extrnprops``,
  ``xcf/dumpinfo``;
- ``xdto_root/model.xdto`` — ``data/core`` (``FillChecking``,
  ``AllowedLength``) и ``data/ui``;
- ``enums_root/model.xdto`` — ``data/enterprise``;
- ``mngcore_root/model.xdto`` — managed-application: типы, на которые
  ссылаются свойства ``MDClasses`` (``ClientRunMode``,
  ``RequiredPermissions``, ``UsedFunctionality``, ``ButtonRepresentation``,
  ``CommandParameterUseMode`` и др.).

Модуль ничего не запускает и не меняет: только читает модели и отдаёт
словарь ``вид -> свойства`` и ``перечисление -> значения``. Все ссылки на
типы в этих файлах разрешаются (0 висячих), что проверяется методом
``XDToModel.dangling_types``.
"""

import pathlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .res import ResBundle, ResFormatError

XDTO = "{http://v8.1c.ru/8.1/xdto}"
MDCLASSES = "http://v8.1c.ru/8.3/MDClasses"
ENUMS = "http://v8.1c.ru/8.3/xcf/enums"


class ModelError(ValueError):
    """XDTO-модель не найдена, не читается или ссылается на неизвестный тип."""

# Модели платформы, дающие весь словарь метаданных. Помимо MDClasses нужны
# типы, на которые ссылаются его свойства: data/core (FillChecking,
# AllowedLength), data/enterprise, а managed-application (mngcore) —
# ClientRunMode, RequiredPermissions, UsedFunctionality, ButtonRepresentation,
# CommandParameterUseMode и ещё десяток. Без mngcore этих типов нет.
MODEL_FILES = (
    ("backend_root", "model.xdto"),
    ("xdto_root", "model.xdto"),
    ("enums_root", "model.xdto"),
    ("mngcore_root", "model.xdto"),
)

# Те же модели внутри ресурсных бандлов каталога bin платформы:
# `<модель>_root.res` -> ресурс `model.xdto`. Порядок тот же, что у
# MODEL_FILES: xcf/enums (внутри backend_root) должен загружаться первым.
PLATFORM_MODELS = ("backend_root", "xdto_root", "enums_root", "mngcore_root")
MODEL_RESOURCE = "model.xdto"

# Примитивы XSD: не требуют определения в модели.
XSD_PRIMITIVES = frozenset({
    "string", "boolean", "decimal", "integer", "int", "long", "byte",
    "short", "double", "float", "dateTime", "date", "time", "base64Binary",
    "anyType", "anyURI", "QName", "duration", "gYear", "gYearMonth",
    "nonNegativeInteger", "positiveInteger", "unsignedInt", "unsignedLong",
})


@dataclass(frozen=True)
class Property:
    """Свойство вида метаданных из ``<Kind>Properties``."""

    name: str
    type_name: str          # локальное имя типа: ReturnValuesReuse, boolean
    type_prefix: str        # префикс: xs, d4p1, d3p1
    is_list: bool           # upperBound = -1 (список)
    is_xml_attribute: bool  # form = "Attribute" (сериализуется атрибутом)
    lower: int | None
    upper: int | None
    default: str | None = None

    @property
    def is_primitive(self):
        """Тип из пространства XML Schema (string/boolean/decimal/…)."""
        return self.type_prefix == "xs"


def _int_attr(element, name):
    value = element.get(name)
    return int(value) if value is not None else None


def _local(qualified):
    """Локальная часть типа: ``d4p1:UUID`` -> ``UUID``."""
    return (qualified or "").split(":")[-1]


def _prefix(qualified):
    qualified = qualified or ""
    return qualified.split(":")[0] if ":" in qualified else ""


def _parse_property(element):
    qualified = element.get("type")
    upper = _int_attr(element, "upperBound")
    return Property(
        name=element.get("name"),
        type_name=_local(qualified),
        type_prefix=_prefix(qualified),
        is_list=upper == -1,
        is_xml_attribute=element.get("form") == "Attribute",
        lower=_int_attr(element, "lowerBound"),
        upper=upper,
        default=element.get("default"),
    )


class XDToModel:
    """Разобранные XDTO-модели: виды, свойства, перечисления."""

    def __init__(self, enums, kinds, type_names, sources,
                 child_objects=None, object_types=None,
                 package_properties=None):
        self.enums = enums          # {EnumType: [value, ...]}
        self.kinds = kinds          # {Kind: [Property, ...]}
        self.type_names = type_names
        self.sources = sources      # [path, ...]
        # {Kind: [тег, ...]} — порядок дочерних объектов из
        # `<Kind>ChildObjects` (например, ConfigurationChildObjects).
        self.child_objects = child_objects or {}
        # Свойства произвольных objectType (не только MDClasses): например,
        # `CharacteristicTypes` из xcf/readable.
        self.object_types = object_types or {}
        # Глобальные свойства пакета (не objectType): например,
        # `StandaloneContent` в пакете xcf/extrnprops.
        self.package_properties = package_properties or {}
        self.form_model = None
        self.form_model_error = None
        self.form_model_state = None

    @classmethod
    def from_files(cls, paths):
        paths = [pathlib.Path(path) for path in paths]
        missing = [str(path) for path in paths if not path.is_file()]
        if missing:
            raise ModelError("нет XDTO-модели: %s" % ", ".join(missing))
        return cls._parse([(str(path), path.read_bytes()) for path in paths],
                          [str(path) for path in paths])

    @classmethod
    def from_platform_bin(cls, bin_dir, models=PLATFORM_MODELS):
        """Модели прямо из ресурсных бандлов каталога bin платформы."""
        bin_dir = pathlib.Path(bin_dir)
        documents, sources = [], []
        for name in models:
            path = bin_dir / (name + ".res")
            if not path.is_file():
                raise ModelError("нет ресурсного бандла платформы: %s" % path)
            try:
                bundle = ResBundle(path.read_bytes(), str(path))
                data = bundle.find_binary(MODEL_RESOURCE)
            except NotImplementedError as error:
                raise ModelError("не удалось прочитать %s: %s" % (path, error))
            if data is None:
                raise ModelError("в %s нет ресурса %s" % (path, MODEL_RESOURCE))
            documents.append((str(path), data))
            sources.append("%s!%s" % (path, MODEL_RESOURCE))
        model = cls._parse(documents, sources)
        from .. import form_model

        try:
            model.form_model = form_model.from_platform_bin(
                bin_dir, model.enums)
            model.form_model_state = "platform"
        except form_model.FormModelError as error:
            model.form_model = None
            model.form_model_error = str(error)
            model.form_model_state = "incomplete"
        except (OSError, ValueError, ET.ParseError,
                ResFormatError, NotImplementedError) as error:
            model.form_model = None
            model.form_model_error = str(error)
            model.form_model_state = "fallback"
        return model

    @classmethod
    def from_edt(cls, edt_dir=None, version: str | None = None):
        """Модель из XDTO-ресурсов поставки EDT (JAR-плагины платформы)."""
        from . import edt

        try:
            documents = edt.documents(edt_dir, version)
        except edt.EdtError as error:
            raise ModelError(str(error)) from error
        return cls.from_documents(documents)

    @classmethod
    def from_source(cls, version: str | None = None, *,
                    source: str = "platform", edt_dir=None,
                    binary: pathlib.Path | None = None):
        """Модель из выбранного источника: ресурсы платформы или EDT."""
        if source == "edt":
            return cls.from_edt(edt_dir, version)
        if source not in (None, "", "platform"):
            raise ModelError("неизвестный источник XDTO: %s" % source)
        from . import platform

        bin_dir = pathlib.Path(binary) if binary else platform.find(version)
        return cls.from_platform_bin(bin_dir)

    @classmethod
    def from_directory(cls, directory, files=MODEL_FILES):
        """Каталог выгрузки ресурсов платформы (Xdto_Xsd_<версия>)."""
        directory = pathlib.Path(directory)
        return cls.from_files([directory.joinpath(*parts) for parts in files])

    @classmethod
    def from_documents(cls, documents):
        """(источник, XML-байты) — для тестов и уже прочитанных моделей."""
        documents = [(source, data) for source, data in documents]
        return cls._parse(documents, [source for source, _ in documents])

    @classmethod
    def _parse(cls, documents, sources):
        """Разбор (источник, XML-байты) в словарь видов и перечислений."""
        enums, kinds, type_names = {}, {}, set()
        child_objects = {}
        object_types = {}
        package_properties = {}
        for source, data in documents:
            try:
                root = ET.fromstring(data)
            except ET.ParseError as error:
                raise ModelError("не разбирается XDTO-модель %s: %s" % (source, error))
            for package in root.findall(XDTO + "package"):
                namespace = package.get("targetNamespace")
                for value_type in package.findall(XDTO + "valueType"):
                    name = value_type.get("name")
                    type_names.add(name)
                    values = [item.text for item in value_type.findall(XDTO + "enumeration")]
                    # Первое определение выигрывает: xcf/enums загружается
                    # раньше остальных моделей.
                    if values and name not in enums:
                        enums[name] = values
                for prop in package.findall(XDTO + "property"):
                    parsed = _parse_property(prop)
                    if parsed.name:
                        package_properties.setdefault(namespace, []).append(parsed)
                for object_type in package.findall(XDTO + "objectType"):
                    name = object_type.get("name") or ""
                    type_names.add(name)
                    properties = [
                        _parse_property(prop)
                        for prop in object_type.findall(XDTO + "property")
                    ]
                    if name:
                        object_types.setdefault(name, properties)
                    # Стандартные реквизиты и ТЧ описаны в xcf/readable.
                    if (name.startswith("Standard")
                            and name.endswith("Description")):
                        kinds.setdefault(name, properties)
                        continue
                    # Виды метаданных берём только из MDClasses: в моделях
                    # форм/СКД есть свои одноимённые objectType.
                    if namespace != MDCLASSES:
                        continue
                    if name.endswith("ChildObjects"):
                        # Порядок детей конфигурации/объектов: 1С проверяет
                        # его при загрузке (ConfigurationChildObjects).
                        child_objects[name[:-len("ChildObjects")]] = [
                            prop.get("name")
                            for prop in object_type.findall(XDTO + "property")
                        ]
                        continue
                    if not name.endswith("Properties"):
                        # Типы без суффикса Properties (StandardAttributeDescription)
                        # тоже нужны: по ним строятся стандартные реквизиты.
                        kinds[name] = properties
                        continue
                    kind = name[:-len("Properties")]
                    kinds[kind] = properties
        return cls(enums, kinds, type_names, sources, child_objects,
                   object_types, package_properties)

    def properties(self, kind):
        return self.kinds.get(kind, [])

    def type_properties(self, type_name):
        """Свойства любого objectType модели (включая не-MDClasses)."""
        return self.object_types.get(type_name, [])

    def package_property(self, name, namespace=None):
        """Глобальное свойство пакета (не objectType)."""
        for ns, properties in self.package_properties.items():
            if namespace is not None and ns != namespace:
                continue
            for prop in properties:
                if prop.name == name:
                    return prop
        return None

    def has_package_property(self, name, namespace=None):
        return self.package_property(name, namespace) is not None

    def child_object_order(self, kind):
        """Порядок дочерних тегов вида (`Document` -> Attribute, Form, ...)."""
        return list(self.child_objects.get(kind, []))

    def enum_values(self, type_name):
        return self.enums.get(type_name, [])

    def dangling_types(self):
        """Типы свойств, которых нет в загруженных моделях и в XSD."""
        missing = set()
        for properties in self.kinds.values():
            for prop in properties:
                if not prop.type_name:
                    continue
                if prop.is_primitive or prop.type_name in XSD_PRIMITIVES:
                    continue
                if prop.type_name not in self.type_names:
                    missing.add(prop.type_name)
        return sorted(missing)
