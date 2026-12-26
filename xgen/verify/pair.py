"""Проверка пары нативной платформой: `/CompareCfg` и сверка с дельтой."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..errors import XgenError
from ..pair import index as pair_index
from ..platform import designer
from ..platform import ibcmd as platform
from ..progress import stage
from ..proof import digest
from ..proof import manifest as proof_manifest


class PairVerifyError(XgenError):
    """Платформа не подтвердила заявленную дельту."""


WINDOWS_PATH_LIMIT = 259


def _win_len(value) -> int:
    """Длина пути в WCHAR UTF-16, как её считает Win32 MAX_PATH."""
    return len(str(value).encode("utf-16-le")) // 2


def _long_path_error(trees, targets) -> str | None:
    """Проверить, что платформенная выгрузка не упрётся в MAX_PATH.

    Конфигуратор и `ibcmd` на Windows молча пропускают файлы, путь которых
    длиннее 259 WCHAR, из-за чего re-export выглядит нормализованным.
    """
    for tree in trees:
        root = Path(tree)
        if not root.is_dir():
            continue
        longest = ""
        longest_len = 0
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            relative_len = _win_len(relative)
            if relative_len > longest_len:
                longest = relative
                longest_len = relative_len
        if not longest:
            continue
        for label, target in targets:
            full = Path(target).resolve() / longest
            if _win_len(full) > WINDOWS_PATH_LIMIT:
                return (
                    "путь %s длиннее %d символов: %s; сократите путь "
                    "набора или рабочего каталога"
                    % (label, WINDOWS_PATH_LIMIT, full))
    return None


def _ensure_within(root, paths) -> None:
    """Отклонить symlink/junction, выводящий путь из разрешённого корня."""
    for path, label in paths:
        try:
            pair_index.resolve_within(root, path, label)
        except pair_index.PairIndexError as error:
            raise PairVerifyError(str(error)) from error


def _check_configuration_paths(set_dir, work, document) -> None:
    entries = [
        (set_dir / "pairs.json", "pairs.json"),
        (set_dir / "compare.json", "compare.json"),
    ]
    work_entries = []
    for case in document["cases"]:
        name = case["name"]
        case_dir = set_dir / name
        entries.append((case_dir, "каталог кейса %s" % name))
        for relative in ("left", "right", "left_platform",
                         "right_platform", "left.cf", "right.cf",
                         "compare.json", "normalization.json",
                         "compare.report.txt"):
            entries.append((case_dir / relative,
                            "%s/%s" % (name, relative)))
        for field in ("left_files", "right_files"):
            side = "left" if field == "left_files" else "right"
            for relative in case.get(field) or ():
                entries.append((case_dir / side / relative,
                                "%s/%s/%s" % (name, side, relative)))
        work_entries.append(
            (work / name, "рабочий каталог %s" % name))
    _ensure_within(set_dir, entries)
    _ensure_within(work, work_entries)


def _ensure_pair_paths(set_dir, work) -> None:
    entries = [
        (set_dir / "pairs.json", "pairs.json"),
        (set_dir / "compare.json", "compare.json"),
        (set_dir / "normalization.json", "normalization.json"),
        (set_dir / "compare.report.txt", "compare.report.txt"),
    ]
    for name in ("left", "right", "left.cf", "right.cf",
                 "left_platform", "right_platform"):
        entries.append((set_dir / name, name))
    _ensure_within(set_dir, entries)
    work_entries = []
    for name in ("left", "right", "left.cf", "right.cf", "main", "right",
                 "designer", "left_platform", "right_platform",
                 "compare.report.txt"):
        work_entries.append((work / name, "work/%s" % name))
    _ensure_within(work, work_entries)


def _load_tree(ibcmd, designer_exe, work: Path, tree) -> None:
    """Загрузить XML-дерево в ИБ (см. `platform.load`)."""
    from ..platform import load

    ok, output = load.load_tree(ibcmd, designer_exe, work, tree)
    if not ok:
        raise PairVerifyError("импорт %s: %s"
                              % (tree, platform.first_error(output)))


def build_cf(ibcmd, work: Path, tree: Path, cf: Path,
             designer_exe=None) -> Path:
    """Собрать `.cf` из дерева: создание ИБ + сохранение конфигурации."""
    work = Path(work)
    with stage("импорт %s" % Path(tree).name):
        _load_tree(ibcmd, designer_exe, work, tree)
    database = work / "ib"
    with stage("сборка %s" % Path(cf).name):
        ok, output = platform.save_config(ibcmd, work, database, cf)
        if not ok:
            raise PairVerifyError("сохранение .cf: %s"
                                  % platform.first_error(output))
    return Path(cf)


def _check_collision(document: dict, report: dict, mapping: str) -> dict:
    """По имени объекты равны, по UUID каждый есть только на одной стороне."""
    name, kind = document["object"]["name"], document["kind"]
    objects = report["objects"]
    if mapping == "ByObjectName":
        expected = []
    elif mapping == "ByObjectIDs":
        expected = ["only_in_first", "only_in_second"]
    else:
        raise PairVerifyError("неизвестный режим сопоставления: %s" % mapping)
    states = sorted(item["state"] for item in objects)
    if (states != expected or (report.get("configuration") or {}).get("properties")
            or any(item["kind"] != kind or item["name"] != name for item in objects)):
        raise PairVerifyError(
            "collision %s для %s.%s: ожидались %s, получены %s"
            % (mapping, kind, name, expected, states))
    return {"object": "%s.%s" % (kind, name), "kind": kind,
            "properties": [], "states": states}


def check_report(document: dict, report: dict, *, mapping: str | None = None) -> dict:
    """Проверить фактические различия с учётом сценария и сопоставления."""
    if document.get("case") == "structural/collision":
        return _check_collision(
            document, report, mapping or document.get("compare_mapping") or "ByObjectIDs")
    expected = document["object"]
    objects = list(report.get("objects", []))
    root = report.get("configuration")
    if isinstance(root, dict) and root.get("name") == expected["name"]:
        objects.append(root)
    changed = [item for item in objects
               if item["name"] == expected["name"]
               and item["state"] == "changed"]
    if len(changed) != 1:
        raise PairVerifyError(
            "ожидался один изменённый объект %s, найдено %d"
            % (expected["name"], len(changed)))
    if not changed[0]["properties"]:
        raise PairVerifyError("у объекта нет изменённых свойств в отчёте")
    others = [item for item in report["objects"]
              if item["name"] != expected["name"]]
    if others:
        raise PairVerifyError("лишние объекты в отчёте: %s"
                              % ", ".join(item["full_name"] for item in others[:3]))
    return {
        "object": changed[0]["full_name"],
        "kind": changed[0]["kind"],
        "properties": changed[0]["properties"],
    }


def keep_cf(work: Path, target: Path) -> dict:
    """Перенести `.cf` обеих сторон из рабочего каталога в набор.

    `shutil.move` на том же томе — переименование (мгновенно); копирование
    остаётся только при переходе между дисками (например, RAM → HDD).
    """
    work = Path(work)
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    result = {}
    for side in ("left", "right"):
        source = work / ("%s.cf" % side)
        if source.is_file():
            destination = target / ("%s.cf" % side)
            if destination.exists():
                destination.unlink()
            shutil.move(str(source), str(destination))
            result[side] = destination.name
    return result


def keep_platform(work: Path, target: Path) -> dict:
    """Перенести платформенные экспорты `left_platform`/`right_platform`.

    Каталог — единица переноса: на одном томе это rename каталога, а не
    ~20 тыс. отдельных `copy2`, которые занимали больше двух минут.
    """
    work = Path(work)
    target = Path(target)
    result = {}
    for side in ("left", "right"):
        source = work / ("%s_platform" % side)
        if source.is_dir():
            destination = target / ("%s_platform" % side)
            if destination.exists():
                shutil.rmtree(destination)
            shutil.move(str(source), str(destination))
            result[side] = destination.name
    return result


NORMALIZATION_IGNORED = ("ConfigDumpInfo.xml", "WSDefinition.xml")


def compare_platform(input_tree: Path, platform_tree: Path) -> dict:
    """Сравнить вход нашего генератора и платформенный re-export."""
    input_files = digest.tree_files(Path(input_tree))
    platform_files = digest.tree_files(Path(platform_tree))

    def key(path: str) -> bool:
        return not path.endswith(NORMALIZATION_IGNORED)

    first = {path: data for path, data in input_files.items() if key(path)}
    second = {path: data for path, data in platform_files.items() if key(path)}
    only_input = sorted(set(first) - set(second))
    only_platform = sorted(set(second) - set(first))
    different = sorted(path for path in set(first) & set(second)
                       if first[path] != second[path])
    return {
        "only_input": only_input,
        "only_platform": only_platform,
        "different": different,
        "clean": not (only_input or only_platform or different),
    }



def compare_sides(ibcmd, designer_exe, left_tree, right_tree, work, *,
                  mapping: str = "ByObjectIDs",
                  report_name: str = "compare.report.txt",
                  report_type: str = "Brief",
                  language: str | None = None) -> dict:
    """Собрать `.cf` правой стороны и сравнить с левой (`/CompareCfg`)."""
    work = Path(work)
    for tree, side in ((Path(right_tree), "right"), (Path(left_tree), "left")):
        error = _long_path_error(
            [tree],
            [("work/%s_platform" % side, work / ("%s_platform" % side))])
        if error:
            raise PairVerifyError(error)
    right_work = work / "right"
    right_cf = work / "right.cf"
    with stage("right: импорт XML в ИБ"):
        _load_tree(ibcmd, designer_exe, right_work, Path(right_tree))
    with stage("right: сборка right.cf"):
        ok, output = platform.save_config(
            ibcmd, right_work, right_work / "ib", right_cf)
        if not ok:
            raise PairVerifyError("сохранение right.cf: %s"
                                  % platform.first_error(output))
    main_work = work / "main"
    main_ib = main_work / "ib"
    with stage("left: импорт XML в ИБ"):
        _load_tree(ibcmd, designer_exe, main_work, Path(left_tree))
    with stage("left: сборка left.cf"):
        left_cf = work / "left.cf"
        ok, output = platform.save_config(ibcmd, main_work, main_ib, left_cf)
        if not ok:
            raise PairVerifyError("сохранение left.cf: %s"
                                  % platform.first_error(output))
    with stage("left: выгрузка left_platform"):
        ok, output = platform.export_config(
            ibcmd, main_work, main_ib, work / "left_platform")
        if not ok:
            raise PairVerifyError("экспорт left_platform: %s"
                                  % platform.first_error(output))
    with stage("right: выгрузка right_platform"):
        ok, output = platform.export_config(
            ibcmd, right_work, right_work / "ib", work / "right_platform")
        if not ok:
            raise PairVerifyError("экспорт right_platform: %s"
                                  % platform.first_error(output))
    with stage("/CompareCfg"):
        return designer.compare_cfg(
            designer_exe, work / "designer", main_ib, right_cf,
            work / report_name, mapping=mapping, report_type=report_type,
            language=language)


def _sides_with_retry(ibcmd, designer_exe, left_tree, right_tree, work, *,
                      mapping: str, report_type: str,
                      language: str | None = None,
                      attempts: int = 3) -> dict:
    """`/CompareCfg` с повторами на сбой процесса `ibcmd`.

    Если импорт упал без `[ERROR]` в выводе (процесс завершился сам),
    это флап платформы, а не отказ данных: повторяем, сохраняя лог
    каждой попытки рядом с рабочим каталогом.
    """
    work = Path(work)
    for attempt in range(1, attempts + 1):
        try:
            return compare_sides(ibcmd, designer_exe, left_tree, right_tree,
                                 work, mapping=mapping,
                                 report_type=report_type,
                                 language=language)
        except PairVerifyError as error:
            text = str(error)
            # Таймаут — не флап: повторять бессмысленно, зависший импорт
            # снова займёт всё время.
            if "[ERROR]" in text or "timeout" in text.lower() \
                    or attempt == attempts:
                raise
            import time

            for refusal in work.rglob("refusals.jsonl"):
                target = work.parent / ("%s.attempt%d.jsonl"
                                        % (work.name, attempt))
                shutil.copy2(refusal, target)
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True, exist_ok=True)
            time.sleep(3)
    raise PairVerifyError("сравнение не выполнено")


def verify(ibcmd, designer_exe, pair_dir, work, *, platform_version: str,
           xml_version: str, mapping: str | None = None,
           report_type: str = "Brief", language: str | None = None) -> dict:
    """Собрать `.cf` обеих сторон и прогнать `/CompareCfg`."""
    pair_dir = Path(pair_dir)
    document = json.loads((pair_dir / "pair.json").read_text(encoding="utf-8"))
    if document.get("case") == "structural/extension-adopted":
        raise PairVerifyError(
            "для CFE с общей базой используйте gen pair-structural "
            "--case extension-adopted --verify в новом каталоге")
    work = Path(work).resolve()
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    if mapping is None:
        mapping = document.get("compare_mapping") or "ByObjectIDs"

    report = _sides_with_retry(ibcmd, designer_exe, pair_dir / "left",
                               pair_dir / "right", work, mapping=mapping,
                               report_type=report_type, language=language)
    checked = check_report(document, report, mapping=mapping)
    cf, platform_dirs, normalization, clean = _save_pair_artifacts(
        work, pair_dir, report)
    status = "platform_proven" if clean else "platform_normalized"
    result = {
        "schema_version": 1,
        "kind": "pair",
        "set": document["case"],
        "object": document["object"],
        "delta": document["delta"],
        "cf": cf,
        "platform": platform_dirs,
        "normalization": normalization,
        "evidence": {
            "status": status,
            "platform_version": platform_version,
            "source_version": xml_version,
            "mapping": mapping,
            "report_type": report_type,
            "rounds": "left cf + right cf -> /CompareCfg (read-only)",
        },
        "compare": checked,
        "report": report,
    }
    proof_manifest.safe_target(
        pair_dir, pair_dir / "compare.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def _move_current_platform(work: Path, target: Path) -> dict:
    work = Path(work)
    for side in ("left", "right"):
        source = work / ("%s_platform" % side)
        if not source.is_dir():
            raise PairVerifyError(
                "нет платформенной выгрузки текущего запуска: %s" % side)
    return keep_platform(work, target)


def _platform_normalization(pair_dir: Path):
    """Сравнить обе стороны с обязательными платформенными выгрузками."""
    pair_dir = Path(pair_dir)
    normalization = {}
    for side in ("left", "right"):
        platform_root = pair_dir / ("%s_platform" % side)
        if not platform_root.is_dir():
            raise PairVerifyError(
                "нет платформенной выгрузки %s: %s"
                % (side, platform_root))
        normalization[side] = compare_platform(
            pair_dir / side, platform_root)
    clean = all(item["clean"] for item in normalization.values())
    return normalization, clean


def _save_pair_artifacts(work: Path, pair_dir: Path, report: dict):
    """Сохранить .cf, платформенные выгрузки и нормализацию пары."""
    raw_report = Path(work) / "compare.report.txt"
    if raw_report.is_file():
        proof_manifest.copy_within(
            pair_dir, raw_report, Path(pair_dir) / "compare.report.txt")
    cf = keep_cf(work, pair_dir)
    platform_dirs = _move_current_platform(work, pair_dir)
    normalization, clean = _platform_normalization(pair_dir)
    proof_manifest.safe_target(
        pair_dir, Path(pair_dir) / "normalization.json").write_text(
        json.dumps({"schema_version": 1, "kind": "pair-normalization",
                    "sides": normalization, "clean": clean},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return cf, platform_dirs, normalization, clean


def _configuration_case_entry(case: dict) -> dict:
    return {
        "name": case.get("name"),
        "property": case.get("property"),
        "expected": case.get("expected", "changed"),
        "status": "error",
        "clean": False,
        "properties": [],
    }


def _configuration_case_result(case: dict, entry: dict, report: dict, *,
                               platform_version: str, xml_version: str,
                               mapping: str, report_type: str) -> dict:
    return {
        "schema_version": 1,
        "kind": "configuration-pair",
        "set": case["name"],
        "evidence": {
            "status": ("platform_proven" if entry.get("clean")
                       else "platform_normalized"),
            "platform_version": platform_version,
            "source_version": xml_version,
            "mapping": mapping,
            "report_type": report_type,
        },
        "compare": entry,
        "report": report,
    }


def _configuration_body_confirmed(case_dir: Path, case: dict) -> bool:
    left_files = set(case.get("left_files") or [])
    right_files = set(case.get("right_files") or [])
    relatives = left_files | right_files
    if not relatives:
        return True
    for side, expected in (("left", left_files), ("right", right_files)):
        input_root = case_dir / side
        platform_root = case_dir / ("%s_platform" % side)
        for relative in relatives:
            exported = platform_root / relative
            if relative in expected:
                source = input_root / relative
                if not source.is_file() or not exported.is_file():
                    return False
                if source.read_bytes() != exported.read_bytes():
                    return False
            elif exported.exists():
                return False
    return True


def _configuration_body_differs(case_dir: Path, case: dict) -> bool:
    relatives = set(case.get("left_files") or {}) | set(
        case.get("right_files") or {})
    for relative in relatives:
        left = case_dir / "left" / relative
        right = case_dir / "right" / relative
        left_bytes = left.read_bytes() if left.is_file() else None
        right_bytes = right.read_bytes() if right.is_file() else None
        if left_bytes != right_bytes:
            return True
    return False


def _check_configuration_property_delta(case: dict,
                                        properties: list) -> None:
    """Не пропустить посторонние изменения свойства в property-кейсе."""
    declared = case.get("property")
    if not declared or case.get("body") or declared.startswith("Body."):
        return
    names = _leaves_by_name(report_leaves(properties))
    if not names:
        raise PairVerifyError(
            "у свойства %s нет изменённых свойств в отчёте" % declared)
    allowed = set(platform_delta_table().get(
        ("Configuration", declared), []))
    if declared in names:
        extras = [name for name in names
                  if name != declared and name not in allowed]
        if extras:
            raise PairVerifyError(
                "дельта Configuration содержит посторонние свойства: %s"
                % ", ".join(extras[:3]))
        return
    extras = [name for name in names if name not in allowed]
    if len(extras) != 1:
        raise PairVerifyError(
            "дельта Configuration шире объявленного свойства %s: %s"
            % (declared, ", ".join(names[:3])))


def _configuration_case_status(case_dir: Path, case: dict,
                               report: dict) -> str:
    root = report.get("configuration") or {}
    properties = root.get("properties") or []
    changed = bool(properties) or root.get("state") == "changed"
    if case.get("expected", "changed") == "equal":
        if changed:
            raise PairVerifyError(
                "Configuration изменилась, ожидалось равенство")
        return "equal"
    if not (changed or (case.get("body")
                        and _configuration_body_differs(case_dir, case))):
        raise PairVerifyError("Configuration не изменилась")
    if case.get("body") and not _configuration_body_confirmed(
            case_dir, case):
        raise PairVerifyError("тело не подтверждено платформенной выгрузкой")
    _check_configuration_property_delta(case, properties)
    return "changed"


def _verify_configuration_case(ibcmd, designer_exe, set_dir: Path,
                               case: dict, work: Path, *,
                               platform_version: str, xml_version: str,
                               mapping: str, report_type: str,
                               language: str | None) -> dict:
    entry = _configuration_case_entry(case)
    if case.get("error"):
        entry["error"] = str(case["error"])
        return entry
    case_dir = set_dir / case["name"]
    case_work = work / case["name"]
    if case_work.exists():
        shutil.rmtree(case_work)
    case_work.mkdir(parents=True)
    try:
        for side in ("left", "right"):
            error = _long_path_error(
                [case_dir / side],
                [("case_work", case_work / ("%s_platform" % side)),
                 ("case_dir", case_dir / ("%s_platform" % side))])
            if error:
                raise PairVerifyError(error)
        report = _sides_with_retry(
            ibcmd, designer_exe, case_dir / "left", case_dir / "right",
            case_work, mapping=mapping, report_type=report_type,
            language=language)
        cf, platform_dirs, normalization, clean = _save_pair_artifacts(
            case_work, case_dir, report)
        status = _configuration_case_status(case_dir, case, report)
        root = report.get("configuration") or {}
        properties = root.get("properties") or []
        entry.update({
            "status": status,
            "clean": clean,
            "properties": [
                {"name": prop.get("name"), "state": prop.get("state")}
                for prop in properties
            ],
            "cf": cf,
            "platform": platform_dirs,
            "normalization": normalization,
        })
        case_result = _configuration_case_result(
            case, entry, report, platform_version=platform_version,
            xml_version=xml_version, mapping=mapping,
            report_type=report_type)
        proof_manifest.safe_target(
            case_dir, case_dir / "compare.json").write_text(
            json.dumps(case_result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    except Exception as error:  # noqa: BLE001 - ошибка конкретной пары
        entry["status"] = "error"
        entry["error"] = str(error)
    return entry


def _configuration_inputs_digest(set_dir: Path, cases: list) -> str:
    files = {"pairs.json": (set_dir / "pairs.json").read_bytes()}
    for case in cases:
        if not isinstance(case, dict):
            continue
        name = str(case.get("name") or "")
        if not name:
            continue
        for side in ("left", "right"):
            base = set_dir / name / side
            if not base.is_dir():
                continue
            for relative, data in digest.tree_files(base).items():
                files["%s/%s/%s" % (name, side, relative)] = data
    return digest.files_digest(files)


def _configuration_cf_snapshot(files: dict[str, bytes]) -> dict:
    cf_files = {
        relative: data for relative, data in files.items()
        if relative.endswith(".cf")
    }
    return {
        "files": [
            {"path": relative, "size": len(data),
             "sha256": digest.sha256(data)}
            for relative, data in sorted(cf_files.items())
        ],
        "sha256": digest.files_digest(cf_files),
    }


def _configuration_inputs_from_files(files: dict[str, bytes],
                                     cases: list) -> str:
    selected = {}
    if "pairs.json" in files:
        selected["pairs.json"] = files["pairs.json"]
    for case in cases:
        if not isinstance(case, dict):
            continue
        name = str(case.get("name") or "")
        if not name:
            continue
        for side in ("left", "right"):
            prefix = "%s/%s/" % (name, side)
            selected.update(
                (relative, data) for relative, data in files.items()
                if relative.startswith(prefix))
    return digest.files_digest(selected)


def _configuration_snapshot(set_dir: Path) -> tuple[dict, set]:
    files = {}
    dirs = set()
    for path in sorted(set_dir.rglob("*")):
        relative = path.relative_to(set_dir).as_posix()
        if path.is_dir():
            dirs.add(relative)
        elif path.is_file():
            if relative == "manifest.json" \
                    or path.name == digest.DUMP_INFO:
                continue
            data = path.read_bytes()
            if digest.is_coverage_report_data(data):
                continue
            files[relative] = data
    return files, dirs


def _configuration_artifacts_error(files: dict[str, bytes], dirs: set,
                                   cases: list, entries: list) -> str | None:
    missing = []
    for case, entry in zip(cases, entries):
        if entry["status"] == "error":
            continue
        name = case["name"]
        for relative in ("left.cf", "right.cf", "compare.json",
                         "normalization.json"):
            path = "%s/%s" % (name, relative)
            if path not in files:
                missing.append(path)
        for side in ("left", "right"):
            path = "%s/%s_platform" % (name, side)
            if path not in dirs:
                missing.append(path)
    if missing:
        return ("нет артефактов проверки Configuration: %s"
                % ", ".join(sorted(missing)[:4]))
    return None


def _file_records(files: dict[str, bytes]) -> list[dict]:
    return [
        {"path": relative, "size": len(data),
         "sha256": digest.sha256(data)}
        for relative, data in sorted(files.items())
    ]


def pair_inputs_digest(set_dir) -> str:
    """Дайджест входов основной парной матрицы без артефактов проверки."""
    set_dir = Path(set_dir)
    index = set_dir / "pairs.json"
    if not index.is_file():
        raise PairVerifyError("нет пар: %s" % index)
    files = {"pairs.json": index.read_bytes()}
    for side in ("left", "right"):
        base = set_dir / side
        if not base.is_dir():
            raise PairVerifyError("нет дерева основной пары: %s" % base)
        for relative, data in digest.tree_files(base).items():
            files["%s/%s" % (side, relative)] = data
    return digest.files_digest(files)


def read_pair_index(set_dir) -> dict:
    set_dir = Path(set_dir)
    index = set_dir / "pairs.json"
    if not index.is_file():
        raise PairVerifyError("нет пар: %s" % index)
    try:
        pair_index.resolve_within(set_dir, index, "pairs.json")
        document = json.loads(index.read_text(encoding="utf-8"))
    except (pair_index.PairIndexError, OSError, ValueError) as error:
        raise PairVerifyError("не читается pairs.json: %s" % error) from error
    try:
        if isinstance(document, dict) \
                and document.get("case") == "configuration/pair":
            pair_index.validate_configuration_index(document)
        else:
            pair_index.validate_matrix_index(document)
    except pair_index.PairIndexError as error:
        raise PairVerifyError(str(error)) from error
    return document


def read_configuration_index(set_dir) -> dict:
    set_dir = Path(set_dir)
    index = set_dir / "pairs.json"
    if not index.is_file():
        raise PairVerifyError("нет пар Configuration: %s" % index)
    try:
        pair_index.resolve_within(set_dir, index, "pairs.json")
        document = json.loads(index.read_text(encoding="utf-8"))
    except (pair_index.PairIndexError, OSError, ValueError) as error:
        raise PairVerifyError(
            "не читается pairs.json Configuration: %s" % error) from error
    try:
        pair_index.validate_configuration_index(document)
    except pair_index.PairIndexError as error:
        raise PairVerifyError(str(error)) from error
    return document


def _configuration_pairs_result(set_dir: Path, document: dict,
                                entries: list[dict], inputs: str,
                                configuration_cf: dict) -> dict:
    errors = sum(1 for item in entries if item["status"] == "error")
    normalized = sum(1 for item in entries
                     if item["status"] != "error" and not item["clean"])
    status = ("platform_refused" if errors
              else "platform_normalized" if normalized
              else "platform_proven")
    objects = document.get("objects")
    if not isinstance(objects, int):
        objects = len(entries)
    return {
        "schema_version": 1,
        "kind": "configuration-pairs",
        "set": set_dir.name,
        "objects": objects,
        "excluded": len(document.get("excluded") or []),
        "cases": entries,
        "errors": errors,
        "normalized": normalized,
        "inputs_sha256": inputs,
        "configuration_cf": configuration_cf,
        "evidence": {
            "status": status,
            "platform_version": None,
            "source_version": None,
            "mapping": None,
            "report_type": None,
            "rounds": "left cf + right cf -> /CompareCfg + re-export per case",
        },
    }


def validate_configuration_declaration(declaration: dict,
                                       document: dict) -> None:
    """Сверить объявление `configuration` верхнего `pairs.json` с индексом."""
    if not isinstance(declaration, dict):
        raise PairVerifyError("configuration должен быть объектом")
    if "objects" in declaration \
            and declaration.get("objects") != document.get("objects"):
        raise PairVerifyError(
            "объявление Configuration.objects не совпадает с вложенным "
            "индексом: %r != %r"
            % (declaration.get("objects"), document.get("objects")))
    if "excluded" in declaration:
        declared = declaration.get("excluded")
        actual = document.get("excluded")
        declared_count = len(declared) if isinstance(declared, list) \
            else declared
        actual_count = len(actual) if isinstance(actual, list) else actual
        if declared_count != actual_count:
            raise PairVerifyError(
                "объявление Configuration.excluded не совпадает с вложенным "
                "индексом: %r != %r" % (declared, actual))
    if "cases" not in declaration:
        return
    declared_cases = declaration.get("cases")
    actual_cases = document.get("cases")

    def signatures(cases):
        result = []
        for case in cases or []:
            if not isinstance(case, dict):
                return None
            result.append((
                case.get("name"), case.get("property"),
                case.get("expected"), bool(case.get("error")),
                tuple(case.get("left_files") or ()),
                tuple(case.get("right_files") or ()),
            ))
        return result

    declared_sig = signatures(declared_cases)
    actual_sig = signatures(actual_cases)
    if declared_sig is None or declared_sig != actual_sig:
        raise PairVerifyError(
            "перечень кейсов Configuration не совпадает с вложенным "
            "индексом")


def verify_configuration_pairs(ibcmd, designer_exe, set_dir, work, *,
                               platform_version: str, xml_version: str,
                               mapping: str = "ByObjectIDs",
                               report_type: str = "Brief",
                               language: str | None = None,
                               declaration: dict | None = None) -> dict:
    """Проверить каждую корневую пару Configuration/<case>/left|right.

    Сверка входов и снимка — best-effort: она обнаруживает изменения
    известных файлов и снимка до записи manifest.json, но не защищает от
    добавления произвольных новых файлов в оставшееся окно. Физические пути
    (после resolve) обязаны оставаться внутри `set_dir`/`work`.
    """
    set_dir = Path(set_dir)
    document = read_configuration_index(set_dir)
    if declaration is not None:
        validate_configuration_declaration(declaration, document)
    work = Path(work).resolve()
    _check_configuration_paths(set_dir, work, document)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    cases = [case for case in document["cases"] if not case.get("error")]
    inputs = _configuration_inputs_digest(set_dir, cases)
    entries = [
        _verify_configuration_case(
            ibcmd, designer_exe, set_dir, case, work,
            platform_version=platform_version, xml_version=xml_version,
            mapping=mapping, report_type=report_type, language=language)
        for case in cases
    ]
    declaration_error = None
    if declaration is not None:
        try:
            validate_configuration_declaration(
                declaration, read_configuration_index(set_dir))
        except Exception as error:  # noqa: BLE001 - гонка перечня кейсов
            declaration_error = str(error)
    snapshot, dirs = _configuration_snapshot(set_dir)
    result = _configuration_pairs_result(
        set_dir, document, entries, inputs,
        _configuration_cf_snapshot(snapshot))
    result["evidence"].update({
        "platform_version": platform_version,
        "source_version": xml_version,
        "mapping": mapping,
        "report_type": report_type,
    })

    def mark_changed(message: str) -> None:
        result["evidence"]["status"] = "platform_refused"
        result["evidence"]["error"] = message
        result["errors"] = max(result["errors"], 1)

    if declaration_error:
        mark_changed("декларация Configuration не совпала: %s"
                     % declaration_error)
    if _configuration_inputs_from_files(snapshot, cases) != inputs:
        mark_changed("входы Configuration изменены во время проверки")
    missing = _configuration_artifacts_error(
        snapshot, dirs, cases, entries)
    if missing:
        mark_changed(missing)
    payload = (json.dumps(result, ensure_ascii=False, indent=2)
               + "\n").encode("utf-8")
    snapshot["compare.json"] = payload
    proof_manifest.safe_target(
        set_dir, set_dir / "compare.json").write_bytes(payload)
    result["files"] = _file_records(snapshot)
    return result


def report_leaves(properties: list[dict]) -> list[dict]:
    """Листья дерева свойств отчёта: у них нет вложенных потомков.

    `Brief` даёт один уровень — листья совпадают со свойствами. `Full`
    вкладывает реквизиты и значения, поэтому «изменено ровно одно свойство»
    проверяется по листьям, а не по всем строкам.
    """
    leaves = []
    for index, item in enumerate(properties):
        depth = item.get("depth", 0)
        is_leaf = True
        for later in properties[index + 1:]:
            later_depth = later.get("depth", 0)
            if later_depth <= depth:
                break
            is_leaf = False
        if is_leaf:
            leaves.append(item)
    return leaves


def platform_delta_table() -> dict:
    """Разрешённые платформенные дельты: (вид, свойство) → [RU-имена].

    Зависимые свойства платформа меняет вместе с проверяемым (например,
    значение заполнения общего реквизита зависит от типа). Факт фиксируется
    в данных с причиной, а не угадывается в коде.
    """
    from .. import paths

    path = paths.DATA / "pairs" / "platform_delta.json"
    if not path.is_file():
        return {}
    document = json.loads(path.read_text(encoding="utf-8"))
    return {(item["kind"], item["property"]): item.get("extra") or []
            for item in document.get("cases") or []}


def _leaves_by_name(leaves) -> list[str]:
    names = []
    for leaf in leaves:
        if leaf["name"] not in names:
            names.append(leaf["name"])
    return names


def check_matrix(document: dict, report: dict,
                 platform=None) -> dict:
    """Отчёт `/CompareCfg` обязан перечислить ровно кейсы матрицы."""
    cases = document["cases"]
    expected = {item["name"]: item["property"] for item in cases}
    equal = {item["name"] for item in cases
             if item.get("expected") == "equal"}
    # Тело (графическая схема, стиль, агрегаты) платформа показывает не
    # свойством, а отдельным разделом отчёта. Для таких кейсов достаточно
    # факта `changed`: файлы уже сравнены при сборке пары.
    body_cases = {item["name"] for item in cases
                  if item.get("family") == "body" or item.get("form")}
    # Дочерний кейс печатается двумя объектами: сам владелец без свойств и
    # вложенный ребёнок (`Справочник.X.Реквизит.Y`) с одним свойством.
    child_cases = {item["name"]: item for item in cases
                   if item.get("family") == "child"}
    property_children = {key: item for key, item in child_cases.items()
                         if not item["child"].get("mode")}
    presence_children = {key: item for key, item in child_cases.items()
                         if item["child"].get("mode")}

    def match_child(item, source: dict) -> dict | None:
        name = item.get("name") or ""
        full = item.get("full_name") or ""
        for parent, case in source.items():
            if case["child"]["name"] == name and parent in full:
                return case
        return None

    def match_added(item) -> dict | None:
        name = item.get("name") or ""
        full = item.get("full_name") or ""
        for parent, case in presence_children.items():
            if case["child"].get("added_name") == name and parent in full:
                return case
        return None

    def stored_child(side: str, parent: str, name: str) -> bool:
        """Есть ли ребёнок у конкретного объекта в обратной выгрузке."""
        if not platform or side not in platform:
            return False
        root = Path(platform[side])
        if not root.is_dir():
            return False
        marker = "<Name>%s</Name>" % name
        for path in root.rglob("*.xml"):
            # Только файлы этого объекта (или его каталог для внешних
            # детей), иначе одноимённый ребёнок другого кейса даст
            # ложное подтверждение.
            if path.stem != parent and parent not in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8-sig", errors="ignore")
            except OSError:
                continue
            if marker in text:
                return True
        return False

    def raw_child_line(parent: str, child: str) -> str | None:
        """Строка отчёта про вложенного ребёнка — когда лист не выведен."""
        raw = report.get("raw") or ""
        for line in raw.splitlines():
            stripped = line.rstrip()
            if parent not in stripped or not stripped.endswith("." + child):
                continue
            if any(mark in stripped for mark in ("***", "<--", "-->", "<---")):
                return stripped
        return None

    def body_confirmed_by_export(case: dict) -> bool:
        """Тело изменено, если платформенная выгрузка содержит заявленную дельту."""
        if not platform or "left" not in platform or "right" not in platform:
            return False
        left_root = Path(platform["left"])
        right_root = Path(platform["right"])
        if not left_root.is_dir() or not right_root.is_dir():
            return False
        left_expected = set(case.get("left_files") or ())
        right_expected = set(case.get("right_files") or ())
        if not left_expected and not right_expected:
            return False
        files = list(case.get("files") or ())
        if not files and case.get("file"):
            files = [case["file"]]
        if not files:
            return False
        differing = False
        for relative in files:
            left = left_root / relative
            right = right_root / relative
            left_bytes = left.read_bytes() if left.is_file() else None
            right_bytes = right.read_bytes() if right.is_file() else None
            if (relative in left_expected) != (left_bytes is not None):
                return False
            if (relative in right_expected) != (right_bytes is not None):
                return False
            if left_bytes != right_bytes:
                differing = True
        return differing

    changed_all = [item for item in report.get("objects", [])
                   if item["state"] == "changed"]
    # Платформа помечает «changed» и производные типы объекта (Объект,
    # Ссылка, Выборка, Список) без единого свойства: это не дельта
    # матрицы. У ожидаемого кейса свойств быть обязано, иначе теряется
    # сам смысл проверки.
    from ..cases import helpers as helper_cases

    helper_names = {ref.split(".", 1)[-1]
                    for ref in helper_cases.ref_names()}
    changed, changed_children, added_children, ignored = [], [], [], []
    for item in changed_all:
        leaves = report_leaves(item["properties"])
        name = item["name"]
        # Служебные объекты могут отличаться только в паре `WriteMode`
        # (регистратор есть на стороне RecorderSubordinate).
        if name in helper_names:
            ignored.append(item["full_name"])
            continue
        # Форма — отдельный объект в отчёте, но для матрицы это часть
        # свойства-ссылки (`Default*Form`), а не самостоятельный кейс.
        if name not in expected and ".Форма." in (item.get("full_name") or ""):
            ignored.append(item["full_name"])
            continue
        if name in body_cases:
            changed.append((item, leaves))
            continue
        child = match_child(item, property_children)
        if child is not None:
            names = _leaves_by_name(leaves)
            if not names and not child["child"].get("eds") \
                    and raw_child_line(child["name"],
                                       child["child"]["name"]) is None:
                raise PairVerifyError(
                    "у ребёнка %s нет изменённых свойств"
                    % item["full_name"])
            # У ребёнка платформа может показать зависимые свойства
            # (смена типа тянет значение заполнения): принимаем все листья,
            # первый считаем проверяемым. Если лист не выведен, факт
            # изменения подтверждает строка отчёта (raw_child_line).
            changed_children.append((item, names, child))
            continue
        if name in child_cases:
            if leaves:
                raise PairVerifyError(
                    "у корня %s есть свойства, ожидался только ребёнок"
                    % item["full_name"])
            changed.append((item, leaves))
            continue
        if leaves:
            changed.append((item, leaves))
            continue
        if name in expected:
            # Регистр может встретиться второй раз как движение документа-
            # помощника: у этой записи свойств нет, у корневой — есть.
            if any(other["name"] == name
                   and report_leaves(other["properties"])
                   for other in changed_all):
                ignored.append(item["full_name"])
                continue
            raise PairVerifyError(
                "у кейса %s нет изменённых свойств" % item["full_name"])
        ignored.append(item["full_name"])
    for item in report.get("objects", []):
        if item["state"] not in ("only_in_second", "only_in_first"):
            continue
        case = match_added(item)
        if case is None:
            continue
        added_children.append((item, case))
    names = {item["name"] for item, _ in changed}
    missing = sorted(set(expected) - names - equal)
    # `/CompareCfg` не печатает изменения некоторых бинарных тел
    # (например, `Interface.bin`), но платформа сохраняет их в выгрузке.
    # Для таких кейсов доказательство — различие файлов в re-export.
    case_by_name = {item["name"]: item for item in cases}
    implicit_bodies = set()
    for name in list(missing):
        case = case_by_name.get(name)
        if not case or case.get("family") != "body" \
                or case.get("expected", "changed") == "equal":
            continue
        if not body_confirmed_by_export(case):
            continue
        implicit_bodies.add(name)
        missing.remove(name)
        changed.append(({
            "full_name": case.get("property") or name,
            "name": name,
            "state": "changed",
            "properties": [],
        }, []))
    names = {item["name"] for item, _ in changed}
    done_children = {case["name"] for _, _, case in changed_children}
    missing_children = sorted(set(property_children) - done_children)
    done_added = {case["name"] for _, case in added_children}
    missing_added = sorted(set(presence_children) - done_added)
    # Парсер отчёта может не увидеть вложенного ребёнка (сложная
    # вложенность). Тогда подтверждаем кейс по строке исходного отчёта.
    for parent in list(missing_children):
        case = property_children[parent]
        line = raw_child_line(parent, case["child"]["name"])
        if line is None:
            continue
        missing_children.remove(parent)
        done_children.add(parent)
        record = {"full_name": "%s.%s" % (parent, case["child"]["name"]),
                  "name": case["child"]["name"], "state": "changed"}
        changed_children.append((record, [], case))
    for parent in list(missing_added):
        case = presence_children[parent]
        added = case["child"]["added_name"]
        line = raw_child_line(parent, added)
        confirmed = (line is not None
                     and any(mark in line for mark in ("<--", "-->",
                                                       "<---")))
        # Платформа иногда не печатает добавление ребёнка в отчёте, но
        # сохраняет его в выгрузке: тогда доказательство — файловый факт.
        if not confirmed:
            confirmed = (stored_child("right", parent, added)
                         and not stored_child("left", parent, added))
        if not confirmed:
            continue
        missing_added.remove(parent)
        done_added.add(parent)
        record = {"full_name": "%s.%s" % (parent,
                                          case["child"]["added_name"]),
                  "name": case["child"]["added_name"],
                  "state": "only_in_second"}
        added_children.append((record, case))
    # Корень presence-кейса платформа может не помечать: добавление
    # ребёнка уже подтверждено отчётом или выгрузкой.
    implicit_roots = done_added - names
    missing = [name for name in missing if name not in implicit_roots]
    # Смена TemplateType печатается группой «Тип макетов различается», без
    # отдельного объекта кейса.
    template_names = {item["name"] for item in cases
                      if item.get("property") == "Template.TemplateType"}
    implicit_templates = set()
    if "Тип макетов различается" in (report.get("raw") or ""):
        implicit_templates = set(missing) & template_names
        missing = [name for name in missing if name not in implicit_templates]
        ignored.extend("Template.TemplateType:%s" % name
                       for name in implicit_templates)
    extra = sorted(names - set(expected))
    if missing or extra or missing_children or missing_added:
        raise PairVerifyError(
            "набор изменённых объектов не совпал: нет [%s], лишние [%s], "
            "дети без изменений [%s], дети без добавления [%s]"
            % (", ".join(missing[:3]), ", ".join(extra[:3]),
               ", ".join(missing_children[:3]),
               ", ".join(missing_added[:3])))
    changed_equal = sorted(equal & names)
    if changed_equal:
        raise PairVerifyError("кейсы, ожидаемые равными, изменились: %s"
                              % ", ".join(changed_equal[:3]))
    expected_count = (len(expected) - len(equal) + len(property_children)
                      + len(presence_children) - len(implicit_roots)
                      - len(implicit_templates))
    actual_count = len(changed) + len(changed_children) + len(added_children)
    if actual_count != expected_count:
        raise PairVerifyError("объектов в отчёте %d, ожидалось %d"
                              % (actual_count, expected_count))
    # Один вариант — одно свойство: если платформа нашла больше, генератор
    # изменил лишнее, и результат уже проверяет не то, что заявлено.
    # `Full` вкладывает реквизиты и значения, поэтому считаем листья.
    # Одно свойство может печататься несколько раз (списки, повторы) —
    # сравниваем по множеству имён, а не по строкам.
    table = platform_delta_table()
    kind = document.get("kind")
    multi, deltas, properties = [], [], []
    for item, leaves in changed:
        if item["name"] in body_cases or item["name"] in child_cases:
            continue
        names = _leaves_by_name(leaves)
        case_kind = None
        for case in cases:
            if case["name"] == item["name"]:
                case_kind = case.get("case_kind")
                break
        allowed = table.get((case_kind or kind,
                             expected[item["name"]]), [])
        rest = [name for name in names if name not in allowed]
        extra = [name for name in names if name in allowed]
        if len(rest) != 1:
            multi.append(item["full_name"])
            continue
        properties.append({"object": item["full_name"],
                           "property": rest[0]})
        if extra:
            deltas.append({"object": item["full_name"],
                           "property": rest[0], "extra": extra,
                           "reason": "зависимое свойство платформы"})
    for item, leaves, case in changed_children:
        properties.append({"object": item["full_name"],
                           "property": (leaves[0] if leaves
                                        else case["child"].get("property")),
                           "extra": leaves[1:],
                           "child": case["child"]})
    if multi:
        raise PairVerifyError("у объекта не одно свойство: %s"
                              % ", ".join(multi[:3]))
    changed_names = {item["name"] for item in report.get("objects", [])
                     if item["state"] == "changed"}
    unchanged = [item["full_name"] for item in report.get("objects", [])
                 if item["state"] != "changed" and item["name"] in expected
                 and item["name"] not in changed_names
                 and item["name"] not in equal]
    if unchanged:
        raise PairVerifyError("кейсы без изменений: %s"
                              % ", ".join(unchanged[:3]))
    return {"objects": actual_count,
            "ignored": ignored,
            "platform_equal": sorted(equal),
            "platform_body": sorted(implicit_bodies),
            "platform_delta": deltas,
            "properties": properties}


def verify_matrix(ibcmd, designer_exe, set_dir, work, *, platform_version: str,
                  xml_version: str, mapping: str = "ByObjectIDs",
                  report_type: str = "Brief", language: str | None = None) -> dict:
    """Проверить парную матрицу вида одним `/CompareCfg`."""
    from ..pair import matrix as pair_matrix

    set_dir = Path(set_dir)
    work = Path(work).resolve()
    set_dir = set_dir.resolve()
    _ensure_pair_paths(set_dir, work)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    document = pair_matrix.read(set_dir / "pairs.json")
    for side in ("left", "right"):
        error = _long_path_error(
            [set_dir / side],
            [("work", work / ("%s_platform" % side)),
             ("set", set_dir / ("%s_platform" % side))])
        if error:
            raise PairVerifyError(error)
    report = _sides_with_retry(ibcmd, designer_exe, set_dir / "left",
                               set_dir / "right", work, mapping=mapping,
                               report_type=report_type, language=language)
    with stage("копирование .cf в набор"):
        cf = keep_cf(work, set_dir)
    with stage("копирование платформенных выгрузок"):
        platform_dirs = _move_current_platform(work, set_dir)
    platform_roots = {side: set_dir / name
                      for side, name in platform_dirs.items()}
    with stage("сверка отчёта /CompareCfg"):
        checked = check_matrix(document, report, platform=platform_roots)
    with stage("сравнение XML с платформенной выгрузкой"):
        normalization, clean = _platform_normalization(set_dir)
    status = "platform_proven" if clean else "platform_normalized"
    proof_manifest.safe_target(
        set_dir, set_dir / "normalization.json").write_text(
        json.dumps({"schema_version": 1, "kind": "pair-normalization",
                    "sides": normalization, "clean": clean},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    result = {
        "schema_version": 1,
        "kind": "pair-matrix",
        "set": document["kind"],
        "objects": document["objects"],
        "excluded": len(document.get("excluded") or []),
        "cf": cf,
        "platform": platform_dirs,
        "normalization": normalization,
        "delta": [{"file": item["file"], "xml_path": item["xml_path"],
                   "left": item["left"], "right": item["right"]}
                  for item in document["cases"]],
        "evidence": {
            "status": status,
            "platform_version": platform_version,
            "source_version": xml_version,
            "mapping": mapping,
            "report_type": report_type,
            "rounds": "left cf + right cf -> /CompareCfg (read-only)",
        },
        "compare": checked,
        "report": report,
    }
    proof_manifest.safe_target(
        set_dir, set_dir / "compare.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    # Сырой отчёт — часть набора, а не только рабочего каталога.
    report_file = work / "compare.report.txt"
    if report_file.is_file():
        proof_manifest.copy_within(
            set_dir, report_file, set_dir / "compare.report.txt")
    return result
