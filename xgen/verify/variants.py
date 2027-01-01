"""Платформенная проверка `gen variants`: base + варианты через `/CompareCfg`.

Baseline импортируется в ИБ один раз. Для каждого варианта (если нет
подходящего кеша) импортируется его дерево, сохраняется `case.cf`, делается
выгрузка для нормализации и `/CompareCfg` основной ИБ с `case.cf`.
"""

from __future__ import annotations

import copy
import json
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

from ..errors import XgenError
from ..platform import designer
from ..platform import ibcmd as platform
from ..proof import digest
from ..proof import manifest
from ..variants.build import (_canon, _find_child, _find_child_named,
                               _find_parent_named, _local, cache_key)
from . import pair as pair_verify


class VariantsVerifyError(XgenError):
    """Набор вариантов не доказан платформой."""

    def __init__(self, message: str, status: str = "platform_refused"):
        super().__init__(message)
        self.status = status


def _load_tree(ibcmd_exe, designer_exe, work: Path, tree: Path) -> None:
    from ..platform import load

    ok, output = load.load_tree(ibcmd_exe, designer_exe, work, tree)
    if not ok:
        raise VariantsVerifyError(
            "импорт %s: %s" % (tree.name,
                               platform.first_error(output)))


def _check_report(document: dict, case: dict, report: dict) -> dict:
    identity = document["identity"]
    target_name = identity["name"]
    kind = document["kind"]
    all_objects = list(report.get("objects") or [])
    # Вложенные ссылки метаданных печатаются отдельными строками с точкой
    # и глубиной > 2: это детали свойства, а не объекты конфигурации.
    objects = [item for item in all_objects
               if int(item.get("depth", 2)) <= 2]
    changed = [item for item in objects
               if item.get("name") == target_name
               and item.get("state") == "changed"]
    if len(changed) != 1:
        raise VariantsVerifyError(
            "ожидался один изменённый объект %s, найдено %d"
            % (target_name, len(changed)), status="error")
    extra = [item for item in objects
             if item is not changed[0]
             and not (item.get("name") == target_name
                      and item.get("state") == "changed")]
    if extra:
        raise VariantsVerifyError(
            "лишние объекты в отчёте: %s"
            % ", ".join(item.get("full_name") or str(item.get("name"))
                        for item in extra[:3]), status="error")
    root = report.get("configuration") or {}
    if root.get("properties"):
        raise VariantsVerifyError(
            "изменилась Configuration: %s"
            % ", ".join(item.get("name", "")
                        for item in root["properties"][:3]), status="error")
    observed_kind = changed[0].get("kind")
    if observed_kind is not None and observed_kind != kind:
        raise VariantsVerifyError(
            "вид изменённого объекта %s, ожидался %s"
            % (observed_kind, kind), status="error")
    target_full = changed[0].get("full_name") or target_name
    expected_delta = case.get("expected_delta") or []
    presence = [item for item in expected_delta
                if item.get("change") in ("child_added", "child_removed")]
    nested = [
        item for item in all_objects
        if item is not changed[0] and item.get("state") == "changed"
        and (item.get("full_name") or "").startswith(target_full + ".")
    ]
    nested_added = [
        item for item in all_objects
        if item is not changed[0] and item.get("state") == "only_in_second"
        and (item.get("full_name") or "").startswith(target_full + ".")
    ]
    nested_removed = [
        item for item in all_objects
        if item is not changed[0] and item.get("state") == "only_in_first"
        and (item.get("full_name") or "").startswith(target_full + ".")
    ]
    if presence:
        added_names = [item["child_name"] for item in presence
                       if item["change"] == "child_added"]
        removed_names = [item["child_name"] for item in presence
                         if item["change"] == "child_removed"]
        found_added = [item.get("name") for item in nested_added]
        found_removed = [item.get("name") for item in nested_removed]
        if sorted(found_added) != sorted(added_names) \
                or sorted(found_removed) != sorted(removed_names):
            raise VariantsVerifyError(
                "состав добавленных/удалённых детей не совпал: +%s -%s"
                % (", ".join(map(str, found_added[:3])),
                   ", ".join(map(str, found_removed[:3]))), status="error")
    stray = [
        item for item in all_objects
        if item is not changed[0] and item not in nested
        and int(item.get("depth", 2)) > 2
        and item.get("state") == "changed"
    ]
    if stray:
        raise VariantsVerifyError(
            "лишние изменённые объекты в отчёте: %s"
            % ", ".join(item.get("full_name") or str(item.get("name"))
                        for item in stray[:3]), status="error")
    properties = []
    leaves = []
    top_count = 0
    for record in [changed[0], *nested]:
        record_props = record.get("properties") or []
        if not record_props:
            continue
        properties.extend(record_props)
        record_leaves = pair_verify.report_leaves(record_props)
        leaves.extend(record_leaves)
        min_depth = min(item.get("depth", 3)
                        for item in record_props)
        top_count += sum(
            1 for item in record_props
            if item.get("depth", 3) == min_depth)
    expected = sum(1 for item in expected_delta
                   if item.get("xml_path"))
    if expected:
        if not leaves:
            raise VariantsVerifyError(
                "в отчёте нет изменённых свойств", status="error")
        if expected == 1 and top_count != 1:
            raise VariantsVerifyError(
                "в отчёте свойств %d, ожидалось 1" % top_count,
                status="error")
        if top_count > expected:
            raise VariantsVerifyError(
                "в отчёте свойств %d, ожидалось не больше %d"
                % (top_count, expected), status="error")
    return {
        "object": target_full,
        "kind": changed[0].get("kind"),
        "properties": leaves,
    }


def _locate_path(obj, xml_path: str, kind: str):
    segments = xml_path.split("/")
    if not segments or segments[0] != kind:
        raise VariantsVerifyError("неизвестный путь дельты: %s" % xml_path,
                                  status="error")
    current = obj
    parent = None
    previous = None
    index = 1
    while index < len(segments):
        segment = segments[index]
        if segment == "ChildObjects":
            found = _find_child(current, "ChildObjects")
            if found is None:
                raise VariantsVerifyError(
                    "нет ChildObjects в выгрузке", status="error")
            parent, current = current, found
            previous = segment
            index += 1
            continue
        if previous == "ChildObjects":
            if index + 1 >= len(segments):
                raise VariantsVerifyError(
                    "нет имени ребёнка в пути %s" % xml_path, status="error")
            name = segments[index + 1]
            found = _find_child_named(current, segment, name)
            if found is None:
                raise VariantsVerifyError(
                    "нет ребёнка %s %s в выгрузке" % (segment, name),
                    status="error")
            parent, current = current, found
            previous = segment
            index += 2
            continue
        if segment in ("StandardAttributes", "StandardTabularSections"):
            container = _find_child(current, segment)
            if container is None or index + 1 >= len(segments):
                raise VariantsVerifyError(
                    "нет узла %s в выгрузке" % xml_path, status="error")
            tag = ("StandardAttribute" if segment == "StandardAttributes"
                   else "StandardTabularSection")
            name = segments[index + 1]
            found = next((child for child in container
                          if _local(child.tag) == tag
                          and child.attrib.get("name") == name), None)
            if found is None:
                raise VariantsVerifyError(
                    "нет %s %s в выгрузке" % (tag, name), status="error")
            parent, current = container, found
            previous = segment
            index += 2
            continue
        found = _find_child(current, segment)
        if found is None:
            raise VariantsVerifyError(
                "нет свойства %s в выгрузке" % xml_path, status="error")
        parent, current = current, found
        previous = segment
        index += 1
    return parent, current


def _check_export_delta(base_export: Path, case_export: Path,
                        document: dict, case: dict) -> dict:
    collection = document.get("collection") or ""
    name = document["identity"]["name"]
    kind = document["kind"]
    target_rel = "%s/%s.xml" % (collection, name)
    ignored = {"ConfigDumpInfo.xml"}
    base_files = {
        rel: data for rel, data in digest.tree_files(base_export).items()
        if rel.split("/")[-1] not in ignored
    }
    case_files = {
        rel: data for rel, data in digest.tree_files(case_export).items()
        if rel.split("/")[-1] not in ignored
    }
    changed = sorted(
        rel for rel in set(base_files) | set(case_files)
        if base_files.get(rel) != case_files.get(rel))
    expected_delta = case.get("expected_delta") or []
    property_items = [item for item in expected_delta
                      if item.get("xml_path")]
    presence_items = [item for item in expected_delta
                      if item.get("change") in ("child_added",
                                                "child_removed")]
    expected_files = ({target_rel}
                      if property_items or presence_items else set())
    for item in expected_delta:
        if item.get("xml_path") or item.get("change"):
            continue
        relative = item["file"]
        expected_files.add(relative)
        in_base = relative in base_files
        in_case = relative in case_files
        if item.get("to") == "present" and (in_base or not in_case):
            raise VariantsVerifyError(
                "ожидалось добавление файла %s" % relative, status="error")
        if item.get("from") == "present" and (not in_base or in_case):
            raise VariantsVerifyError(
                "ожидалось удаление файла %s" % relative, status="error")
        if item.get("from") == "modified" and item.get("to") == "modified" \
                and (not in_base or not in_case):
            raise VariantsVerifyError(
                "ожидалось изменение файла %s" % relative, status="error")
    if set(changed) != expected_files:
        raise VariantsVerifyError(
            "набор изменённых файлов не совпал: получено [%s], ожидалось [%s]"
            % (", ".join(changed[:3]), ", ".join(sorted(expected_files)[:3])),
            status="error")
    try:
        base_root = ET.fromstring(
            base_files[target_rel].decode("utf-8-sig"))
        case_root = ET.fromstring(
            case_files[target_rel].decode("utf-8-sig"))
    except (KeyError, UnicodeDecodeError, ET.ParseError) as error:
        raise VariantsVerifyError(
            "не прочитан XML выгрузки: %s" % error, status="error") from error
    base_obj = _find_child(base_root, kind)
    case_obj = _find_child(case_root, kind)
    if base_obj is None or case_obj is None:
        raise VariantsVerifyError("в выгрузке нет объекта %s" % kind,
                                  status="error")
    base_copy = copy.deepcopy(base_root)
    case_copy = copy.deepcopy(case_root)
    base_obj_copy = _find_child(base_copy, kind)
    case_obj_copy = _find_child(case_copy, kind)
    for item in property_items:
        _, base_node = _locate_path(base_obj, item["xml_path"], kind)
        _, case_node = _locate_path(case_obj, item["xml_path"], kind)
        if _canon(base_node) == _canon(case_node):
            raise VariantsVerifyError(
                "в выгрузке нет заявленной дельты: %s" % item["xml_path"],
                status="error")
        for obj_copy in (base_obj_copy, case_obj_copy):
            parent, node = _locate_path(obj_copy, item["xml_path"], kind)
            parent.remove(node)
    for item in presence_items:
        tag, child_name = item["child_kind"], item["child_name"]
        added = item["change"] == "child_added"
        base_child = _find_child_named(base_obj, tag, child_name)
        case_child = _find_child_named(case_obj, tag, child_name)
        if added:
            if base_child is not None or case_child is None:
                raise VariantsVerifyError(
                    "ожидалось добавление ребёнка %s.%s"
                    % (tag, child_name), status="error")
            parent = _find_parent_named(case_obj_copy, tag, child_name)
            parent.remove(_find_child_named(case_obj_copy, tag, child_name))
        else:
            if case_child is not None or base_child is None:
                raise VariantsVerifyError(
                    "ожидалось удаление ребёнка %s.%s"
                    % (tag, child_name), status="error")
            parent = _find_parent_named(base_obj_copy, tag, child_name)
            parent.remove(_find_child_named(base_obj_copy, tag, child_name))
    if _canon(base_copy) != _canon(case_copy):
        raise VariantsVerifyError(
            "в выгрузке есть незаявленная дельта", status="error")
    return {
        "mode": "ibcmd-export",
        "object": "%s.%s" % (kind, name),
        "kind": kind,
        "properties": [
            {"name": item["xml_path"], "state": "changed"}
            for item in property_items
        ],
        "presence": presence_items,
    }


def _write_manifest(set_dir: Path, document: dict, *,
                    platform_version: str | None,
                    xml_version: str) -> str:
    cases = document.get("cases") or []
    statuses = [
        (case.get("platform_result") or {}).get("status", "error")
        for case in cases
    ]
    if any(status in ("platform_refused", "error") for status in statuses):
        combined = "platform_refused"
    elif any(status == "platform_normalized" for status in statuses):
        combined = "platform_normalized"
    elif cases and all(status in ("platform_proven", "platform_normalized")
                       for status in statuses):
        combined = "platform_proven"
    else:
        combined = "built"
    files = manifest.collect_files(set_dir)
    manifest_doc = {
        "schema_version": 1,
        "kind": "variants",
        "set": document.get("kind"),
        "evidence": {
            "status": combined,
            "platform_version": str(platform_version or ""),
            "source_version": xml_version,
            "cases": len(cases),
            "excluded": len(document.get("excluded") or []),
            "proven": sum(1 for status in statuses
                          if status == "platform_proven"),
            "normalized": sum(1 for status in statuses
                              if status == "platform_normalized"),
            "errors": sum(1 for status in statuses
                          if status in ("platform_refused", "error")),
            "rounds": "base imported once + /CompareCfg per case",
        },
        "variants": "variants.json",
        "files": files,
    }
    manifest.write_within(set_dir, set_dir / "manifest.json", manifest_doc)
    return combined


def _cache_valid(case: dict, expected_key: str, set_dir: Path) -> bool:
    result = case.get("platform_result")
    if not isinstance(result, dict):
        return False
    if result.get("status") not in ("platform_proven", "platform_normalized"):
        return False
    if result.get("cache_key") != expected_key \
            or result.get("delta_match") is not True \
            or "normalization" not in result:
        return False
    for field in ("report", "report_json"):
        relative = result.get(field)
        if not relative or not (set_dir / relative).is_file():
            return False
    return True


def verify(ibcmd_exe, designer_exe, set_dir, work, *,
           platform_version: str, xml_version: str,
           report_type: str = "Brief", language: str | None = None,
           force: bool = False) -> dict:
    set_dir = Path(set_dir)
    index = set_dir / "variants.json"
    if not index.is_file():
        raise VariantsVerifyError("нет variants.json: %s" % index)
    document = json.loads(index.read_text(encoding="utf-8"))
    cases = document.get("cases") or []
    base_rel = document.get("base") or "base"
    base_dir = set_dir / base_rel
    if not base_dir.is_dir():
        raise VariantsVerifyError("нет baseline: %s" % base_dir)
    work = Path(work).resolve()
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    baseline_paths = ["base", *sorted(document.get("profiles") or {})]
    baselines = {}
    for index, path in enumerate(baseline_paths):
        relative = Path(path)
        if relative.is_absolute() or ".." in relative.parts:
            raise VariantsVerifyError(
                "недопустимый путь baseline: %s" % path)
        tree = set_dir / relative
        if not tree.is_dir():
            raise VariantsVerifyError("нет baseline: %s" % tree)
        work_name = ("base" if path == "base"
                     else "b_%02d" % index)
        work_dir = work / "baselines" / work_name
        error = pair_verify._long_path_error(
            [tree], [("work/baseline", work_dir)])
        if error:
            raise VariantsVerifyError(error)
        _load_tree(ibcmd_exe, designer_exe, work_dir, tree)
        ib = work_dir / "ib"
        export = work_dir / "platform"
        ok, output = platform.export_config(ibcmd_exe, work_dir, ib, export)
        if not ok:
            raise VariantsVerifyError(
                "экспорт baseline %s: %s"
                % (path, platform.first_error(output)))
        normalization = pair_verify.compare_platform(tree, export)
        clean = bool(normalization.get("clean"))
        info = {
            "platform_version": str(platform_version or ""),
            "xml_version": xml_version,
            "clean": clean,
            **normalization,
        }
        baselines[path] = {"ib": ib, "export": export,
                           "normalization": info, "clean": clean}
        if path == "base":
            document["base_normalization"] = info
        else:
            document.setdefault("profile_normalizations", {})[path] = info
    for case in cases:
        case_id = int(case["id"])
        case_dir = set_dir / case["dir"]
        expected_key = cache_key(case, platform_version, xml_version)
        if not force and _cache_valid(case, expected_key, set_dir) \
                and "normalization" in (case.get("platform_result") or {}):
            continue
        result = {
            "status": "error",
            "platform_version": str(platform_version or ""),
            "xml_version": xml_version,
            "cache_key": expected_key,
            "delta_match": False,
            "report": None,
            "report_json": None,
            "compare_report_sha256": None,
        }
        case_work = work / "cases" / ("%04d" % case_id)
        try:
            baseline_path = case.get("baseline") or "base"
            if baseline_path not in baselines:
                raise VariantsVerifyError(
                    "нет baseline %s для кейса" % baseline_path,
                    status="error")
            baseline = baselines[baseline_path]
            main_ib = baseline["ib"]
            base_export = baseline["export"]
            base_clean = baseline["clean"]
            error = pair_verify._long_path_error(
                [case_dir],
                [("work/case", case_work), ("work/platform", case_work / "platform")])
            if error:
                raise VariantsVerifyError(error)
            case_main = case_work / "main"
            _load_tree(ibcmd_exe, designer_exe, case_main, case_dir)
            case_ib = case_main / "ib"
            case_platform = case_work / "platform"
            if designer_exe is not None and case.get(
                    "expected_status") != "same_as_default":
                case_cf = case_work / "case.cf"
                ok, output = platform.save_config(
                    ibcmd_exe, case_main, case_ib, case_cf)
                if not ok:
                    raise VariantsVerifyError(
                        "сохранение case.cf: %s"
                        % platform.first_error(output))
                ok, output = platform.export_config(
                    ibcmd_exe, case_main, case_ib, case_platform)
                if not ok:
                    raise VariantsVerifyError(
                        "экспорт варианта: %s" % platform.first_error(output))
                report_txt = "cmp/%04d.report.txt" % case_id
                report_json = "cmp/%04d.report.json" % case_id
                target_txt = manifest.safe_target(
                    set_dir, set_dir / report_txt)
                target_txt.parent.mkdir(parents=True, exist_ok=True)
                expected_delta = case.get("expected_delta") or []
                file_only = bool(expected_delta) and all(
                    not item.get("xml_path") and not item.get("change")
                    for item in expected_delta)
                target_xml = "%s/%s.xml" % (
                    document.get("collection") or "",
                    document["identity"]["name"])
                companion_files = any(
                    not item.get("xml_path") and not item.get("change")
                    and item.get("file") != target_xml
                    for item in expected_delta)
                if file_only or companion_files:
                    # /CompareCfg не показывает изменения бинарных и
                    # модульных тел (например, Interface.bin), а также
                    # companion-файлы helper-объектов: сверяем дельту
                    # платформенных выгрузок.
                    checked = _check_export_delta(
                        base_export, case_platform, document, case)
                    normalization = pair_verify.compare_platform(
                        case_dir, case_platform)
                    payload = {"checked": checked,
                               "mode": "ibcmd-export"}
                    target_txt.write_text(
                        json.dumps(payload, ensure_ascii=False,
                                   indent=2) + "\n",
                        encoding="utf-8")
                    manifest.write_within(
                        set_dir, set_dir / report_json, payload)
                    mode = "ibcmd_export"
                else:
                    report_file = case_work / "compare.report.txt"
                    parsed = designer.compare_cfg(
                        designer_exe, case_work / "designer", main_ib,
                        case_cf, report_file, mapping="ByObjectIDs",
                        report_type=report_type, language=language)
                    checked = _check_report(document, case, parsed)
                    normalization = pair_verify.compare_platform(
                        case_dir, case_platform)
                    shutil.copy2(report_file, target_txt)
                    manifest.write_within(
                        set_dir, set_dir / report_json,
                        {"checked": checked, "report": parsed})
                    mode = "compare_cfg"
            else:
                ok, output = platform.export_config(
                    ibcmd_exe, case_main, case_ib, case_platform)
                if not ok:
                    raise VariantsVerifyError(
                        "экспорт варианта: %s" % platform.first_error(output))
                checked = _check_export_delta(
                    base_export, case_platform, document, case)
                normalization = pair_verify.compare_platform(
                    case_dir, case_platform)
                report_txt = "cmp/%04d.report.txt" % case_id
                report_json = "cmp/%04d.report.json" % case_id
                payload = {"checked": checked,
                           "mode": "ibcmd-export"}
                target_txt = manifest.safe_target(
                    set_dir, set_dir / report_txt)
                target_txt.parent.mkdir(parents=True, exist_ok=True)
                target_txt.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
                manifest.write_within(
                    set_dir, set_dir / report_json, payload)
                mode = "ibcmd_export"
            case_clean = bool(normalization.get("clean"))
            clean = case_clean and base_clean
            result.update({
                "status": "platform_proven" if clean
                          else "platform_normalized",
                "delta_match": True,
                "mode": mode,
                "report": report_txt,
                "report_json": report_json,
                "compare_report_sha256": digest.file_sha256(target_txt),
                "normalization_clean": clean,
                "normalization": normalization,
            })
        except VariantsVerifyError as exc:
            result["status"] = exc.status
            result["error"] = str(exc)
        except Exception as exc:  # noqa: BLE001 - отказ конкретного кейса
            result["status"] = "platform_refused"
            result["error"] = str(exc)
        case["platform_result"] = result
    manifest.write_within(set_dir, set_dir / "variants.json", document)
    combined = _write_manifest(
        set_dir, document, platform_version=platform_version,
        xml_version=xml_version)
    return {
        "schema_version": 1,
        "kind": "variants",
        "set": document.get("kind"),
        "evidence": {"status": combined},
        "cases": cases,
        "errors": sum(1 for case in cases
                      if (case.get("platform_result") or {}).get("status")
                      in ("platform_refused", "error")),
    }
