"""Сборка набора `gen variants`: base + c/NNNN, variants.json, manifest.json.

Один кейс — одна конфигурация с общей идентичностью целевого объекта.
Кейсы строятся в staging-каталоге, проверяются на точную дельту относительно
`base/`, нумеруются и только потом публикуются атомарной заменой.
"""

from __future__ import annotations

import copy
import json
import shutil
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .. import defaults, generate, languages, paths, values, versioning
from ..bodies import files as body_files
from ..bodies import templates as template_bodies
from ..cases import helpers as helper_cases
from ..cases import variant_catalog, variants
from ..errors import XgenError
from ..proof import digest, manifest
from ..verify import pair as pair_verify


class VariantsBuildError(XgenError):
    """Набор вариантов не собрался."""


class VariantsCheckError(VariantsBuildError):
    """Офлайн-сверка хешей с записанным `variants.json` не прошла."""


def cache_key(case: dict, platform_version: str | None,
              xml_version: str) -> str:
    """Ключ кеша платформенной сверки: хеши дерева/входа, версии и дельта."""
    payload = {
        "tree": (case.get("config_digest") or {}).get("tree_sha256"),
        "input": case.get("input_sha256"),
        "baseline": case.get("baseline_sha256"),
        "platform_version": str(platform_version or ""),
        "xml_version": xml_version,
        "expected_delta": case.get("expected_delta") or [],
    }
    return digest.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8"))


def config_digest(root: Path) -> dict:
    files = digest.tree_files(root)
    return {
        "tree_sha256": digest.files_digest(files),
        "files": [
            {"path": relative, "size": len(data),
             "sha256": digest.sha256(data)}
            for relative, data in sorted(files.items())
        ],
    }


def _write_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise VariantsBuildError("не читается %s: %s" % (path, error)) from error


def _replace_root(staging: Path, root: Path) -> None:
    if not root.exists():
        staging.rename(root)
        return
    backup = Path(tempfile.mkdtemp(
        prefix=root.name + ".old-", dir=str(root.parent)))
    old = backup / "tree"
    try:
        root.rename(old)
    except BaseException:
        shutil.rmtree(backup, ignore_errors=True)
        raise
    try:
        staging.rename(root)
    except BaseException:
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
        try:
            old.rename(root)
        except BaseException:
            pass
        else:
            shutil.rmtree(backup, ignore_errors=True)
        raise
    shutil.rmtree(backup, ignore_errors=True)


def _rules_sha() -> str:
    path = paths.TEMPLATES / variants.RULES_FILE
    return digest.sha256(path.read_bytes()) if path.is_file() else ""


def input_digest(kind: str, key: str, *, platform_version: str | None,
                 xml_version: str, expected_delta: list[dict],
                 baseline_sha256: str = "") -> str:
    payload = {
        "kind": kind,
        "key": key,
        "platform_version": str(platform_version or ""),
        "xml_version": xml_version,
        "expected_delta": expected_delta,
        "baseline_sha256": baseline_sha256,
        "rules_sha256": _rules_sha(),
    }
    return digest.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8"))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _local_attrs(elem) -> list[tuple[str, str]]:
    return sorted((_local(key), value) for key, value in elem.attrib.items())


def _local_xml(elem) -> str:
    attrs = "".join(' %s="%s"' % item for item in _local_attrs(elem))
    name = _local(elem.tag)
    if len(elem) == 0:
        text = elem.text or ""
        if not text:
            return "<%s%s/>" % (name, attrs)
        return "<%s%s>%s</%s>" % (name, attrs, text, name)
    inner = (elem.text or "") + "".join(_local_xml(child) for child in elem)
    return "<%s%s>%s</%s>" % (name, attrs, inner, name)


def _value_text(elem) -> str:
    if len(elem) == 0 and not elem.attrib:
        return (elem.text or "").strip()
    return _local_xml(elem)


def _canon(elem):
    children = [_canon(child) for child in elem]
    text = (elem.text or "").strip() if len(elem) == 0 else ""
    return (_local(elem.tag), tuple(_local_attrs(elem)), text,
            tuple(children))


def _find_tag(root, tag: str, name: str | None = None):
    for item in root.iter():
        if _local(item.tag) != tag:
            continue
        if name is not None and item.attrib.get("name") != name:
            continue
        return item
    return None


def _find_child(parent, tag: str):
    return next((child for child in parent if _local(child.tag) == tag),
                None)


def _matches_named(item, tag: str, name: str | None) -> bool:
    if _local(item.tag) != tag:
        return False
    if name is None:
        return True
    props = _find_child(item, "Properties")
    node = _find_child(props, "Name") if props is not None else None
    if node is not None and (node.text or "").strip() == name:
        return True
    return item.attrib.get("name") == name


def _find_child_named(root, tag: str, name: str | None = None):
    """Найти вложенный объект по тегу и `<Properties>/<Name>`."""
    for item in root.iter():
        if _matches_named(item, tag, name):
            return item
    return None


def _find_parent_named(root, tag: str, name: str | None = None):
    for parent in root.iter():
        for child in parent:
            if _matches_named(child, tag, name):
                return parent
    return None


def _owner_element(obj, owner: list[dict]):
    current = obj
    for step in owner:
        if step.get("standardTabularSection"):
            found = _find_tag(current, "StandardTabularSection",
                              step.get("name"))
        elif step.get("standard"):
            found = _find_tag(current, "StandardAttribute", step.get("name"))
        elif step.get("tag"):
            found = _find_child_named(current, step["tag"], step.get("name"))
        else:
            raise VariantsBuildError("неизвестный владелец правки: %s"
                                     % step)
        if found is None:
            raise VariantsBuildError("нет владельца правки: %s" % step)
        current = found
    return current


def _override_parent(obj, owner: list[dict] | None):
    if not owner:
        parent = _find_child(obj, "Properties")
        if parent is None:
            raise VariantsBuildError("нет Properties у объекта")
        return parent
    parent = _owner_element(obj, owner)
    if owner[-1].get("tag"):
        props = _find_child(parent, "Properties")
        if props is None:
            raise VariantsBuildError("нет Properties у владельца правки")
        return props
    return parent


def _override_path(kind: str, override: dict) -> str:
    owner = override.get("owner") or []
    if not owner:
        return "%s/Properties/%s" % (kind, override["property"])
    parts = ["ChildObjects" if owner[0].get("tag") else "Properties"]
    previous_tag = False
    for step in owner:
        if step.get("standardTabularSection"):
            parts.extend(["StandardTabularSections",
                          step.get("name") or ""])
            previous_tag = False
        elif step.get("standard"):
            parts.extend(["StandardAttributes", step.get("name") or ""])
            previous_tag = False
        elif step.get("tag"):
            if previous_tag:
                parts.append("ChildObjects")
            parts.extend([step["tag"], step.get("name") or ""])
            previous_tag = True
        else:
            raise VariantsBuildError("неизвестный владелец правки: %s"
                                     % step)
    if owner[-1].get("tag"):
        parts.append("Properties")
    parts.append(override["property"])
    return "%s/%s" % (kind, "/".join(parts))


def _property_node(obj, override: dict):
    parent = _override_parent(obj, override.get("owner"))
    node = _find_child(parent, override["property"])
    if node is None:
        raise VariantsBuildError(
            "нет свойства %s у владельца %s"
            % (override["property"], override.get("owner") or "Properties"))
    return node


def _detach(obj, override: dict) -> None:
    parent = _override_parent(obj, override.get("owner"))
    node = _find_child(parent, override["property"])
    if node is None:
        raise VariantsBuildError("нет свойства %s для удаления"
                                 % override["property"])
    parent.remove(node)


def _derived_xml(kind: str, declared: list[str]) -> dict[str, str]:
    """Производные XML-свойства, разрешённые вместе с объявленным."""
    path = paths.DATA / "pairs" / "platform_delta.json"
    if not path.is_file():
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    result = {}
    for entry in document.get("cases") or []:
        if entry.get("kind") != kind or entry.get("property") not in declared:
            continue
        reason = entry.get("reason") or "зависимое свойство платформы"
        for name in entry.get("xml_extra") or []:
            result[name] = reason
    return result


def _object_delta(base_bytes: bytes, case_bytes: bytes, kind: str,
                  declared: list[dict], target_file: str,
                  derived: dict[str, str] | None = None,
                  presence: list[dict] | None = None) -> list[dict]:
    """Проверить, что объект изменился только в объявленных свойствах."""
    try:
        base_root = ET.fromstring(base_bytes.decode("utf-8-sig"))
        case_root = ET.fromstring(case_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, ET.ParseError) as error:
        raise VariantsBuildError("не разобран XML %s: %s"
                                 % (target_file, error)) from error
    derived = derived or {}
    presence = presence or []
    base_obj = _find_child(base_root, kind)
    case_obj = _find_child(case_root, kind)
    if base_obj is None or case_obj is None:
        raise VariantsBuildError("в %s нет объекта %s" % (target_file, kind))
    targets = []
    for override in declared:
        targets.append((override, _override_path(kind, override), None))
    for name in sorted(derived):
        if any(not item.get("owner")
               and item["property"] == name for item in declared):
            continue
        targets.append(({"property": name},
                        "%s/Properties/%s" % (kind, name),
                        derived[name]))
    base_copy = copy.deepcopy(base_root)
    case_copy = copy.deepcopy(case_root)
    base_obj_copy = _find_child(base_copy, kind)
    case_obj_copy = _find_child(case_copy, kind)
    for override, _, _ in targets:
        _detach(base_obj_copy, override)
        _detach(case_obj_copy, override)
    for operation in presence:
        action = operation["action"]
        tag, name = operation["tag"], operation["name"]
        if action == "add":
            if _find_child_named(base_obj_copy, tag, name) is not None:
                raise VariantsBuildError(
                    "ребёнок %s.%s уже есть в baseline" % (tag, name))
            parent = _find_parent_named(case_obj_copy, tag, name)
            if parent is None:
                raise VariantsBuildError(
                    "нет добавленного ребёнка %s.%s" % (tag, name))
            parent.remove(_find_child_named(case_obj_copy, tag, name))
        elif action == "remove":
            if _find_child_named(case_obj_copy, tag, name) is not None:
                raise VariantsBuildError(
                    "ребёнок %s.%s остался в варианте" % (tag, name))
            parent = _find_parent_named(base_obj_copy, tag, name)
            if parent is None:
                raise VariantsBuildError(
                    "нет удалённого ребёнка %s.%s" % (tag, name))
            parent.remove(_find_child_named(base_obj_copy, tag, name))
        else:
            raise VariantsBuildError("неизвестная операция детей: %s"
                                     % action)
    if _canon(base_copy) != _canon(case_copy):
        raise VariantsBuildError(
            "неожиданная дельта вне объявленных свойств в %s" % target_file)
    result = []
    for override, path, reason in targets:
        base_node = _property_node(base_obj, override)
        case_node = _property_node(case_obj, override)
        if _canon(base_node) == _canon(case_node):
            continue
        entry = {
            "file": target_file,
            "xml_path": path,
            "from": _value_text(base_node),
            "to": _value_text(case_node),
        }
        if reason:
            entry["reason"] = reason
        result.append(entry)
    for operation in presence:
        added = operation["action"] == "add"
        result.append({
            "file": target_file,
            "xml_path": None,
            "change": "child_added" if added else "child_removed",
            "child_kind": operation["tag"],
            "child_name": operation["name"],
            "from": None if added else "present",
            "to": "present" if added else None,
            "reason": "состав детей",
        })
    return result


def _target_text(model, kind: str, base: dict, base_children: dict | None,
                 overrides: list[dict], xml_version: str) -> str:
    text = generate.render_object(
        kind, base["name"], uuid=base["uuid"],
        synonym=languages.items(base["marker"]), marker=base["marker"],
        children=base_children, xml_version=xml_version, model=model)
    if overrides:
        normalized = [
            item if isinstance(item, dict)
            else {"property": item[0], "value": item[1]}
            for item in overrides
        ]
        text = values.apply_overrides(text, normalized)
        text = text.replace(values.OWNER_TOKEN, base["name"])
    return text


def _helper_specs(model, kind: str, base: dict,
                  base_children: dict | None, candidates: list[dict],
                  profiles: dict, xml_version: str) -> list[dict]:
    """Только helper-объекты, на которые реально ссылается набор."""
    baseline_children = {"base": base_children}
    for path, info in (profiles or {}).items():
        baseline_children[path] = info.get("children")
    texts = []
    for path, children in baseline_children.items():
        texts.append(_target_text(
            model, kind, base, children, [], xml_version))
        for payload in ((profiles or {}).get(path, {}).get("target_files")
                        or {}).values():
            if isinstance(payload, bytes):
                texts.append(payload.decode("utf-8-sig", errors="ignore"))
            else:
                texts.append(str(payload))
    for candidate in candidates:
        children = (candidate.get("children")
                    if candidate.get("children") is not None
                    else baseline_children.get(
                        candidate.get("baseline", "base"), base_children))
        try:
            texts.append(_target_text(
                model, kind, base, children,
                candidate.get("overrides") or [], xml_version))
        except Exception:  # noqa: BLE001 - кейс отвергнется при сборке
            continue
        for payload in (candidate.get("target_files") or {}).values():
            if isinstance(payload, bytes):
                texts.append(payload.decode("utf-8-sig", errors="ignore"))
            else:
                texts.append(str(payload))
    names: set[str] = set()
    for text in texts:
        names |= helper_cases.referenced_names([text])
    objects = [{"kind": kind, "name": base["name"], "uuid": base["uuid"]}]
    all_specs = helper_cases.specs(objects)
    target_ref = "%s.%s" % (kind, base["name"])
    for spec in all_specs:
        if target_ref in json.dumps(spec, ensure_ascii=False):
            names.add(spec["name"])
    rules = helper_cases.load_rules()
    if kind in set(rules.get("writeModeKinds") or []):
        without = set(rules.get("writeModeValuesWithoutRegistrar") or [])
        for candidate in candidates:
            target = {"kind": kind, "name": base["name"],
                      "overrides": candidate.get("overrides") or []}
            mode = helper_cases._mode(kind, target, rules)
            if mode not in without:
                doc_kind = rules.get("registerRecordsFor")
                spec = next((item for item in all_specs
                             if item["kind"] == doc_kind), None)
                if spec is not None:
                    names.add(spec["name"])
                    break
    if not names:
        return []
    selected = set(names)
    for _ in range(len(all_specs) + 1):
        rendered = []
        for spec in all_specs:
            if spec["name"] not in selected:
                continue
            try:
                rendered.append(generate.render_object(
                    spec["kind"], spec["name"],
                    synonym=languages.items(spec.get("marker")
                                            or spec["name"]),
                    marker=spec.get("marker"),
                    children=helper_cases.children(spec),
                    xml_version=xml_version, model=model))
            except Exception:  # noqa: BLE001 - helper не собрался
                continue
        updated = selected | helper_cases.referenced_names(rendered)
        if updated == selected:
            break
        selected = updated
    return [spec for spec in all_specs if spec["name"] in selected]


def _target_body_files(kind: str,
                       overrides: list[dict]) -> dict[str, bytes]:
    """Тела корневых видов, у которых свойство меняет формат тела."""
    changed = {item["property"]: values.describe(item["value"])
               for item in overrides or [] if not item.get("owner")}
    if kind == "CommonForm":
        form_type = changed.get("FormType") \
            or defaults.kind_properties(kind).get("formType") or "Ordinary"
        asset, data = body_files.form_asset(form_type, kind)
        suffix = ".bin" if asset.endswith(".bin") else ".xml"
        return {"Ext/Form" + suffix: data}
    if kind == "CommonTemplate":
        template_type = changed.get("TemplateType") \
            or defaults.kind_properties(kind).get("templateType") \
            or "SpreadsheetDocument"
        if template_type == "SpreadsheetDocument":
            return {"Ext/Template.xml":
                    body_files.template_bytes("filled")}
        if template_type == "TextDocument":
            return {"Ext/Template.txt": b"\xef\xbb\xbf"}
        return template_bodies.template_files(template_type, "filled")
    return {}


def _check_target_paths(final_dir: Path, collection: str, name: str,
                        target_files: dict[str, bytes] | None) -> None:
    root = final_dir / collection / name
    paths = [root.with_suffix(".xml")]
    paths.extend(root / relative for relative in (target_files or {}))
    limit = pair_verify.WINDOWS_PATH_LIMIT
    for path in paths:
        if pair_verify._win_len(str(path)) > limit:
            raise VariantsBuildError(
                "путь длиннее %d символов: %s; сократите --dst"
                % (limit, path))


def _config_helper_specs(kind: str, base: dict, specs: list[dict],
                         overrides: list[dict]) -> list[dict]:
    """Учесть WriteMode цели в RegisterRecords helper-документа."""
    rules = helper_cases.load_rules()
    if kind not in set(rules.get("writeModeKinds") or []):
        return specs
    target = {"kind": kind, "name": base["name"], "overrides": overrides}
    mode = helper_cases._mode(kind, target, rules)
    without = set(rules.get("writeModeValuesWithoutRegistrar") or [])
    reference = "%s.%s" % (kind, base["name"])
    result = []
    for spec in specs:
        entry = dict(spec)
        if spec.get("kind") == rules.get("registerRecordsFor"):
            records = [item for item in (spec.get("registerRecords") or [])
                       if item != reference]
            if mode not in without:
                records.append(reference)
                records = helper_cases.sort_records(
                    records, {(kind, base["name"]): base["uuid"]})
            entry["registerRecords"] = records
        result.append(entry)
    return result


def _build_config(directory: Path, model, kind: str, base: dict,
                  base_children: dict | None, specs: list[dict], *,
                  overrides: list[dict], target_files: dict[str, bytes],
                  version: str | None,
                  xml_version: str, compatibility: str | None) -> list[dict]:
    specs = _config_helper_specs(kind, base, specs, overrides)
    objects = [(kind, base["name"])]
    objects += [(spec["kind"], spec["name"]) for spec in specs]
    uuids = {(kind, base["name"]): base["uuid"]}
    synonyms = {(kind, base["name"]): languages.items(base["marker"])}
    markers = {(kind, base["name"]): base["marker"]}
    children = {(kind, base["name"]): base_children}
    options = {}
    for spec in specs:
        key = (spec["kind"], spec["name"])
        synonyms[key] = languages.items(spec.get("marker") or spec["name"])
        children[key] = helper_cases.children(spec)
        options[key] = {
            "modules": spec.get("modules", False),
            "external": spec["kind"] != "CommonForm",
            "indexes": False,
        }
    failures: list[dict] = []
    generate.build_configuration(
        directory, objects, model=model, version=version,
        xml_version=xml_version, object_uuids=uuids,
        object_synonyms=synonyms, object_markers=markers,
        object_children=children, object_options=options,
        object_files={(kind, base["name"]): target_files}
        if target_files else None,
        object_overrides={(kind, base["name"]): overrides}
        if overrides else None,
        failures=failures, compatibility_mode=compatibility)
    return failures


def _sort_key(case: dict):
    return (case["family"], case["property"] or "", case["value"] or "",
            case.get("mode") or "", case.get("baseline") or "base")


def _public_case(case: dict) -> dict:
    result = {
        "id": case["id"],
        "dir": case["dir"],
        "key": case["key"],
        "family": case["family"],
        "property": case["property"],
        "value": case["value"],
        "baseline": case["baseline"],
        "baseline_sha256": case.get("baseline_sha256"),
        "expected_delta": case["expected_delta"],
        "expected_status": case.get("expected_status", "stored"),
        "config_digest": case["config_digest"],
        "input_sha256": case["input_sha256"],
    }
    if case.get("platform_result") is not None:
        result["platform_result"] = case["platform_result"]
    return result


def _carry_platform(staging: Path, previous_root: Path,
                    previous: dict | None, cases: list[dict],
                    *, version: str | None,
                    xml_version: str) -> None:
    if not previous:
        return
    old_cases = {
        item.get("key"): item for item in previous.get("cases") or []
        if isinstance(item, dict) and item.get("key")
    }
    for case in cases:
        old = old_cases.get(case["key"])
        if not old:
            continue
        result = old.get("platform_result")
        if not isinstance(result, dict) or result.get("status") not in (
                "platform_proven", "platform_normalized"):
            continue
        if old.get("config_digest") != case["config_digest"] \
                or old.get("input_sha256") != case["input_sha256"]:
            continue
        if result.get("platform_version") != str(version or "") \
                or result.get("xml_version") != xml_version \
                or result.get("delta_match") is not True:
            continue
        old_report = result.get("report")
        old_json = result.get("report_json")
        new_report = "cmp/%04d.report.txt" % case["id"]
        new_json = "cmp/%04d.report.json" % case["id"]
        if not old_report or not old_json:
            continue
        source_report = previous_root / old_report
        source_json = previous_root / old_json
        if not source_report.is_file() or not source_json.is_file():
            continue
        target_report = staging / new_report
        target_report.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_report, target_report)
        shutil.copy2(source_json, staging / new_json)
        carried = dict(result)
        carried["report"] = new_report
        carried["report_json"] = new_json
        case["platform_result"] = carried


def _combined_status(cases: list[dict]) -> str:
    if not cases or any(not case.get("platform_result") for case in cases):
        return "built"
    statuses = [case["platform_result"]["status"] for case in cases]
    if all(status in ("platform_proven", "platform_normalized")
           for status in statuses):
        return ("platform_normalized"
                if "platform_normalized" in statuses else "platform_proven")
    return "built"


def _write_manifest(root: Path, kind: str, cases: list[dict],
                    excluded: list[dict], *, version: str | None,
                    xml_version: str) -> None:
    files = manifest.collect_files(root)
    status = _combined_status(cases)
    document = {
        "schema_version": 1,
        "kind": "variants",
        "set": kind,
        "evidence": {
            "status": status,
            "platform_version": str(version or ""),
            "source_version": xml_version,
            "cases": len(cases),
            "excluded": len(excluded),
            "rounds": ("cached/platform results" if status != "built"
                       else "generated"),
        },
        "variants": "variants.json",
        "files": files,
    }
    _write_json(root / "manifest.json", document)


def _check_hashes(kind_root: Path, existing: dict | None,
                  base_digest: dict, cases: list[dict],
                  *, filters_active: bool) -> dict:
    if not existing:
        raise VariantsCheckError("нет variants.json для %s" % kind_root)
    if existing.get("base_config_digest") != base_digest:
        raise VariantsCheckError("base: config_digest изменился")
    old_cases = {
        item.get("key"): item for item in existing.get("cases") or []
        if isinstance(item, dict) and item.get("key")
    }
    for case in cases:
        old = old_cases.get(case["key"])
        if old is None:
            raise VariantsCheckError("новый кейс: %s" % case["key"])
        if old.get("config_digest") != case["config_digest"]:
            raise VariantsCheckError(
                "%s: config_digest изменился" % case["key"])
        if old.get("input_sha256") != case["input_sha256"]:
            raise VariantsCheckError(
                "%s: input_sha256 изменился" % case["key"])
    if not filters_active:
        extra = sorted(set(old_cases) - {case["key"] for case in cases})
        if extra:
            raise VariantsCheckError("исчез кейс: %s" % extra[0])
    return {"schema_version": 1, "kind": existing.get("kind"),
            "checked": len(cases), "ok": True}


def build(model, kind: str, dst, *, version: str | None = None,
          xml_version: str = "2.20", limit: int | None = None,
          property_filter: str | None = None,
          family_filter: str | None = None,
          all_values: bool = False, compatibility: str | None = None,
          bodies: bool = False, config_name: str = "Конфигурация",
          check: bool = False, include_standard: bool = False,
          include_default: bool = False) -> dict:
    """Собрать набор вариантов вида в `<dst>/<Kind>/`."""
    root = Path(dst) / kind
    root.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".v-", dir=str(root.parent)))
    try:
        with versioning.use(xml_version), versioning.use_model(model):
            document = _build(
                staging, model, kind, version=version,
                xml_version=xml_version, limit=limit,
                property_filter=property_filter,
                family_filter=family_filter, all_values=all_values,
                compatibility=compatibility, bodies=bodies,
                config_name=config_name, check=check,
                include_standard=include_standard,
                include_default=include_default, previous_root=root)
        if check:
            return document
        _replace_root(staging, root)
        return document
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _build(staging: Path, model, kind: str, *, version: str | None,
           xml_version: str, limit: int | None,
           property_filter: str | None, family_filter: str | None,
           all_values: bool, compatibility: str | None, bodies: bool,
           config_name: str, check: bool, include_standard: bool,
           include_default: bool, previous_root: Path) -> dict:
    include_standard = (include_standard
                        or variant_catalog.family_requested(
                            family_filter, "standard"))
    catalog = variant_catalog.collect(
        model, kind, limit=limit, all_values=all_values, bodies=bodies,
        config_name=config_name, include_standard=include_standard,
        include_default=include_default)
    base = catalog["identity"]
    base_children = catalog["base_children"]
    profiles = catalog.get("baselines") or {}
    helper_specs = _helper_specs(
        model, kind, base, base_children, catalog["cases"], profiles,
        xml_version)
    baseline_info = {}
    for path in ["base", *sorted(profiles)]:
        children = (base_children if path == "base"
                    else profiles[path]["children"])
        overrides = profiles.get(path, {}).get("overrides", [])
        baseline_target_files = dict(_target_body_files(kind, overrides))
        if path != "base":
            baseline_target_files.update(
                profiles[path].get("target_files") or {})
        directory = staging / path
        _check_target_paths(
            previous_root / path, catalog["collection"], base["name"],
            baseline_target_files)
        failures = _build_config(
            directory, model, kind, base, children, helper_specs,
            overrides=overrides, target_files=baseline_target_files,
            version=version, xml_version=xml_version,
            compatibility=compatibility)
        if failures:
            raise VariantsBuildError(
                "baseline %s отвергнут: %s"
                % (path, "; ".join(item.get("reason", "")
                                   for item in failures)))
        baseline_info[path] = {
            "children": children,
            "files": digest.tree_files(directory),
            "digest": config_digest(directory),
            "input": input_digest(
                kind, "base" if path == "base" else "baseline:" + path,
                platform_version=version, xml_version=xml_version,
                expected_delta=[]),
        }
    base_digest = baseline_info["base"]["digest"]
    base_input = baseline_info["base"]["input"]

    collection = catalog["collection"]
    target_rel = "%s/%s.xml" % (collection, base["name"])
    helper_prefixes = {
        "%s/%s" % (generate.collection_of(spec["kind"]), spec["name"])
        for spec in helper_specs
    }

    def _is_helper_file(relative: str) -> bool:
        return any(relative == prefix + ".xml"
                   or relative.startswith(prefix + "/")
                   for prefix in helper_prefixes)

    tmp_cases = staging / "t"
    tmp_cases.mkdir()
    built, excluded = [], list(catalog["excluded"])
    for index, candidate in enumerate(catalog["cases"]):
        case_dir = tmp_cases / ("%04d" % index)
        declared = list(candidate["overrides"])
        baseline_path = candidate.get("baseline") or "base"
        try:
            if baseline_path not in baseline_info:
                raise VariantsBuildError(
                    "неизвестный baseline: %s" % baseline_path)
            baseline = baseline_info[baseline_path]
            baseline_files = baseline["files"]
            target_files = dict(
                _target_body_files(kind, candidate["overrides"]))
            target_files.update(candidate.get("target_files") or {})
            _check_target_paths(
                previous_root / "c" / "0000", collection, base["name"],
                target_files)
            case_children = (candidate.get("children")
                             if candidate.get("children") is not None
                             else baseline["children"])
            case_failures = _build_config(
                case_dir, model, kind, base, case_children,
                helper_specs, overrides=candidate["overrides"],
                target_files=target_files,
                version=version, xml_version=xml_version,
                compatibility=compatibility)
            if case_failures:
                raise VariantsBuildError(
                    "; ".join(item.get("reason", "")
                              for item in case_failures))
            case_files = digest.tree_files(case_dir)
            changed = sorted(
                relative for relative
                in set(baseline_files) | set(case_files)
                if baseline_files.get(relative) != case_files.get(relative))
            same = candidate.get("expected_status") == "same_as_default"
            if not changed and not same:
                excluded.append({
                    "key": candidate["key"], "family": candidate["family"],
                    "property": candidate["property"],
                    "value": candidate["value"],
                    "reason": "значение совпадает с базовым",
                })
                shutil.rmtree(case_dir, ignore_errors=True)
                continue
            target_prefix = "%s/%s/" % (collection, base["name"])
            extra_files = [relative for relative in changed
                           if relative != target_rel]
            unexpected = [relative for relative in extra_files
                          if not relative.startswith(target_prefix)
                          and not _is_helper_file(relative)]
            if unexpected:
                raise VariantsBuildError(
                    "неожиданная дельта файлов: %s"
                    % ", ".join(unexpected[:3]))
            if target_rel in changed:
                root_declared = [item["property"] for item in declared
                                 if not item.get("owner")]
                delta = _object_delta(
                    baseline_files[target_rel], case_files[target_rel], kind,
                    declared, target_rel,
                    derived=_derived_xml(kind, root_declared),
                    presence=candidate.get("presence"))
            elif extra_files or same:
                delta = []
            else:
                raise VariantsBuildError(
                    "не изменился XML объекта: %s" % target_rel)
            for relative in sorted(extra_files):
                is_helper = (not relative.startswith(target_prefix)
                             and _is_helper_file(relative))
                if relative in baseline_files and relative in case_files:
                    reason = ("helper-объект изменён для варианта"
                              if is_helper else "тело объекта изменено")
                    entry = {"file": relative, "xml_path": None,
                             "from": "modified", "to": "modified",
                             "reason": reason}
                elif relative in case_files:
                    entry = {"file": relative, "xml_path": None,
                             "from": None, "to": "present",
                             "reason": ("helper-объект для варианта"
                                        if is_helper else
                                        "тело объекта для варианта")}
                else:
                    entry = {"file": relative, "xml_path": None,
                             "from": "present", "to": None,
                             "reason": ("helper-объект отсутствует у варианта"
                                        if is_helper else
                                        "тело объекта отсутствует у варианта")}
                delta.append(entry)
            if same:
                # На входе умолчание может быть записано явно. После
                # выгрузки ожидаем полного совпадения с базой.
                delta = []
            elif not delta:
                excluded.append({
                    "key": candidate["key"], "family": candidate["family"],
                    "property": candidate["property"],
                    "value": candidate["value"],
                    "reason": "значение совпадает с базовым",
                })
                shutil.rmtree(case_dir, ignore_errors=True)
                continue
            case = dict(candidate)
            case["baseline"] = baseline_path
            case["baseline_sha256"] = baseline["digest"]["tree_sha256"]
            case["expected_delta"] = delta
            case["work_dir"] = case_dir
            case["config_digest"] = config_digest(case_dir)
            case["input_sha256"] = input_digest(
                kind, case["key"], platform_version=version,
                xml_version=xml_version, expected_delta=delta,
                baseline_sha256=case["baseline_sha256"])
            built.append(case)
        except VariantsBuildError as error:
            excluded.append({
                "key": candidate["key"], "family": candidate["family"],
                "property": candidate["property"],
                "value": candidate["value"],
                "reason": str(error),
            })
            shutil.rmtree(case_dir, ignore_errors=True)
    built.sort(key=_sort_key)
    for number, case in enumerate(built, 1):
        case["id"] = number
        case["dir"] = "c/%04d" % number
    selected = variant_catalog.select(
        built, property_filter=property_filter,
        family_filter=family_filter)
    selected_keys = {case["key"] for case in selected}
    for case in built:
        if case["key"] not in selected_keys:
            shutil.rmtree(case["work_dir"], ignore_errors=True)
            continue
        target = staging / case["dir"]
        target.parent.mkdir(parents=True, exist_ok=True)
        case["work_dir"].rename(target)
        case.pop("work_dir", None)
    shutil.rmtree(tmp_cases, ignore_errors=True)
    used_baselines = {"base"}
    used_baselines.update(case.get("baseline") or "base"
                          for case in selected)
    for path in profiles:
        if path not in used_baselines:
            shutil.rmtree(staging / path, ignore_errors=True)

    if check:
        existing = _read_json(previous_root / "variants.json")
        return _check_hashes(
            previous_root, existing, base_digest, selected,
            filters_active=bool(property_filter or family_filter))

    previous = _read_json(previous_root / "variants.json")
    _carry_platform(staging, previous_root, previous, selected,
                    version=version, xml_version=xml_version)
    exposed = [_public_case(case) for case in selected]
    document = {
        "schema_version": 1,
        "kind": kind,
        "collection": collection,
        "identity": dict(base),
        "base": "base",
        "base_config_digest": base_digest,
        "base_input_sha256": base_input,
        "profiles": {
            path: {
                "config_digest": info["digest"],
                "input_sha256": info["input"],
            }
            for path, info in sorted(baseline_info.items())
            if path != "base" and path in used_baselines
        },
        "cases": exposed,
        "excluded": sorted(excluded, key=lambda item: item.get("key", "")),
        "filters": {"property": property_filter,
                    "family": family_filter},
    }
    _write_json(staging / "variants.json", document)

    path_error = pair_verify._long_path_error(
        [staging], [("target", previous_root)])
    if path_error:
        raise VariantsBuildError(path_error)
    _write_manifest(staging, kind, exposed, document["excluded"],
                    version=version, xml_version=xml_version)
    return document
