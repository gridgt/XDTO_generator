"""Активный формат выгрузки на время сборки.

Версия — это данные (`data/versions.json`), но её нужно знать в глубине
сборки: шаблоны и тела пишут `version="2.20"`, умолчания лежат в
`data/defaults`, а порядок детей — в `data/kinds/child_order`.

Чтобы не протаскивать `xml_version` через каждый вызов, используем
`contextvars`: публичные точки сборки открывают контекст, а `textio` и
`defaults` читают текущее значение. Вложенные контексты допустимы и
восстанавливаются на выходе.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

DEFAULT_XML_VERSION = "2.20"

_CURRENT = ContextVar("xgen_xml_version", default=DEFAULT_XML_VERSION)
_MODEL = ContextVar("xgen_model", default=None)
_SAMPLE = ContextVar("xgen_sample", default=None)


def sample_profile() -> dict:
    return _SAMPLE.get() or {}


@contextmanager
def use_sample(profile: dict):
    """Измерения образца не меняют правила обычных команд генератора."""
    token = _SAMPLE.set(profile)
    try:
        with use(profile["xml_version"]):
            yield
    finally:
        _SAMPLE.reset(token)


def current() -> str:
    return _CURRENT.get() or DEFAULT_XML_VERSION


def key(version: str) -> tuple:
    """Числовой ключ версии: `2.9` < `2.10` < `2.21`."""
    return tuple(int(part) for part in str(version or "").split(".") if part.isdigit())


def at_least(version: str | None, target: str) -> bool:
    return key(version or current()) >= key(target)


def current_model():
    return _MODEL.get()


@contextmanager
def use(xml_version: str | None):
    token = _CURRENT.set(xml_version or DEFAULT_XML_VERSION)
    try:
        yield
    finally:
        _CURRENT.reset(token)


@contextmanager
def use_model(model):
    token = _MODEL.set(model)
    try:
        yield
    finally:
        _MODEL.reset(token)
