"""Структурные парные кейсы (`PAIR_MODE.md` §7): rename, collision, child-*, extension-adopted.

Строят `left/` и `right/` с контролируемой идентичностью (общие или свои
`uuid`, имена и порядок детей) и записывают `pair.json` с ожидаемой дельтой
для `/CompareCfg` и `/MergeCfg` (или проверки CFE через `ibcmd`).
"""

from __future__ import annotations

import json
from pathlib import Path

from .. import children as child_data
from .. import generate, identity, languages, paths, versioning
from ..errors import XgenError
from ..proof import digest

CASES = (
    "rename",
    "collision",
    "child-add",
    "child-remove",
    "child-reorder",
    "extension-adopted",
)
DEFAULT_CHILD = "Attribute"


class StructuralPairError(XgenError):
    """Ошибка сборки структурного парного кейса."""


def _child_entries(kind: str, parent_name: str, child_kind: str,
                   names: list[str]) -> dict:
    list_key = child_data.LISTS.get(child_kind)
    if not list_key:
        raise StructuralPairError("неизвестный вид ребёнка: %s" % child_kind)
    return {
        list_key: [
            child_data.child_data(child_kind, name, kind, parent_name)
            for name in names
        ]
    }


def _own_minimal_children(kind: str, name: str, marker: str) -> dict | None:
    """Минимальные дети правой стороны collision с собственными UUID."""
    from ..cases import variants

    minimal = variants._minimal_children(kind, name, variants.load_rules())
    if not minimal:
        return None
    for list_key, items in minimal.items():
        for item in items:
            item["uuid"] = identity.uuid_of(
                "%s/child/%s/%s" % (marker, list_key, item["name"]))
    return minimal


def _render_side(side_dir: Path, kind: str, name: str, uuid: str,
                 marker: str, children: dict | None, *,
                 synonym: str | None = None, model=None,
                 version: str | None = None,
                 xml_version: str = "2.20") -> None:
    key = (kind, name)
    generate.build_configuration(
        side_dir, [key], model=model, version=version,
        xml_version=xml_version,
        object_uuids={key: uuid},
        object_synonyms={key: languages.items(
            marker if synonym is None else synonym)},
        object_markers={key: marker},
        object_children={key: children} if children else None)


def _plan_rename(kind: str, base: dict, collection: str) -> dict:
    left_name = base["name"]
    right_name = left_name + "_Renamed"
    return {
        "left_name": left_name,
        "right_name": right_name,
        "uuid": base["uuid"],
        "marker": base["marker"],
        "identity": {"uuid": "shared", "name": "own", "child_uuids": "shared"},
        "left_children": None,
        "right_children": None,
        "delta": [{
            "file": "%s/%s.xml" % (collection, left_name),
            "right_file": "%s/%s.xml" % (collection, right_name),
            "xml_path": "%s/Properties/Name" % kind,
            "left": left_name,
            "right": right_name,
        }],
        "expected_compare": {"objects": 1, "changed": 1,
                             "added": 0, "deleted": 0, "order_only": 0},
        "merge_rule": "GetFromSecondConfiguration",
        "allow_deletion": False,
        "object_order": None,
    }


def _plan_collision(kind: str, base: dict, collection: str) -> dict:
    name = base["name"]
    right_id = identity.variant(kind, "structural", "collision:right",
                                role="pair")
    return {
        "left_name": name,
        "right_name": name,
        "uuid": base["uuid"],
        "right_uuid": right_id["uuid"],
        "marker": base["marker"],
        "right_marker": right_id["marker"],
        "identity": {"uuid": "own", "name": "shared", "child_uuids": "own"},
        "left_children": None,
        "right_children": _own_minimal_children(kind, name, right_id["marker"]),
        "delta": [{
            "file": "%s/%s.xml" % (collection, name),
            "xml_path": "%s/@uuid" % kind,
            "left": base["uuid"],
            "right": right_id["uuid"],
        }],
        "expected_compare": {"objects": 0, "changed": 0,
                             "added": 0, "deleted": 0, "order_only": 0},
        "compare_mapping": "ByObjectName",
        "merge_rule": "GetFromSecondConfiguration",
        "allow_deletion": False,
        "object_order": None,
    }


def _plan_children(kind: str, case: str, child_kind: str,
                   base: dict, collection: str) -> dict:
    name = base["name"]
    c1, c2 = child_kind + "1", child_kind + "2"
    if case == "child-add":
        left_names, right_names = [c1], [c1, c2]
        expected = {"objects": 1, "changed": 1, "added": 1,
                    "deleted": 0, "order_only": 0}
        allow_deletion, order = False, None
    elif case == "child-remove":
        left_names, right_names = [c1, c2], [c1]
        expected = {"objects": 1, "changed": 1, "added": 0,
                    "deleted": 1, "order_only": 0}
        allow_deletion, order = True, None
    else:  # child-reorder
        left_names, right_names = [c1, c2], [c2, c1]
        expected = {"objects": 1, "changed": 0, "added": 0,
                    "deleted": 0, "order_only": 1}
        allow_deletion, order = False, "GetFromSecondConfiguration"
    return {
        "left_name": name,
        "right_name": name,
        "uuid": base["uuid"],
        "marker": base["marker"],
        "identity": {"uuid": "shared", "name": "shared",
                     "child_uuids": "shared"},
        "left_children": _child_entries(kind, name, child_kind, left_names),
        "right_children": _child_entries(kind, name, child_kind, right_names),
        "delta": [{
            "file": "%s/%s.xml" % (collection, name),
            "xml_path": "%s/ChildObjects/%s" % (kind, child_kind),
            "left": left_names,
            "right": right_names,
        }],
        "expected_compare": expected,
        "merge_rule": "GetFromSecondConfiguration",
        "allow_deletion": allow_deletion,
        "object_order": order,
    }


def _plan(kind: str, case: str, child_kind: str) -> dict:
    if case not in CASES:
        raise StructuralPairError(
            "неизвестный структурный кейс %s; допустимы: %s"
            % (case, ", ".join(CASES)))
    base = identity.variant(kind, "structural", case, role="pair")
    collection = generate.collection_of(kind)
    if case == "rename":
        return _plan_rename(kind, base, collection)
    if case == "collision":
        return _plan_collision(kind, base, collection)
    return _plan_children(kind, case, child_kind, base, collection)


def _write_pair_json(dst: Path, document: dict) -> dict:
    (dst / "pair.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return document


def _sides_digest(dst: Path) -> dict:
    return {
        side: {"tree": side, "inputs_sha256": digest.tree_digest(dst / side)}
        for side in ("left", "right")
    }


def _build_extension_adopted(dst: Path, *, model=None,
                             version: str | None = None,
                             xml_version: str = "2.20") -> dict:
    """Собрать пару CFE-расширений над общей базой с одной дельтой свойства."""
    from ..cases import extensions

    if model is None:
        from ..model import platform, xdto

        model = xdto.XDToModel.from_platform_bin(platform.find(version))
    profile = extensions.load_profile()
    base_objs = [(item["kind"], item["name"]) for item in profile["baseObjects"]]
    base_dir = dst / "base"
    enum_name = next((n for k, n in base_objs if k == "Enum"), None)
    base_children = ({
        ("Enum", enum_name): {"enumValues": [child_data.child_data(
            "EnumValue", profile["defaultEnumValueName"], "Enum", enum_name)]},
    } if enum_name else None)
    ext_name = identity.variant("Configuration", "structural",
                                "extension-adopted", role="pair")["name"]
    left_purpose, right_purpose = "Customization", "AddOn"
    with versioning.use(xml_version):
        generate.build_configuration(
            base_dir, base_objs, name="База", model=model, version=version,
            xml_version=xml_version, object_children=base_children)
        for side, purpose in (("left", left_purpose), ("right", right_purpose)):
            extensions.build_extension(
                dst / side, name=ext_name, prefix="РП_", purpose=purpose,
                base_dir=base_dir, base_objects=base_objs,
                xml_version=xml_version, include_form=False, model=model)
    return _write_pair_json(dst, {
        "schema_version": 1, "case": "structural/extension-adopted",
        "kind": "Configuration", "collection": "Configuration",
        "object": {"name": ext_name, "right_name": ext_name,
                   "uuid": extensions.det_uuid("Extension", ext_name)},
        "base_dir": "base",
        "adopted_objects": ["%s.%s" % (k, n) for k, n in base_objs],
        "identity": {"uuid": "shared", "name": "shared",
                     "child_uuids": "shared"},
        "delta": [{"file": "Configuration.xml",
                   "xml_path": "Configuration/Properties/ConfigurationExtensionPurpose",
                   "left": left_purpose, "right": right_purpose}],
        "platform_delta": [],
        "expected_compare": {"objects": 1, "changed": 1,
                             "added": 0, "deleted": 0, "order_only": 0},
        "expected_merge": {"rule": "GetFromSecondConfiguration",
                           "relation": "ConfigurationsNotRelated",
                           "allow_deletion": False, "object_order": None,
                           "objects": ["Configuration.%s" % ext_name]},
        "sides": _sides_digest(dst),
    })


def build(kind: str, case: str, dst, *, model=None,
          version: str | None = None, xml_version: str = "2.20",
          child_kind: str = DEFAULT_CHILD) -> dict:
    """Собрать один структурный парный кейс (`left/`, `right/`, `pair.json`)."""
    dst = Path(dst)
    paths.require_empty_output(dst)
    if case == "extension-adopted":
        from ..cases import extensions

        kinds = {obj["kind"] for obj in extensions.load_profile()["baseObjects"]}
        if kind != "Configuration" and kind not in kinds:
            raise StructuralPairError(
                "extension-adopted не заимствует %s. Допустимы Configuration и %s"
                % (kind, ", ".join(sorted(kinds))))
        return _build_extension_adopted(
            dst, model=model, version=version, xml_version=xml_version)
    collection = generate.collection_of(kind)
    with versioning.use(xml_version):
        plan = _plan(kind, case, child_kind)
        _render_side(dst / "left", kind, plan["left_name"], plan["uuid"],
                     plan["marker"], plan["left_children"],
                     model=model, version=version, xml_version=xml_version)
        _render_side(dst / "right", kind, plan["right_name"],
                     plan.get("right_uuid", plan["uuid"]),
                     plan.get("right_marker", plan["marker"]),
                     plan["right_children"], synonym=plan["marker"],
                     model=model, version=version, xml_version=xml_version)

    obj_info = {
        "name": plan["left_name"],
        "right_name": plan["right_name"],
        "uuid": plan["uuid"],
    }
    if "right_uuid" in plan:
        obj_info["right_uuid"] = plan["right_uuid"]
    document = {
        "schema_version": 1,
        "case": "structural/%s" % case,
        "kind": kind,
        "collection": collection,
        "object": obj_info,
        "identity": plan["identity"],
        "delta": plan["delta"],
        "platform_delta": [],
        "expected_compare": plan["expected_compare"],
        "expected_merge": {
            "rule": plan["merge_rule"],
            "relation": "ConfigurationsNotRelated",
            "allow_deletion": plan["allow_deletion"],
            "object_order": plan["object_order"],
            "objects": ["%s.%s" % (kind, plan["left_name"])],
        },
        "sides": _sides_digest(dst),
    }
    if "compare_mapping" in plan:
        document["compare_mapping"] = plan["compare_mapping"]
    return _write_pair_json(dst, document)


def build_all(kind: str, dst, *, model=None, version: str | None = None,
              xml_version: str = "2.20",
              child_kind: str = DEFAULT_CHILD) -> dict:
    """Собрать все структурные кейсы в подкаталоги `<dst>/<case>`."""
    dst = Path(dst)
    paths.require_empty_output(dst)
    results = {}
    for case in CASES:
        case_kind = "Configuration" if case == "extension-adopted" else kind
        results[case] = build(
            case_kind, case, dst / case, model=model, version=version,
            xml_version=xml_version, child_kind=child_kind)
    return {"schema_version": 1, "kind": kind, "cases": list(CASES),
            "documents": results}
