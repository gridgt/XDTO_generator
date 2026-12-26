"""Проверка инварианта I10 (`PAIR_MODE.md`): `/MergeCfg` → сверка дерева.

Собирает `MergeSettings.xml`, вызывает `DESIGNER /MergeCfg`, выгружает
результат через `ibcmd` и сверяет его с ожидаемым деревом (`merged/` или
`right/`).
"""

from __future__ import annotations

import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

from ..errors import XgenError
from ..platform import designer
from ..platform import ibcmd as platform
from ..platform import load as platform_load
from ..proof import digest
from ..progress import stage

MERGE_SETTINGS_VERSION = "1.2"
MERGE_NS = "http://v8.1c.ru/8.3/config/merge/settings"
VALID_RULES = frozenset({
    "DoNotMerge",
    "GetFromSecondConfiguration",
    "MergePrioritizingMainConfiguration",
    "MergePrioritizingSecondConfiguration",
    "MergeWithExternalTool",
})


class MergeVerifyError(XgenError):
    """Инвариант I10 нарушен или `/MergeCfg` завершился ошибкой."""


def _cfg_name(tree: Path) -> str:
    root_xml = Path(tree) / "Configuration.xml"
    if not root_xml.is_file():
        return "Configuration"
    root = ET.fromstring(root_xml.read_bytes())
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] == "Name" and elem.text:
            return elem.text
    return "Configuration"


def _add_cfg_header(parent: ET.Element, tag: str, name: str,
                    version: str, vendor: str) -> None:
    node = ET.SubElement(parent, tag)
    ET.SubElement(node, "Name").text = name
    ET.SubElement(node, "Version").text = version
    vendor_el = ET.SubElement(node, "Vendor")
    if vendor:
        vendor_el.text = vendor


def merge_settings_xml(left_name: str, right_name: str, *,
                       objects: list[str] | None = None,
                       rule: str = "GetFromSecondConfiguration",
                       relation: str = "ConfigurationsNotRelated",
                       format_version: str = MERGE_SETTINGS_VERSION,
                       platform_version: str | None = None,
                       version: str = "",
                       vendor: str = "",
                       allow_deletion: bool = False,
                       copy_objects: bool = False,
                       object_order: str | None = None) -> str:
    """Сформировать `MergeSettings.xml` для batch-объединения `/MergeCfg`."""
    if rule not in VALID_RULES:
        raise MergeVerifyError("недопустимое правило MergeRule: %s" % rule)
    attrs = {"version": format_version, "xmlns": MERGE_NS}
    if platform_version:
        attrs["platformVersion"] = platform_version
    root = ET.Element("Settings", attrs)
    _add_cfg_header(root, "MainConfiguration", left_name, version, vendor)
    _add_cfg_header(root, "SecondConfiguration", right_name, version, vendor)

    params = ET.SubElement(root, "Parameters")
    ET.SubElement(params, "ConfigurationsRelation").text = relation
    ET.SubElement(params, "AllowMainConfigurationObjectDeletion").text = (
        "true" if allow_deletion else "false")
    ET.SubElement(params, "CopyObjectsMode").text = (
        "true" if copy_objects else "false")
    if objects:
        objs_el = ET.SubElement(root, "Objects")
        for full_name in objects:
            obj_el = ET.SubElement(objs_el, "Object", {"fullName": full_name})
            ET.SubElement(obj_el, "MergeRule").text = rule
            if object_order:
                ET.SubElement(obj_el, "ObjectOrder").text = object_order

    ET.indent(root, space="\t")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
        root, encoding="unicode") + "\n"


def verify_merge(ibcmd, designer_exe, left_tree, right_tree, work, *,
                 expected_tree=None,
                 objects: list[str] | None = None,
                 rule: str = "GetFromSecondConfiguration",
                 relation: str = "ConfigurationsNotRelated",
                 platform_version: str = "8.3.27.2214",
                 xml_version: str = "2.20",
                 allow_deletion: bool = False,
                 copy_objects: bool = False,
                 object_order: str | None = None) -> dict:
    """Выполнить `/MergeCfg` (left + right → merged) и проверить I10."""
    from ..verify import pair as pair_verify

    left_tree = Path(left_tree)
    right_tree = Path(right_tree)
    expected = Path(expected_tree) if expected_tree is not None else right_tree
    work = Path(work).resolve()
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    main_work = work / "main"
    main_ib = main_work / "ib"
    right_work = work / "right"
    right_cf = work / "right.cf"
    merged_dir = work / "merged_platform"
    settings_path = work / "MergeSettings.xml"

    with stage("merge right: импорт XML в ИБ"):
        ok, output = platform_load.load_tree(
            ibcmd, designer_exe, right_work, right_tree)
        if not ok:
            raise MergeVerifyError(
                "импорт right: %s" % platform.first_error(output))
    with stage("merge right: сборка right.cf"):
        ok, output = platform.save_config(
            ibcmd, right_work, right_work / "ib", right_cf)
        if not ok:
            raise MergeVerifyError(
                "сохранение right.cf: %s" % platform.first_error(output))
    with stage("merge left: импорт XML в ИБ"):
        ok, output = platform_load.load_tree(
            ibcmd, designer_exe, main_work, left_tree)
        if not ok:
            raise MergeVerifyError(
                "импорт left: %s" % platform.first_error(output))

    settings_text = merge_settings_xml(
        _cfg_name(left_tree), _cfg_name(right_tree),
        objects=objects, rule=rule, relation=relation,
        allow_deletion=allow_deletion, copy_objects=copy_objects,
        object_order=object_order)
    settings_path.write_text(settings_text, encoding="utf-8")

    with stage("/MergeCfg"):
        designer.merge_cfg(
            designer_exe, work / "designer", main_ib, right_cf, settings_path)

    with stage("merge: выгрузка merged_platform"):
        ok, output = platform.export_config(
            ibcmd, main_work, main_ib, merged_dir)
        if not ok:
            raise MergeVerifyError(
                "экспорт merged_platform: %s" % platform.first_error(output))

    diff = pair_verify.compare_platform(expected, merged_dir)
    status = "platform_proven" if diff["clean"] else "merge_mismatch"
    return {
        "schema_version": 1,
        "invariant": "I10",
        "status": status,
        "rule": rule,
        "relation": relation,
        "platform_version": platform_version,
        "xml_version": xml_version,
        "settings": str(settings_path),
        "merged_dir": str(merged_dir),
        "diff": diff,
    }


def _xml_prop(tree: Path, tag: str, default: str = "") -> str:
    root_xml = Path(tree) / "Configuration.xml"
    if not root_xml.is_file():
        return default
    root = ET.fromstring(root_xml.read_bytes())
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] == tag and elem.text:
            return elem.text
    return default


def _extension_transfer(left_tree, right_tree, name: str, uuid: str | None) -> dict:
    """Применить единственную дельту extension-adopted в памяти без пересборки XML."""
    left = digest.tree_files(left_tree, exclude=())
    right = digest.tree_files(right_tree, exclude=())
    target = "Configuration.xml"
    try:
        config = ET.fromstring(left[target]).find("{*}Configuration")
    except (KeyError, ET.ParseError) as error:
        raise MergeVerifyError("не удалось прочитать Configuration.xml") from error
    if (config is None or not config.get("uuid")
            or (uuid is not None and config.get("uuid") != uuid)
            or config.findtext("{*}Properties/{*}Name") != name):
        raise MergeVerifyError("не совпадает имя или UUID расширения")
    tag = "ConfigurationExtensionPurpose"
    purposes = config.findall("{*}Properties/{*}" + tag)
    before = b"<ConfigurationExtensionPurpose>Customization</ConfigurationExtensionPurpose>"
    if (len(purposes) != 1 or purposes[0].text != "Customization"
            or left[target].count(before) != 1):
        raise MergeVerifyError("ожидалось одно назначение Customization")
    after = before.replace(b"Customization", b"AddOn")
    left[target] = left[target].replace(before, after)
    if left != right:
        raise MergeVerifyError(
            "перенос Customization → AddOn не воспроизводит правое дерево расширения")
    return {"mode": "xml", "property": tag, "uuid": config.get("uuid"),
            "left": "Customization", "right": "AddOn"}


def verify_extension_pair(ibcmd, base_tree, left_tree, right_tree, work, *,
                          ext_name: str, ext_uuid: str | None = None,
                          platform_version: str = "8.3.27.2214",
                          xml_version: str = "2.20") -> dict:
    """Проверить пару CFE-расширений (`left`/`right`) над `base/` через `ibcmd`."""
    from ..verify import pair as pair_verify

    transfer = _extension_transfer(left_tree, right_tree, ext_name, ext_uuid)
    purpose_flag = {
        "Customization": "customization", "AddOn": "add-on", "Patch": "patch",
    }
    work = Path(work).resolve()
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    base_ib = work / "base" / "ib"
    with stage("extension base: импорт XML в ИБ"):
        ok, output = platform.create_from_tree(
            ibcmd, work / "base", Path(base_tree), base_ib)
        if not ok:
            raise MergeVerifyError(
                "импорт base: %s" % platform.first_error(output))
    sides = {}
    for side, tree in (("left", Path(left_tree)), ("right", Path(right_tree))):
        side_work = work / side
        side_ib = side_work / "ib"
        shutil.copytree(base_ib, side_ib)
        exported = work / ("%s_platform" % side)
        prefix = _xml_prop(tree, "NamePrefix", "РП_")
        purpose = purpose_flag.get(
            _xml_prop(tree, "ConfigurationExtensionPurpose"), "customization")
        with stage("extension %s: create/import/export" % side):
            steps = (
                ("extension create", (
                    "extension", "create", "--db-path=%s" % side_ib,
                    "--name=%s" % ext_name, "--name-prefix=%s" % prefix,
                    "--purpose=%s" % purpose)),
                ("config import", (
                    "config", "import", "--db-path=%s" % side_ib,
                    "--extension=%s" % ext_name, tree)),
                ("config export", (
                    "config", "export", "--db-path=%s" % side_ib,
                    "--extension=%s" % ext_name, exported)),
            )
            for label, cmd in steps:
                ok, output = platform.run(ibcmd, side_work, *cmd)
                if not ok:
                    raise MergeVerifyError(
                        "%s %s: %s" % (side, label, platform.first_error(output)))
        sides[side] = pair_verify.compare_platform(tree, exported)
    clean = all(item["clean"] for item in sides.values())
    return {
        "schema_version": 1,
        "invariant": "CFE",
        "status": "platform_proven" if clean else "platform_normalized",
        "platform_version": platform_version,
        "xml_version": xml_version,
        "transfer": transfer,
        "platform_merge_performed": False,
        "extension": ext_name,
        "sides": sides,
    }
