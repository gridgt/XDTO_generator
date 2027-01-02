"""Покрытие по фактическому набору: что реально собрано и доказано.

Модельный режим `coverage` отвечает «что умеем»: у внешнего свойства есть
продюсер. Этот режим отвечает «что проверено»: в наборе есть кейс тела, все
обязательные файлы кейса на месте, а доказательство покрывает именно этот
кейс и его файлы (`manifest.json`).

Статусы тела:

* `proven` — кейс и все его файлы есть и покрыты действующим манифестом;
* `generated` — кейс и файлы есть, доказательства для них нет;
* `absent` — кейс в состоянии «файла нет» (control);
* `case_without_file` — кейс заявлен, файлов нет (дефект генерации);
* `incomplete` — часть обязательных файлов кейса отсутствует;
* `producer` — продюсер умеет, кейса в наборе нет;
* `optional` — сознательно не пишем, причина в данных;
* `unknown` — ни продюсера, ни кейса.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from xml.sax.saxutils import unescape

from . import paths
from .bodies import files as body_files, templates
from .proof import digest

MARKER = re.compile(r"<v8:content>(\{.*?\})</v8:content>", re.S)

# Свойство внешнего тела -> варианты состава файлов относительно каталога
# объекта. Внутри варианта перечислены обязательные части; несколько
# вариантов — альтернативные форматы одного тела (например Form.xml/Form.bin).
PROPERTY_FILES = {
    "AdditionalIndexes": (("Ext/AdditionalIndexes.xml",),),
    "Rights": (("Ext/Rights.xml",),),
    "Picture": (("Ext/Picture.xml", "Ext/Picture/Picture.zip"),),
    "Template": (("Ext/Template.xml",),),
    "Schedule": (("Ext/Schedule.xml",),),
    "Content": (("Ext/Content.xml",),
                ("Ext/StandaloneConfigurationContent.bin",)),
    "WSDefinition": (("Ext/WSDefinition.xml",),),
    "Predefined": (("Ext/Predefined.xml",),),
    "Help": (("Ext/Help.xml",),),
    "Form": (("Ext/Form.xml",), ("Ext/Form.bin",)),
    "Style": (("Ext/Style.xml",),),
    "CommandInterface": (("Ext/CommandInterface.xml",),),
    "Package": (("Ext/Package.bin",),),
    "Aggregates": (("Ext/Aggregates.xml",),),
    "Flowchart": (("Ext/Flowchart.xml",),),
    "ParentConfigurations": (("Ext/ParentConfigurations.bin",),),
    "MobileClientSignature": (("Ext/MobileClientSignature.bin",),),
    "MobileClientSign": (("Ext/MobileClientSignature.bin",),),
    "HomePageWorkArea": (("Ext/HomePageWorkArea.xml",),),
    "StartPageWorkingArea": (("Ext/HomePageWorkArea.xml",),),
    "MainSectionCommandInterface": (
        ("Ext/MainSectionCommandInterface.xml",),),
    "MainSectionPicture": (("Ext/MainSectionPicture.xml",
                            "Ext/MainSectionPicture/Picture.png"),),
    "ClientApplicationInterface": (
        ("Ext/ClientApplicationInterface.xml",),),
    "Logo": (("Ext/Logo.xml", "Ext/Logo/Picture.png"),),
    "Splash": (("Ext/Splash.xml", "Ext/Splash/Picture.png"),),
    "Interface": (("Ext/Interface.bin",),),
}


def collections() -> dict[str, str]:
    path = paths.DATA / "kinds" / "collections.json"
    return json.loads(path.read_text(encoding="utf-8"))["collections"]


def _markers(object_xml: Path) -> dict:
    if not object_xml.is_file():
        return {}
    text = object_xml.read_text(encoding="utf-8-sig", errors="replace")
    match = MARKER.search(text)
    if match is None:
        return {}
    try:
        return json.loads(unescape(match.group(1)))
    except ValueError:
        return {}


def _expected_groups(property_name: str,
                     folder: Path | None = None) -> tuple[tuple[str, ...], ...]:
    """При сравнении выгрузок добавляем файлы, найденные по маске."""
    if property_name.endswith("Module"):
        return (("Ext/%s.bsl" % property_name,),)
    groups = PROPERTY_FILES.get(property_name, ())
    if property_name == "Template":
        # Табличный документ пишет Template.xml вне реестра. Страницы
        # HTML берём по маске для всех языков выгрузки.
        formats = dict.fromkeys(groups)
        for entry in templates.registry()["types"].values():
            files = entry.get("files", (entry,))
            group = tuple(f["path"] for f in files if f.get("mode") != "html")
            if group:
                formats[group] = None
        groups = tuple(formats)
    if folder is None:
        return groups
    patterns = body_files.settings()["external"]["companions"]["patterns"]
    result = []
    for group in groups:
        pattern = patterns.get(group[0])
        if pattern:
            group += tuple(sorted(p.relative_to(folder).as_posix()
                                  for p in folder.glob(pattern)))
        result.append(group)
    return tuple(result)


def _expected_files(property_name: str) -> tuple[str, ...]:
    groups = _expected_groups(property_name)
    return tuple(dict.fromkeys(
        relative for group in groups for relative in group))


def _producer(kind: str, property_name: str) -> bool:
    if property_name.endswith("Module"):
        return True
    producers = dict(body_files.PRODUCERS)
    if property_name == "AdditionalIndexes":
        owners = body_files.additional_indexes_settings().get("owners") or {}
        return kind in owners
    return property_name in producers


def _optional(property_name: str) -> bool:
    return property_name in (body_files.settings().get("optional") or [])


def _coverage_report(path: Path) -> bool:
    """Собственный отчёт `coverage --set` независимо от расширения."""
    return digest.is_coverage_report(path)


def _ignored_in_set(set_dir: Path, relative: str) -> bool:
    path = set_dir / relative
    return (path.name in ("manifest.json", digest.DUMP_INFO)
            or _coverage_report(path))


def _manifest_paths(set_dir: Path) -> set[str]:
    path = set_dir / "manifest.json"
    if not path.is_file():
        return set()
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {
        str(item.get("path")) for item in document.get("files", [])
        if isinstance(item, dict) and item.get("path")
    }


def validate_report_path(set_dir, target) -> None:
    """Запретить отчёту затирать отслеживаемый файл набора."""
    set_dir = Path(set_dir).resolve()
    resolved = Path(target).resolve()
    try:
        relative = resolved.relative_to(set_dir).as_posix()
    except ValueError:
        return
    if relative in ("", ".", "manifest.json", digest.DUMP_INFO):
        raise ValueError("отчёт не может перезаписывать файл набора: %s"
                         % relative)
    if relative in _manifest_paths(set_dir):
        raise ValueError("отчёт не может перезаписывать файл набора: %s"
                         % relative)
    if resolved.exists():
        if resolved.is_dir() or not _coverage_report(resolved):
            raise ValueError("отчёт не может перезаписывать файл набора: %s"
                             % relative)


def _proof(set_dir: Path) -> dict:
    """Действующий манифест: проверенные хеши и покрытие текущего набора."""
    from .proof import manifest

    path = set_dir / "manifest.json"
    if not path.is_file():
        return {"valid": False, "files": {}, "covers_set": False}
    try:
        document = manifest.read(path)
        manifest.verify_files(set_dir, document)
    except (OSError, ValueError, KeyError):
        return {"valid": False, "files": {}, "covers_set": False}
    valid = document.get("evidence", {}).get("status") == "platform_proven"
    files = {
        str(item.get("path")): str(item.get("sha256"))
        for item in document.get("files", [])
        if isinstance(item, dict) and item.get("path")
    }
    tracked = set(files)
    current = {
        relative for relative in digest.tree_paths(set_dir)
        if relative in tracked or not _ignored_in_set(set_dir, relative)
    }
    return {
        "valid": valid,
        "files": files,
        "covers_set": valid and bool(files) and current <= tracked,
    }


def _file_state(set_dir: Path, case_dir: Path, groups) \
        -> tuple[str, list[str], list[str]]:
    if not groups:
        return "none", [], []
    present = set()
    if case_dir.is_dir():
        present = {
            path.relative_to(case_dir).as_posix()
            for path in case_dir.rglob("*")
            if path.is_file() and not _ignored_in_set(
                set_dir, path.relative_to(set_dir).as_posix())
        }
    best_missing = None
    for group in groups:
        missing = [relative for relative in group if relative not in present]
        if not missing:
            return "complete", [], sorted(present)
        if best_missing is None or len(missing) < len(best_missing):
            best_missing = missing
    expected_present = {
        relative for group in groups for relative in group
        if relative in present
    }
    if not expected_present:
        return "none", sorted(best_missing or []), sorted(present)
    return "incomplete", sorted(best_missing or []), sorted(present)


def scan(set_dir) -> dict:
    """Собрать факты набора: коллекции, кейсы тел, файлы тел."""
    set_dir = Path(set_dir)
    result = {"collections": {}, "cases": {}, "files": set(), "records": []}
    for collection in sorted(p for p in set_dir.iterdir() if p.is_dir()):
        if collection.name in ("Ext", "Languages"):
            continue
        objects = sorted(collection.glob("*.xml"))
        if not objects:
            continue
        result["collections"][collection.name] = [path.stem for path in objects]
        for path in objects:
            marker = _markers(path)
            if marker.get("role") != "body":
                continue
            prop = str(marker.get("property") or "")
            if not prop.startswith("Body."):
                continue
            prop_name = prop[5:]
            state = str(marker.get("value") or "")
            kind = marker.get("kind")
            key = (kind, prop_name)
            result["cases"].setdefault(key, set()).add(state)
            groups = _expected_groups(prop_name)
            case_dir = collection / path.stem
            if state == "absent":
                file_state, missing, present = "absent", [], []
            else:
                file_state, missing, present = _file_state(
                    set_dir, case_dir, groups)
            record = {
                "collection": collection.name,
                "object": path.stem,
                "kind": kind,
                "property": prop_name,
                "state": state,
                "file_state": file_state,
                "missing": missing,
                "present": present,
                "required": sorted({
                    relative for group in groups for relative in group
                }),
            }
            result["records"].append(record)
            if file_state == "complete":
                result["files"].add((kind, prop_name))
    return result


def _case_proven(record: dict, proof: dict) -> bool:
    """Манифест покрыл именно этот кейс, его XML и все его файлы."""
    if not proof["valid"]:
        return False
    collection = record["collection"]
    object_name = record["object"]
    object_path = "%s/%s.xml" % (collection, object_name)
    if object_path not in proof["files"]:
        return False
    required = {object_path}
    prefix = "%s/%s/" % (collection, object_name)
    for relative in record["present"]:
        required.add(prefix + relative)
    return all(path in proof["files"] for path in required)


def _property_item(kind: str, name: str, records: list[dict], cases: set,
                   proof: dict) -> dict:
    non_absent = [record for record in records
                  if record["state"] != "absent"]
    incomplete = [record for record in non_absent
                  if record["file_state"] == "incomplete"]
    missing = sorted({
        relative for record in non_absent
        if record["file_state"] != "complete"
        for relative in record["missing"]
    })
    producer = _producer(kind, name)
    if non_absent:
        if incomplete:
            status = "incomplete"
        elif any(record["file_state"] == "none"
                 for record in non_absent):
            status = "case_without_file"
        elif all(_case_proven(record, proof) for record in non_absent):
            status = "proven"
        else:
            status = "generated"
    elif cases:
        status = "absent"
    elif producer:
        status = "producer"
    elif _optional(name):
        status = "optional"
    else:
        status = "unknown"
    has_file = any(record["file_state"] in ("complete", "incomplete")
                   for record in non_absent)
    return {
        "producer": producer,
        "cases": sorted(cases),
        "file": has_file,
        "status": status,
        "missing": missing,
        "missing_cases": [
            {"state": record["state"], "missing": record["missing"]}
            for record in non_absent
            if record["file_state"] != "complete" and record["missing"]
        ],
    }


def report(model, set_dir) -> dict:
    set_dir = Path(set_dir)
    facts = scan(set_dir)
    proof = _proof(set_dir)
    proven = proof["covers_set"]
    kind_by_collection = {value: key for key, value in collections().items()}
    statuses = {"proven": 0, "generated": 0, "absent": 0,
                "case_without_file": 0, "incomplete": 0,
                "producer": 0, "optional": 0, "unknown": 0}
    rows = []
    for collection, names in sorted(facts["collections"].items()):
        kind = kind_by_collection.get(collection)
        if kind is None:
            continue
        row = {"kind": kind, "collection": collection,
               "objects": len(names), "external": {}}
        for prop in model.properties(kind):
            if prop.type_name != "ExternalProperty":
                continue
            records = [record for record in facts["records"]
                       if record["kind"] == kind
                       and record["property"] == prop.name]
            cases = facts["cases"].get((kind, prop.name)) or set()
            item = _property_item(kind, prop.name, records, cases, proof)
            statuses[item["status"]] += 1
            row["external"][prop.name] = item
        rows.append(row)
    total = sum(statuses.values())
    notes = []
    if not proof["valid"]:
        notes.append("набор не доказан: manifest.json отсутствует или не сходится")
    elif not proof["covers_set"]:
        notes.append("манифест не покрывает текущий состав набора: "
                     "нужна повторная проверка")
    return {
        "schema_version": 1,
        "mode": "set",
        "set": str(set_dir),
        "proven": proven,
        "external_total": total,
        "statuses": statuses,
        "rows": rows,
        "notes": notes,
    }


def summary_lines(document: dict) -> list[str]:
    statuses = document["statuses"]
    lines = [
        "набор: %s, доказан: %s" % (
            document["set"], "да" if document["proven"] else "нет"),
        "внешних свойств в наборе: %d" % document["external_total"],
        "  proven %(proven)d, generated %(generated)d, absent %(absent)d"
        % statuses,
        "  producer %(producer)d, optional %(optional)d, unknown %(unknown)d"
        "  (case_without_file %(case_without_file)d, "
        "incomplete %(incomplete)d)" % statuses,
    ]
    for note in document.get("notes") or []:
        lines.append(note)
    for row in document["rows"]:
        gaps = [name for name, item in row["external"].items()
                if item["status"] in ("producer", "case_without_file",
                                      "incomplete", "unknown")]
        if gaps:
            lines.append("  %-26s %s" % (row["kind"], ", ".join(gaps[:6])))
    return lines
