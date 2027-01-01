"""Одна конфигурация: все виды, варианты, формы и служебные объекты.

Команда собирает дерево выгрузки, которое можно загрузить целиком:

* матрица метаданных (`generate.matrix`) со всеми слоями;
* варианты элементов форм (`cases.form_fields`);
* служебные объекты (`cases.helpers`) для ссылок и регистраторов;
* `Configuration.xml`, язык и манифест.

Это `combine`-аналог `gen_matrix_all` старого проекта, но с формами.
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Literal

from .. import (children, defaults, form_model, generate, languages, paths,
                textio, values, versioning)
from ..cases import form_fields, helpers, variants
from ..model import xdto
from ..render import template_set

EDS = generate.EDS_SUBKINDS


def _write(path: Path, text: str) -> Path:
    return textio.write_body(path, text)


def _configuration(root: Path, objects, model=None,
                   xml_version: str = "2.20") -> None:
    from ..model import versions

    active = languages.current()
    lang_decls = [("Language", languages.info(code)["name"])
                  for code in active]
    default_lang = languages.info(active[0])["name"]
    declarations = generate._declarations(
        [*lang_decls, *objects], xml_version, model)
    compatibility, extension = versions.compatibility(xml_version)
    data = defaults.configuration(
        name="Матрица", child_objects=declarations,
        compatibility_mode=compatibility,
        extension_compatibility_mode=extension,
        default_language=("Language." + default_lang
                          if not languages.is_default(active) else None),
        model=model)
    data["hasExtensionProperties"] = False
    text = generate.filter_model(generate.apply_xml_version(
        template_set(paths.TEMPLATES).render(
            "Configuration_template.xml", {"configuration": data}),
        xml_version), model, kind="Configuration")
    _write(root / "Configuration.xml", text)
    generate.write_languages(root, xml_version, model=model, codes=active)


def _keep_unique_uuids(pending):
    """После исключений оставляем UUID по владельцу только у повторов."""
    counts = Counter(uid for _, spec, _ in pending for uid in spec.get("child_uuids", ()))
    for kind, spec, text in pending:
        for original, scoped in spec.get("child_uuids", {}).items():
            if counts[original] == 1:
                text = text.replace('uuid="%s"' % scoped, 'uuid="%s"' % original)
        yield kind, spec, text


def build(dst, *, version: str | None = None,
          xml_version: str = "2.20", limit: int | None = None,
          with_forms: bool = True, form_limit: int | None | Literal["auto"] = "auto",
          include_default: bool = False,
          form_parent: str = "Catalog", kinds=None,
          bodies: bool = False, model=None,
          source: str = "platform", edt_dir=None, langs=None,
          platform_cases: bool = False) -> dict:
    if form_limit == "auto":
        form_limit = None if values.all_values() else 2
    if model is None:
        model = xdto.XDToModel.from_source(
            version, source=source, edt_dir=edt_dir)
    rules = (variants.platform_rules(model, version) if platform_cases
             else variants.load_rules())
    root = Path(dst)
    objects = []
    helper_objects = []
    entries = []
    excluded = []
    metadata = 0
    extras = 0
    if kinds and "all" not in kinds:
        listed = [name for name in kinds if name != "all"]
    else:
        listed = generate._child_order(xml_version, model)
    available = set(generate._child_order(xml_version, model))
    selected = []
    for kind in listed:
        if kind not in available:
            excluded.append({"kind": kind, "property": None,
                             "reason": "нет в ConfigurationChildObjects"})
        elif kind not in EDS and generate.has_template(kind):
            selected.append(kind)
        elif kind not in EDS:
            excluded.append({"kind": kind, "property": None,
                             "reason": "нет шаблона вида"})
    excluded_helper_kinds = set()
    blocked_helper_refs = set()
    generated_texts = []
    with versioning.use(xml_version), versioning.use_model(model), \
            languages.use(langs if langs is not None else languages.current()):
        needs_form_model = with_forms or bodies
        if needs_form_model:
            form_model.require_complete()
        excluded_helper_kinds = helpers.excluded_kinds(selected)
        blocked_helper_refs = helpers.references_of_kinds(
            excluded_helper_kinds)
        pending = []
        for kind in selected:
            for spec, text in generate.matrix(
                    model, kind, kind + "_Base", rules=rules, limit=limit,
                    bodies=bodies, xml_version=xml_version,
                    config_name="Матрица"):
                if platform_cases and spec.get("eds_target"):
                    from ..cases import eds

                    refusal = eds.refusal(spec, version)
                    if refusal:
                        excluded.append(refusal)
                        continue
                blocked = next((ref for ref in sorted(blocked_helper_refs)
                                if ref in text), None)
                if blocked:
                    excluded.append({
                        "kind": kind, "name": spec["name"],
                        "property": spec.get("property"),
                        "reason": "ссылка на исключённый helper: %s" % blocked,
                    })
                    continue
                pending.append((kind, spec, text))
                if generate.spec_writes_form_or_body(spec):
                    needs_form_model = True
        helper_specs = None
        if not needs_form_model:
            only = None
            if (versioning.key(versioning.current())[:2] == (2, 5)
                    and "ExternalDataSource" in selected):
                only = helpers.referenced_names(
                    [text for _, _, text in pending])
            preview = helpers.specs(
                [spec for _, spec, _ in pending],
                excluded=excluded_helper_kinds, only=only)
            for spec in preview:
                if generate.object_writes_bodies(
                        model, spec["kind"],
                        external=spec["kind"] != "CommonForm",
                        children=helpers.children(spec)):
                    needs_form_model = True
                    break
            if not needs_form_model:
                helper_specs = preview
        if needs_form_model and not (with_forms or bodies):
            form_model.require_complete()
        for kind, spec, text in (_keep_unique_uuids(pending) if platform_cases else pending):
            path = root / generate.collection_of(kind) / (spec["name"] + ".xml")
            if platform_cases and (spec.get("property") or "").endswith(
                    ".BinaryDataStorageLocationUse"):
                # Сохранить явное Use до того, как платформа опустит умолчание.
                textio.write_binary(path, textio.encode_xml(text))
            else:
                _write(path, text)
            generated_texts.append(text)
            objects.append((kind, spec["name"]))
            # Спецификация нужна помощникам: по overrides видно WriteMode.
            helper_objects.append(spec)
            if spec.get("property"):
                entries.append({"kind": kind, "name": spec["name"],
                                "property": spec["property"],
                                "value": spec.get("synonym", {}).get(
                                    "value")})
            metadata += 1
            for relative, body in (spec.get("extra_files") or {}).items():
                target = root / generate.collection_of(kind) \
                    / spec["name"] / relative
                if isinstance(body, bytes):
                    textio.write_binary(target, body)
                else:
                    _write(target, body)
                extras += 1

        form_count = 0
        if with_forms:
            for owner, case in form_fields.owned_specs(
                    form_parent, form_limit, include_default):
                parent = "%s_%s" % (owner,
                                    case["uuid"].replace("-", "")[:32])
                form_name = "Форма1"
                text = generate.render_object(
                    owner, parent,
                    children={"forms": [{"name": form_name}]})
                _write(root / generate.collection_of(owner)
                       / (parent + ".xml"), text)
                generated_texts.append(text)
                data = children.child_data("Form", form_name, owner,
                                           parent)
                form_text = generate.render_child(owner, "Form", data)
                _write(root / generate.collection_of(owner) / parent
                       / "Forms" / (form_name + ".xml"), form_text)
                generated_texts.append(form_text)
                body_text = form_fields.render(owner, parent, case)
                _write(root / generate.collection_of(owner) / parent
                       / "Forms" / form_name / "Ext" / "Form.xml", body_text)
                generated_texts.append(body_text)
                objects.append((owner, parent))
                helper_objects.append({"kind": owner, "name": parent})
                form_count += 1

        only = None
        if (versioning.key(versioning.current())[:2] == (2, 5)
                and "ExternalDataSource" in selected):
            only = helpers.referenced_names(generated_texts)
        if helper_specs is None:
            helper_specs = helpers.specs(
                helper_objects, excluded=excluded_helper_kinds,
                only=only)
        for spec in helper_specs:
            children_data = helpers.children(spec)
            external = spec["kind"] != "CommonForm"
            if external and not generate.object_writes_bodies(
                    model, spec["kind"], external=True,
                    children=children_data):
                external = False
            generate.build_object(
                spec["kind"], spec["name"], root, model=model,
                synonym=languages.items(spec.get("marker") or spec["name"]),
                children=children_data,
                modules=spec.get("modules", False), help=False,
                external=external, indexes=False,
                xml_version=xml_version, config_name="Матрица")
            objects.append((spec["kind"], spec["name"]))

        _configuration(root, objects, model=model, xml_version=xml_version)
    document = {
        "schema_version": 1,
        "objects": len(objects),
        "metadata": metadata,
        "variants": len(entries),
        "forms": form_count,
        "helpers": len(helper_specs),
        "entries": entries,
        "extra_files": extras,
        "version": version or "latest",
        "xml": xml_version,
        "excluded": excluded,
        "form_limit": form_limit,
        "kinds": selected,
        "form_model_fallback": getattr(model, "form_model_error", None),
        "form_model_state": getattr(model, "form_model_state", None),
    }
    (root / "_manifest.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return document


def combine(args) -> int:
    source = (getattr(args, "xdto_source", None)
              or os.environ.get("XGEN_XDTO_SOURCE", "platform"))
    edt_dir = getattr(args, "edt_dir", None)
    if edt_dir is None and os.environ.get("XGEN_EDT_DIR"):
        edt_dir = Path(os.environ["XGEN_EDT_DIR"])
    try:
        document = build(args.dst or Path("out/combine"),
                         version=args.version, xml_version=args.xml_version,
                         limit=args.limit,
                         with_forms=not args.no_forms,
                         form_limit=getattr(args, "form_limit", "auto"),
                         include_default=getattr(args, "include_default", False),
                         kinds=args.kinds, bodies=args.bodies,
                         source=source, edt_dir=edt_dir,
                         langs=getattr(args, "languages", None))
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("конфигурация не собралась: %s" % error, file=sys.stderr)
        return 2
    print("объектов: %d (метаданные %d, формы %d, служебные %d), файлов тел: %d"
          % (document["objects"], document["metadata"], document["forms"],
             document["helpers"], document["extra_files"]))
    print("манифест: %s" % (Path(args.dst or "out/combine")
                            / "_manifest.json"))
    if getattr(args, "verify", False):
        from . import verify_set

        return verify_set.run(args, args.dst or Path("out/combine"),
                              collection=None)
    return 0
