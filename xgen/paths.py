"""Пути проекта: только относительно файла, никаких абсолютных литералов.

Правило цели (§2 GOAL.md): привязки к машине нет. Корень проекта —
каталог, в котором лежат `xgen/` и `data/`; всё остальное выводится из него.
"""

from __future__ import annotations

from pathlib import Path

from .errors import GenerateError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA = PROJECT_ROOT / "data"
TEMPLATES = DATA / "templates"
DEFAULTS = DATA / "defaults"
KINDS = DEFAULTS / "kinds"
STANDARD = DEFAULTS / "standard"

# Каталог с телами (формы, макеты, модули): не шаблоны, а готовые артефакты.
BODIES = DATA / "bodies"


def ensure_dirs() -> None:
    for path in (DEFAULTS, KINDS, STANDARD, BODIES):
        path.mkdir(parents=True, exist_ok=True)


def require_empty_output(dst: Path) -> None:
    """Не смешивать результаты запусков и не удалять чужие файлы."""
    if dst.exists() and (not dst.is_dir() or any(dst.iterdir())):
        raise GenerateError("укажите новый или пустой каталог --dst: %s" % dst)


def relative(path: Path) -> str:
    """Путь относительно корня проекта — для отчётов и манифестов."""
    path = Path(path)
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return path.as_posix()
