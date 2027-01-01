"""Генерация расширений конфигурации (CFE) из данных `data/extensions.json`.

Поддерживает корень расширения (`ObjectBelonging=Adopted`, назначения
`Patch`/`Customization`/`AddOn`, `NamePrefix`, `DefaultRoles`, режим
совместимости), заимствованные объекты с собственными и заимствованными детьми,
переопределения свойств (`PropertyState`), предопределённые элементы
(`Ext/Predefined.xml`), заимствованную управляемую форму (`BaseForm`,
`id >= 1000000`) с перехватчиками событий (`Before`/`After`/`Override`/
`ChangeAndValidate`), собственные объекты и 5 свойств устойчивости 8.5.4
(формат `2.22+`).
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

from .. import children as child_mod
from .. import generate, paths, textio, versioning
from ..errors import GenerateError
from ..model import versions as version_data
from ..proof import digest
from ..render import det_uuid, template_set

PROFILE_PATH = paths.DATA / "extensions.json"
CHILD_ORDER = (
    "EnumValue", "Resource", "Attribute", "Dimension",
    "TabularSection", "Form", "Command",
)


@lru_cache(maxsize=1)
def load_profile() -> dict:
    if not PROFILE_PATH.is_file():
        raise GenerateError("нет профиля расширений: %s" % PROFILE_PATH)
    return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))


def matrix_kinds(xml_version: str = "2.22") -> list[str]:
    """Все заимствуемые корневые виды, доступные в указанном формате XML."""
    return [item["kind"] for item in load_profile()["matrixKinds"]
            if versioning.at_least(xml_version, item["minVersion"])]


def resilience_variants() -> list[dict]:
    """Полное перечисление вариантов свойств устойчивости 8.5.4."""
    return list(load_profile()["resilienceVariants"])


def _validate_enum(value: str, enum_name: str, profile: dict) -> str:
    allowed = profile["enums"][enum_name]
    if value not in allowed:
        raise GenerateError(
            "недопустимое значение %s=%r (допустимо: %s)"
            % (enum_name, value, ", ".join(allowed)))
    return value


def _matrix_property_states(xml_version: str, profile: dict) -> list[str]:
    table = profile["matrixPropertyStateValues"]
    eligible = [ver for ver in table if versioning.at_least(xml_version, ver)]
    if not eligible:
        raise GenerateError(
            "нет набора PropertyState для версии %s" % xml_version)
    best = max(eligible, key=versioning.key)
    return list(table[best])


def _normalize_resilience(resilience: dict | None, profile: dict) -> dict:
    defaults = profile["resilienceDefaults"]
    given = dict(resilience or {})
    missing = dict(defaults["actionOnExtendedConfigurationObjectsMissing"])
    missing.update(given.get("actionOnExtendedConfigurationObjectsMissing") or {})
    for val in missing.values():
        _validate_enum(val, "ActionOnExtensionCheckFailure", profile)
    return {
        "actionOnConfigurationObjectMissing": _validate_enum(
            given.get("actionOnConfigurationObjectMissing",
                      defaults["actionOnConfigurationObjectMissing"]),
            "ActionOnExtensionCheckFailure", profile),
        "actionOnConfigurationExtensionChangeError": _validate_enum(
            given.get("actionOnConfigurationExtensionChangeError",
                      defaults["actionOnConfigurationExtensionChangeError"]),
            "ActionOnExtensionCheckFailure", profile),
        "defaultExtensionPropertyCheckAction": _validate_enum(
            given.get("defaultExtensionPropertyCheckAction",
                      defaults["defaultExtensionPropertyCheckAction"]),
            "ActionOnExtensionCheckFailure", profile),
        "typeReductionByConfigurationExtensionMode": _validate_enum(
            given.get("typeReductionByConfigurationExtensionMode",
                      defaults["typeReductionByConfigurationExtensionMode"]),
            "TypeReductionMode", profile),
        "actionOnExtendedConfigurationObjectsMissing": missing,
    }


def _read_uuid(path: Path, tag: str, child_name: str | None = None) -> str:
    root = ET.fromstring(path.read_text(encoding="utf-8-sig"))
    for element in root.iter():
        local = element.tag.split("}", 1)[-1]
        if local != tag or "uuid" not in element.attrib:
            continue
        if child_name is None:
            return element.attrib["uuid"]
        name_node = element.find("./{*}Properties/{*}Name")
        if name_node is not None and name_node.text == child_name:
            return element.attrib["uuid"]
    raise GenerateError("не найден uuid %s (%s) в %s" % (tag, child_name, path))


def _resolve_base_uuid(kind: str, name: str, base_dir: Path | None,
                       child_kind: str | None = None,
                       child_name: str | None = None) -> str:
    if base_dir is None:
        if child_kind and child_name:
            return det_uuid("%s.%s" % (kind, child_kind),
                            "%s.%s" % (name, child_name), "child")
        return det_uuid(kind, name)
    collection = generate.collection_of(kind)
    if child_kind == "Form" and child_name:
        path = base_dir / collection / name / "Forms" / ("%s.xml" % child_name)
        return _read_uuid(path, "Form")
    path = base_dir / collection / ("%s.xml" % name)
    if child_kind and child_name:
        return _read_uuid(path, child_kind, child_name)
    return _read_uuid(path, kind)


def _render_adopted_child(kind: str, name: str, spec: dict, ext_name: str,
                          base_dir: Path | None, res: dict,
                          has_resilience: bool, profile: dict, tpl) -> str:
    ckind, cname = spec["childKind"], spec["name"]
    defaults = profile["adoptedDefaults"]
    gtypes = []
    if ckind == "TabularSection":
        info = generate.descriptors().get(kind) or {}
        prefixes = info.get("tabularSectionPrefixes")
        ts_pref, row_pref = (
            prefixes if prefixes and len(prefixes) == 2
            else (kind + "TabularSection", kind + "TabularSectionRow"))
        for cat, pref in (("TabularSection", ts_pref),
                          ("TabularSectionRow", row_pref)):
            gtypes.append({
                "name": "%s.%s.%s" % (pref, name, cname),
                "category": cat,
                "typeId": det_uuid("Extension.%sType" % cat,
                                   "%s.%s.%s" % (ext_name, name, cname)),
                "valueId": det_uuid("Extension.%sVal" % cat,
                                    "%s.%s.%s" % (ext_name, name, cname)),
            })
    data = {
        "childKind": ckind,
        "uuid": det_uuid("Extension.%s.%s" % (kind, ckind),
                         "%s.%s.%s" % (ext_name, name, cname)),
        "hasGeneratedTypes": bool(gtypes),
        "emptyInternalInfo": not gtypes,
        "generatedTypes": gtypes,
        "objectBelonging": "Adopted",
        "name": cname,
        "extendedConfigurationObject": _resolve_base_uuid(
            kind, name, base_dir, ckind, cname),
        "hasResilience": has_resilience,
        "actionOnConfigurationObjectMissing": res["actionOnConfigurationObjectMissing"],
        "hasType": "stringLength" in spec,
        "typeName": defaults["childStringType"],
        "allowedLength": defaults["childAllowedLength"],
        "stringLength": spec.get("stringLength", "10"),
        "emptyChildObjects": ckind == "TabularSection",
    }
    return tpl.render("AdoptedChild_template.xml", {"adoptedChild": data})


def _render_adopted_enum_value(kind: str, name: str, enum_value_name: str,
                               ext_name: str, base_dir: Path | None,
                               res: dict, has_resilience: bool,
                               profile: dict, tpl) -> str:
    ev_uuid = _resolve_base_uuid(kind, name, base_dir,
                                 "EnumValue", enum_value_name)
    data = {
        "uuid": det_uuid("Extension.EnumValue",
                         "%s.%s.%s" % (ext_name, name, enum_value_name)),
        "name": enum_value_name,
        "objectBelonging": "Adopted",
        "extendedConfigurationObject": ev_uuid,
        "hasInternalInfo": "EnumValue" in profile["adoptedDefaults"]["emptyInternalInfo"],
        "hasResilience": has_resilience,
        "actionOnConfigurationObjectMissing": res["actionOnConfigurationObjectMissing"],
    }
    return tpl.render("AdoptedEnumValue_template.xml", {"adoptedEnumValue": data})


def _render_predefined(kind: str, name: str, ext_name: str, xml_version: str,
                       spec: dict, profile: dict, tpl) -> tuple[str, str]:
    rel = "%s/%s/Ext/Predefined.xml" % (generate.collection_of(kind), name)
    items = []
    for item in spec["items"]:
        _validate_enum(item.get("extensionState", ""),
                       "PredefinedItemExtensionState", profile)
        items.append({
            "id": det_uuid("Extension.Predefined",
                           "%s.%s.%s" % (ext_name, name, item["name"])),
            **item,
        })
    body = tpl.render("AdoptedPredefined_template.xml", {
        "predef": {
            "xsiType": spec["xsiType"],
            "xmlVersion": xml_version,
            "items": items,
        }
    })
    return rel, body


def _render_own_children(kind: str, name: str, prefix: str, own_cfg: dict,
                         profile: dict, xml_version: str, model,
                         by_kind: dict[str, list[str]]) -> None:
    specs = (
        ("attributeSuffix", "Attribute", None),
        ("tabularSectionSuffix", "TabularSection", None),
        ("commandSuffix", "Command", profile["adoptedDefaults"]["commandGroup"]),
    )
    for key, ckind, group in specs:
        suffix = own_cfg.get(key)
        if not suffix:
            continue
        data = child_mod.child_data(ckind, prefix + suffix, kind, name)
        data["synonym"] = []
        if group is not None:
            data["group"] = group
        rendered = generate.render_child(kind, ckind, data, xml_version,
                                         model=model)
        by_kind.setdefault(ckind, []).append(rendered)


def _render_adopted_children(kind: str, name: str, prefix: str,
                             ext_name: str, profile: dict,
                             xml_version: str, base_dir: Path | None,
                             res: dict, has_resilience: bool,
                             enum_value_name: str, form_name: str,
                             include_form: bool, model,
                             *, adopted_children: list[dict] | None = None,
                             form_call_type: str | None = None,
                             predefined: dict | None = None,
                             include_own_children: bool = True) -> tuple[str, list]:
    tpl = template_set(paths.TEMPLATES)
    by_kind: dict[str, list[str]] = {}
    extra_files: list[tuple[str, str]] = []
    own_cfg = ((profile.get("ownChildren") or {}).get(kind) or {}
               if include_own_children else {})
    if kind == "Enum":
        by_kind.setdefault("EnumValue", []).append(_render_adopted_enum_value(
            kind, name, enum_value_name, ext_name, base_dir, res,
            has_resilience, profile, tpl))
    for cspec in adopted_children or ():
        by_kind.setdefault(cspec["childKind"], []).append(_render_adopted_child(
            kind, name, cspec, ext_name, base_dir, res, has_resilience,
            profile, tpl))
    _render_own_children(kind, name, prefix, own_cfg, profile, xml_version,
                         model, by_kind)
    if kind == "Catalog" and include_form:
        by_kind.setdefault("Form", []).append("<Form>%s</Form>" % form_name)
        extra_files.extend(_build_adopted_form(
            kind, name, form_name, prefix, ext_name, profile,
            xml_version, base_dir, res, has_resilience,
            call_type=form_call_type))
    if predefined:
        extra_files.append(_render_predefined(
            kind, name, ext_name, xml_version, predefined, profile, tpl))
    ordered: list[str] = []
    for ckind in CHILD_ORDER:
        ordered.extend(by_kind.pop(ckind, ()))
    for remaining in by_kind.values():
        ordered.extend(remaining)
    return "\n".join(block.strip() for block in ordered), extra_files


def _build_adopted_form(kind: str, name: str, form_name: str, prefix: str,
                        ext_name: str, profile: dict, xml_version: str,
                        base_dir: Path | None, res: dict,
                        has_resilience: bool,
                        *, call_type: str | None = None) -> list[tuple[str, str]]:
    tpl = template_set(paths.TEMPLATES)
    adopted_defaults = profile["adoptedDefaults"]
    base_form_uuid = _resolve_base_uuid(kind, name, base_dir, "Form", form_name)
    collection = generate.collection_of(kind)
    meta_rel = "%s/%s/Forms/%s.xml" % (collection, name, form_name)
    body_rel = "%s/%s/Forms/%s/Ext/Form.xml" % (collection, name, form_name)
    form_data = {
        "xmlVersion": xml_version,
        "uuid": det_uuid("Extension.Form", "%s.%s.%s" % (ext_name, name, form_name)),
        "name": form_name,
        "objectBelonging": "Adopted",
        "extendedConfigurationObject": base_form_uuid,
        "propertyState": {"property": "Form", "state": "Extended"},
        "hasResilience": has_resilience,
        "actionOnConfigurationObjectMissing": res["actionOnConfigurationObjectMissing"],
        "actionOnConfigurationExtensionChangeError": res["actionOnConfigurationExtensionChangeError"],
        "formType": adopted_defaults["formType"],
    }
    bf = adopted_defaults["baseForm"]
    form_events, element_events = [], []
    control_base = bf["addedControlName"]
    if call_type is not None:
        _validate_enum(call_type, "HandlerCallType", profile)
        control_base = bf["inputControlName"]
        ev_cfg = profile["matrixFormEvents"]
        form_events = [
            {"name": e["name"], "callType": call_type,
             "handler": prefix + e["handlerSuffix"]}
            for e in ev_cfg["form"]
        ]
        element_events = [
            {"name": e["name"], "callType": call_type,
             "handler": prefix + e["handlerSuffix"]}
            for e in ev_cfg["element"]
        ]
    control_name = prefix + control_base
    body_data = {
        "xmlVersion": xml_version,
        "commandBarName": bf["commandBarName"],
        "hasFormEvents": bool(form_events),
        "formEvents": form_events,
        "hasElementEvents": bool(element_events),
        "noElementEvents": not element_events,
        "elementEvents": element_events,
        "controlName": control_name,
        "controlId": bf["addedControlId"],
        "contextMenuName": control_name + bf["contextMenuSuffix"],
        "contextMenuId": bf["contextMenuId"],
        "tooltipName": control_name + bf["tooltipSuffix"],
        "tooltipId": bf["tooltipId"],
    }
    return [
        (meta_rel, tpl.render("AdoptedForm_template.xml", {"adoptedForm": form_data})),
        (body_rel, tpl.render("ExtensionFormBody_template.xml", {"extForm": body_data})),
    ]


def _build_root_config_data(ctx: dict, declarations: str) -> dict:
    profile = ctx["profile"]
    res = ctx["res"]
    name = ctx["name"]
    return {
        "xmlVersion": ctx["xml_version"],
        "uuid": det_uuid("Extension", name),
        "containedObjects": [
            {"classId": cid,
             "objectId": det_uuid("Extension.ContainedObject",
                                  "%s/%d" % (name, idx))}
            for idx, cid in enumerate(profile["rootClassIds"])
        ],
        "objectBelonging": profile["rootObjectBelonging"],
        "name": name,
        "synonym": [],
        "comment": "",
        "purpose": ctx["purpose"],
        "hasResilience": ctx["has_resilience"],
        "actionOnConfigurationObjectMissing": res["actionOnConfigurationObjectMissing"],
        "keepMappingByIds": "true" if ctx["keep_mapping_by_ids"] else "false",
        "defaultExtensionPropertyCheckAction": res["defaultExtensionPropertyCheckAction"],
        "typeReductionByConfigurationExtensionMode": res["typeReductionByConfigurationExtensionMode"],
        "missingActions": res["actionOnExtendedConfigurationObjectsMissing"],
        "namePrefix": ctx["prefix"],
        "compatibilityMode": ctx["compatibility_mode"],
        "defaultRunMode": ctx.get("default_run_mode"),
        "scriptVariant": profile["adoptedDefaults"]["scriptVariant"],
        "defaultRoles": ["Role.%s" % ctx["default_role"]],
        "hasCaption": ctx["has_caption"],
        "childObjects": declarations,
    }


def _collect_property_overrides(kind: str, ctx: dict) -> tuple[list[dict], list[dict]]:
    profile = ctx["profile"]
    defaults = profile["adoptedDefaults"]
    prop_states_map = defaults["propertyStates"]
    omitted_states = set(defaults.get("omittedPropertyStates") or ())
    state_enum = "PropertyState222" if ctx["has_resilience"] else "PropertyState"
    pstates = ([{"property": prop_states_map[kind], "state": "Extended"}]
               if kind in prop_states_map else [])
    overrides = []
    for item in (ctx["property_overrides"] or {}).get(kind) or ():
        overrides.append({"tag": item["property"], "value": item["value"]})
        state = item.get("state")
        if state:
            _validate_enum(state, state_enum, profile)
            if state not in omitted_states:
                pstates.append({"property": item["property"], "state": state})
    if (ctx["predefined_items"] or {}).get(kind):
        pstates.append({"property": "Predefined", "state": "Extended"})
    return pstates, overrides


def _render_adopted_object(kind: str, obj_name: str,
                           ctx: dict, tpl) -> tuple[str, list[tuple[str, str]]]:
    profile = ctx["profile"]
    defaults = profile["adoptedDefaults"]
    res = ctx["res"]
    children_xml, extra_files = _render_adopted_children(
        kind, obj_name, ctx["prefix"], ctx["name"], profile,
        ctx["xml_version"], ctx["base_path"], res, ctx["has_resilience"],
        profile["defaultEnumValueName"], profile["defaultFormName"],
        ctx["include_form"], ctx["model"],
        adopted_children=(ctx["adopted_children"] or {}).get(kind),
        form_call_type=ctx["form_call_type"],
        predefined=(ctx["predefined_items"] or {}).get(kind),
        include_own_children=ctx["include_own_children"])
    gtypes = generate.generated_types(kind, obj_name, model=ctx["model"])
    pstates, overrides = _collect_property_overrides(kind, ctx)
    this_node = (det_uuid("Extension.ThisNode", "%s.%s" % (ctx["name"], obj_name))
                 if kind in (defaults.get("thisNodeKinds") or ()) else "")
    has_ii_content = bool(gtypes or pstates or this_node)
    adopted_data = {
        "xmlVersion": ctx["xml_version"],
        "kind": kind,
        "uuid": det_uuid("Extension.%s" % kind, "%s.%s" % (ctx["name"], obj_name)),
        "hasInternalInfoContent": has_ii_content,
        "emptyInternalInfo": not has_ii_content and kind in defaults["emptyInternalInfo"],
        "thisNode": this_node,
        "generatedTypes": gtypes,
        "propertyStates": pstates,
        "objectBelonging": "Adopted",
        "name": obj_name,
        "extendedConfigurationObject": _resolve_base_uuid(
            kind, obj_name, ctx["base_path"]),
        "hasResilience": ctx["has_resilience"],
        "actionOnConfigurationObjectMissing": res["actionOnConfigurationObjectMissing"],
        "isCommonModule": kind == "CommonModule",
        "module": defaults["commonModule"],
        "templateType": defaults["templateType"] if kind == "CommonTemplate" else "",
        "hasChangeError": (ctx["has_resilience"]
                           and kind in (defaults.get("changeErrorKinds") or ())),
        "actionOnConfigurationExtensionChangeError": res["actionOnConfigurationExtensionChangeError"],
        "isSubsystem": kind == "Subsystem",
        "propertyOverrides": overrides,
        "isDocument": kind == "Document",
        "hasChildObjects": bool(children_xml),
        "emptyChildObjects": (not children_xml
                              and kind in (defaults.get("childObjectsKinds") or ())),
        "childObjects": children_xml,
    }
    body = tpl.render("AdoptedObject_template.xml", {"adopted": adopted_data})
    return body, extra_files


def _write_extension_files(root: Path, ctx: dict,
                           adopted_items: list[tuple[str, str]],
                           own_items: list[tuple[str, str]]) -> list[Path]:
    xml_version, model = ctx["xml_version"], ctx["model"]
    default_role = ctx["default_role"]
    child_decls = [("Role", default_role), *adopted_items, *own_items]
    written: list[Path] = []
    tpl = template_set(paths.TEMPLATES)
    role_uuid = det_uuid("Extension.Role", "%s.%s" % (ctx["name"], default_role))
    with versioning.use(xml_version):
        declarations = generate._declarations(child_decls, xml_version, model)
        ext_data = _build_root_config_data(ctx, declarations)
        written.append(textio.write_xml(
            root / "Configuration.xml",
            tpl.render("ExtensionConfiguration_template.xml", {"extension": ext_data})))
        written.append(textio.write_xml(
            root / "Roles" / ("%s.xml" % default_role),
            generate.render_object("Role", default_role, uuid=role_uuid,
                                   synonym=[], xml_version=xml_version, model=model)))
        for kind, obj_name in adopted_items:
            body, extra_files = _render_adopted_object(kind, obj_name, ctx, tpl)
            out_path = root / generate.collection_of(kind) / ("%s.xml" % obj_name)
            written.append(textio.write_xml(out_path, body))
            for rel, extra_body in extra_files:
                written.append(textio.write_xml(root / rel, extra_body))
        for kind, obj_name in own_items:
            out_path = root / generate.collection_of(kind) / ("%s.xml" % obj_name)
            written.append(textio.write_xml(
                out_path,
                generate.render_object(kind, obj_name, synonym=[],
                                       xml_version=xml_version, model=model)))
    return written


def build_extension(dst, *, name: str = "ТестРасширение",
                    prefix: str = "Расш_",
                    purpose: str = "Customization",
                    base_dir: Path | str | None = None,
                    base_objects: list[tuple[str, str]] | None = None,
                    xml_version: str = "2.20",
                    compatibility_mode: str | None = None,
                    keep_mapping_by_ids: bool = True,
                    resilience: dict | None = None,
                    include_own: bool = True,
                    include_own_children: bool = True,
                    include_form: bool = True,
                    property_overrides: dict[str, list[dict]] | None = None,
                    adopted_children: dict[str, list[dict]] | None = None,
                    predefined_items: dict[str, dict] | None = None,
                    form_call_type: str | None = None,
                    default_run_mode: str | None = None,
                    model=None) -> list[Path]:
    """Собрать дерево выгрузки расширения конфигурации (CFE)."""
    profile = load_profile()
    if purpose not in profile["purposes"]:
        raise GenerateError(
            "недопустимое назначение расширения %r (допустимо: %s)"
            % (purpose, ", ".join(profile["purposes"])))
    if compatibility_mode is None:
        _, compatibility_mode = version_data.compatibility(xml_version)
    ctx = {
        "profile": profile, "name": name, "prefix": prefix, "purpose": purpose,
        "base_path": Path(base_dir) if base_dir else None,
        "xml_version": xml_version, "compatibility_mode": compatibility_mode,
        "default_run_mode": default_run_mode,
        "keep_mapping_by_ids": keep_mapping_by_ids,
        "res": _normalize_resilience(resilience, profile),
        "has_resilience": versioning.at_least(xml_version, profile["resilienceSince"]),
        "has_caption": versioning.at_least(xml_version, profile["captionSince"]),
        "default_role": profile["defaultRoleName"],
        "include_own_children": include_own_children,
        "include_form": include_form, "property_overrides": property_overrides,
        "adopted_children": adopted_children, "predefined_items": predefined_items,
        "form_call_type": form_call_type, "model": model,
    }
    adopted_items = (list(base_objects) if base_objects is not None
                     else [(item["kind"], item["name"])
                           for item in profile["baseObjects"]])
    own_items = ([(item["kind"], prefix + item["suffix"])
                  for item in profile["ownObjects"]]
                 if include_own else [])
    return _write_extension_files(Path(dst), ctx, adopted_items, own_items)


def _record_matrix_variant(written: list[Path], manifest: dict,
                           variant_id: str, files: list[Path], **meta) -> None:
    written.extend(files)
    manifest["variants"].append({"id": variant_id, **meta, "files": len(files)})


def _build_matrix_property_states(root: Path, common: dict, xml_version: str,
                                  profile: dict, written: list[Path],
                                  manifest: dict) -> None:
    for state in _matrix_property_states(xml_version, profile):
        vdir = root / ("property_state_%s" % state)
        overrides = {"Catalog": [
            {"property": "CodeLength", "value": "15", "state": state},
            {"property": "DescriptionLength", "value": "50", "state": state},
        ]}
        vfiles = build_extension(
            vdir, **common, base_objects=[("Catalog", "БазCatalog")],
            include_form=False, property_overrides=overrides)
        _record_matrix_variant(written, manifest, vdir.name, vfiles,
                               propertyState=state)


def _build_matrix_form_events(root: Path, common: dict, profile: dict,
                              written: list[Path], manifest: dict) -> None:
    for ct in profile["enums"]["HandlerCallType"]:
        vdir = root / ("form_events_%s" % ct)
        vfiles = build_extension(
            vdir, **common, base_objects=[("Catalog", "БазCatalog")],
            include_form=True, form_call_type=ct)
        _record_matrix_variant(written, manifest, vdir.name, vfiles, callType=ct)


def _build_matrix_resilience(root: Path, common: dict, xml_version: str,
                             profile: dict, written: list[Path],
                             manifest: dict) -> None:
    if not versioning.at_least(xml_version, profile["resilienceSince"]):
        return
    base_objs = [("CommonForm", "БазCommonForm"),
                 ("CommonTemplate", "БазCommonTemplate")]
    for rspec in profile["resilienceVariants"]:
        vdir = root / rspec["id"]
        vfiles = build_extension(
            vdir, **common, base_objects=base_objs,
            include_form=False, resilience=rspec)
        _record_matrix_variant(written, manifest, rspec["id"], vfiles)


def build_extension_matrix(dst, *, name: str = "ТестМатрица",
                           prefix: str = "ТР_",
                           purpose: str = "Customization",
                           base_dir: Path | str | None = None,
                           xml_version: str = "2.22",
                           compatibility_mode: str | None = None,
                           keep_mapping_by_ids: bool = True,
                           model=None) -> list[Path]:
    """Собрать полную матрицу расширений: все виды, PropertyState, события, 8.5.4."""
    profile = load_profile()
    root = Path(dst)
    paths.require_empty_output(root)
    kinds = matrix_kinds(xml_version)
    all_objects = [(k, "Баз%s" % k) for k in kinds]
    common = {
        "name": name, "prefix": prefix, "purpose": purpose,
        "base_dir": base_dir, "xml_version": xml_version,
        "compatibility_mode": compatibility_mode,
        "keep_mapping_by_ids": keep_mapping_by_ids,
        "include_own": False, "include_own_children": False, "model": model,
    }
    written: list[Path] = []
    manifest: dict = {"xml_version": xml_version, "kinds": kinds, "variants": []}
    files = build_extension(
        root / "all_kinds", **common, base_objects=all_objects,
        include_form=True,
        property_overrides=profile["matrixPropertyOverrides"],
        adopted_children=profile["matrixAdoptedChildren"],
        predefined_items=profile["matrixPredefined"],
        form_call_type="Before")
    _record_matrix_variant(written, manifest, "all_kinds", files)
    _build_matrix_property_states(root, common, xml_version, profile,
                                  written, manifest)
    _build_matrix_form_events(root, common, profile, written, manifest)
    _build_matrix_resilience(root, common, xml_version, profile,
                             written, manifest)
    by_digest = {}
    for variant in manifest["variants"]:
        checksum = digest.tree_digest(root / variant["id"], exclude=())
        if checksum in by_digest:
            variant["equivalent_to"] = by_digest[checksum]
        else:
            by_digest[checksum] = variant["id"]
    manifest["unique_variants"] = len(by_digest)
    manifest_path = root / "matrix_manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    written.append(manifest_path)
    return written
