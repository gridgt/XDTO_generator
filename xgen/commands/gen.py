"""CLI-команды сборки: объект, матрица, дерево, пара, дети, форма."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from .. import generate, languages, paths, textio, values, versioning
from ..cases import children
from ..errors import XgenError
from ..model import platform, xdto
from ..bodies import forms
from . import verify_set


def element_spec(text: str) -> dict:
    """`Kind:Name[:DataPath]` -> спецификация элемента формы."""
    parts = text.split(":")
    if len(parts) < 2:
        raise ValueError("элемент задаётся как Kind:Name[:DataPath]")
    spec = {"kind": parts[0], "name": parts[1]}
    if len(parts) > 2:
        spec["dataPath"] = parts[2]
    return spec


def _model(args):
    source = getattr(args, "xdto_source", None) or os.environ.get(
        "XGEN_XDTO_SOURCE", "platform")
    edt_dir = getattr(args, "edt_dir", None)
    if edt_dir is None and os.environ.get("XGEN_EDT_DIR"):
        edt_dir = Path(os.environ["XGEN_EDT_DIR"])
    version = getattr(args, "version", None)
    binary = Path(args.bin) if getattr(args, "bin", None) else None
    if source == "edt" and not version and binary is not None:
        version = binary.parent.name
    return xdto.XDToModel.from_source(
        version, source=source, edt_dir=edt_dir, binary=binary)


def _write_tree(dst, collection, specs) -> int:
    from .. import identity

    written = 0
    for spec, text in specs:
        name = spec.get("name") or identity.object_name(spec["kind"], spec["marker"])
        path = Path(dst) / collection / ("%s.xml" % name)
        path.parent.mkdir(parents=True, exist_ok=True)
        textio.write_xml(path, text)
        written += 1
    return written


def _matrix_configuration(args) -> int:
    from ..cases import configuration

    body = getattr(args, "body", None)
    try:
        document = configuration.build_matrix(
            args.dst, _model(args), version=args.version,
            xml_version=args.xml_version, limit=args.limit,
            compatibility=getattr(args, "compatibility", None),
            bodies=args.bodies, body=body,
            platform_cases=getattr(args, "platform_cases", False))
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("матрица конфигураций не собралась: %s" % error,
              file=sys.stderr)
        return 2
    print("Configuration: %d конфигураций -> %s"
          % (document["objects"], args.dst))
    if document.get("extensions"):
        print("Расширений для отдельной проверки: %d" % len(document["extensions"]))
    if getattr(args, "verify", False):
        from ..model import platform as discovery
        from ..verify import config_matrix

        ibcmd = (Path(args.ibcmd) if args.ibcmd
                 else discovery.ibcmd(args.version))
        designer = (Path(args.designer) if args.designer
                    else discovery.designer(args.version))
        work = (args.work or Path("scratch/verify/configs")
                / Path(args.dst).name)
        result = config_matrix.verify_matrix(
            ibcmd, designer, args.dst, work,
            property_name=getattr(args, "property", None),
            report_type=getattr(args, "verify_report_type", "Brief"))
        print("сравнение: изменено %d, равно %d, dropped %d, "
              "input_only %d, stored_external %d, не сравнимо %d, "
              "ошибок %d"
              % (result["changed"], result["equal"], result["dropped"],
                 result["input_only"], result["stored_external"],
                 result["ignored"], result["errors"]))
        if result["errors"] or result["ignored"]:
            return 2
    return 0


def matrix(args) -> int:
    """Одна конфигурация: все выбранные виды и их варианты."""
    from . import combine

    if args.kind == "Configuration":
        return _matrix_configuration(args)

    model = _model(args)
    kinds = generate.resolve_kinds(args.kind, model, args.xml_version)
    target = Path(args.dst)
    try:
        document = combine.build(
            target, version=args.version, xml_version=args.xml_version,
            limit=args.limit, with_forms=not args.no_forms,
            form_limit=getattr(args, "form_limit", "auto"),
            kinds=kinds, bodies=args.bodies,
            include_default=getattr(args, "include_default", False),
            model=model, platform_cases=getattr(args, "platform_cases", False))
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("матрица не собралась: %s" % error, file=sys.stderr)
        return 2
    print("%s: %d объектов (метаданные %d, тел %d) -> %s"
          % (args.kind or "all", document["objects"], document["metadata"],
             document["extra_files"], target))
    if getattr(args, "verify", False):
        return verify_set.run(args, target)
    return 0


def minimal_unchecked(args) -> int:
    """Один голый объект на вид; проверка Конфигуратором с -NoCheck."""
    from .. import minimal
    from ..proof import manifest as evidence
    from ..verify import minimal as verify_minimal

    source = (getattr(args, "xdto_source", None)
              or os.environ.get("XGEN_XDTO_SOURCE", "platform"))
    if not args.version:
        if source == "edt":
            from ..model import versions

            profile = versions.by_xml(args.xml_version)
            args.version = (profile.get("platform")
                            or platform.version_for_xml(args.xml_version))
        else:
            args.version = platform.version_for_xml(args.xml_version)
    if not minimal.supports_no_check(args.version):
        print("режим minimal-unchecked работает с платформы >= %s "
              "(ключ Конфигуратора -NoCheck); выбрана %s"
              % (minimal.NO_CHECK_SINCE, args.version), file=sys.stderr)
        return 2
    try:
        model = _model(args)
        kinds = generate.resolve_kinds(args.kind, model, args.xml_version)
        target = Path(args.dst)
        document = minimal.build(
            target, kinds, model=model, version=args.version,
            xml_version=args.xml_version,
            name=args.config_name or "Конфигурация",
            compatibility=getattr(args, "compatibility", None))
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("минимальная конфигурация не собралась: %s" % error,
              file=sys.stderr)
        return 2
    print("минимально загружаемые без контроля: %d объектов -> %s"
          % (document["objects"], target))
    if not getattr(args, "verify", False):
        return 0
    designer = (Path(args.designer) if args.designer
                else platform.designer(args.version))
    work = verify_set._work(args, target)
    try:
        result = verify_minimal.verify(
            designer, target, work, set_name=target.name,
            platform_version=args.version, xml_version=args.xml_version)
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("набор не проверен: %s" % error, file=sys.stderr)
        print("рабочий каталог сохранён: %s" % work, file=sys.stderr)
        return 2
    evidence.write(target / "manifest.json", result)
    status = result["evidence"]["status"]
    print("проверка: %s, файлов %d, манифест %s"
          % (status, len(result.get("files", [])),
             target / "manifest.json"))
    if status != "platform_accepted":
        print("отказ платформы: %s"
              % (result["evidence"].get("refusal") or "без текста"),
              file=sys.stderr)
        print("рабочий каталог сохранён: %s" % work, file=sys.stderr)
        return 2
    from .. import workdir

    workdir.remove(work, protect=(target,),
                   keep=getattr(args, "keep_work", False),
                   label="рабочий каталог")
    return 0


def combine_mode(args) -> int:
    """Устаревшее имя `matrix --kind all`; остаётся алиасом."""
    from . import combine

    target = Path(args.dst)
    if target == Path("out/matrix"):
        target = Path("out/combine")
    if args.kind and not args.kinds:
        args.kinds = [args.kind]
    args.dst = target
    return combine.combine(args)


def configuration(args) -> int:
    from ..cases import helpers

    objects = []
    for item in args.object or []:
        kind, _, name = item.partition(":")
        if not kind or not name:
            print("нужно --object Kind:Name", file=sys.stderr)
            return 2
        objects.append((kind, name))
    helper_specs = [] if args.no_helpers else helpers.specs(objects)
    all_objects = objects + [(spec["kind"], spec["name"])
                             for spec in helper_specs]
    children = {(spec["kind"], spec["name"]): helpers.children(spec)
                for spec in helper_specs}
    options = {(spec["kind"], spec["name"]): {
        "modules": spec.get("modules", False), "help": False}
        for spec in helper_specs}
    if getattr(args, "bodies", False):
        for key in objects:
            options[key] = {"external": True,
                            "modules": not getattr(args, "no_modules", False),
                            "config_name": args.name or "Конфигурация"}
    synonyms = {(spec["kind"], spec["name"]):
                languages.items(spec.get("marker") or spec["name"])
                for spec in helper_specs}
    try:
        written = generate.build_configuration(
            args.dst or Path("out/config"), all_objects,
            name=args.name or "Конфигурация",
            version=args.version, xml_version=args.xml_version,
            model=_model(args),
            object_children=children,
            object_options=options, object_synonyms=synonyms)
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("конфигурация не собралась: %s" % error, file=sys.stderr)
        return 2
    print("конфигурация: %d файлов -> %s" % (len(written), args.dst or "out/config"))
    if getattr(args, "verify", False):
        return verify_set.run(args, args.dst or Path("out/config"),
                              collection=None)
    return 0


def build(args) -> int:
    try:
        written = generate.build_object(
            args.kind, args.name, args.dst or Path("out/build"),
            version=args.version, xml_version=args.xml_version,
            model=_model(args),
            external=args.bodies,
            modules=args.bodies and not args.no_modules,
            config_name=args.config_name)
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("сборка не удалась: %s" % error, file=sys.stderr)
        return 2
    print("%s.%s: %d файлов -> %s"
          % (args.kind, args.name, len(written), args.dst or "out/build"))
    return 0


def _attach_configuration_pair(target: Path, model, args, document) -> int:
    """Добавить корневой блок Configuration в общий `gen pair`."""
    from ..progress import stage
    from ..pair import configuration as pair_configuration

    body = getattr(args, "body", None)
    payload = ([body] if body is not None
               and pair_configuration.supports(model, body) else None)
    try:
        with stage("генерация Configuration"):
            config = pair_configuration.build(
                Path(target) / "Configuration", model,
                version=args.version, xml_version=args.xml_version,
                limit=args.limit, properties=payload,
                bodies=getattr(args, "bodies", False))
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("пара Configuration не собралась: %s" % error,
              file=sys.stderr)
        return 2
    document["configuration"] = {
        "path": "Configuration",
        "objects": config["objects"],
        "excluded": config["excluded"],
        "cases": config["cases"],
    }
    import json

    with stage("запись pairs.json"):
        (Path(target) / "pairs.json").write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    return 0


def _finish_ram(args, target, final_target, code: int) -> int:
    """Опубликовать RAM-результат только после успешной проверки."""
    if not getattr(args, "ram", False):
        return code
    from .. import ramdisk

    if code == 0:
        try:
            copied = ramdisk.publish(target, final_target)
        except Exception as error:  # noqa: BLE001 - не удалять staging
            print("RAM: публикация не удалась: %s; staging %s"
                  % (error, target), file=sys.stderr)
            code = 2
        else:
            print("RAM: опубликовано %s -> %s"
                  % (", ".join(copied), final_target), flush=True)
            ramdisk.cleanup_run(target, args.work)
    else:
        print("RAM: не опубликовано; staging %s, work %s"
              % (target, getattr(args, "work", "")), file=sys.stderr)
    ramdisk.cleanup_service()
    return code


def _pair_target(args) -> Path:
    target = Path(args.dst)
    if target == Path("out/matrix"):
        return Path("out/pair")
    return target


def _default_target(args, name: str) -> Path:
    """Развести генераторы, у которых общий default `--dst` с матрицей."""
    target = Path(args.dst)
    if target == Path("out/matrix"):
        return Path("out") / name
    return target


def pair(args) -> int:
    """Две конфигурации: все выбранные виды, по одной дельте на объект."""
    target = _pair_target(args)
    if getattr(args, "ram", False):
        return _pair_build(args, target)
    from .. import ramdisk

    lock = ramdisk.publish_lock(target)
    try:
        lock.__enter__()
    except ramdisk.RamDiskError as error:
        print("пара не собрана: %s" % error, file=sys.stderr)
        return 2
    try:
        return _pair_build(args, target)
    finally:
        lock.__exit__(None, None, None)


def _pair_build(args, target: Path) -> int:
    from ..pair import matrix as pair_matrix

    if args.property or args.left is not None or args.right is not None:
        print("для одного свойства используйте gen pair-case "
              "(--property/--left/--right)", file=sys.stderr)
        return 2
    # Без `--version` пара собирается и доказывается билдом того формата,
    # который выгружаем (2.20 → 8.3.27), а не самой свежей платформой:
    # re-export 8.5.1 даёт 2.21 и набор перестаёт совпадать.
    source = (getattr(args, "xdto_source", None)
              or os.environ.get("XGEN_XDTO_SOURCE", "platform"))
    if not args.version:
        if source == "edt":
            from ..model import versions

            profile = versions.by_xml(args.xml_version)
            args.version = (profile.get("platform")
                            or platform.version_for_xml(args.xml_version))
        else:
            args.version = platform.version_for_xml(args.xml_version)
    model = _model(args)
    kinds = generate.resolve_kinds(args.kind, model, args.xml_version)
    final_target = target
    ram_root = None
    if getattr(args, "ram", False):
        from .. import ramdisk

        ram_root = ramdisk.ensure()
        target = ramdisk.staging(final_target)
        args.work = ramdisk.workdir(final_target)
        run_name = target.parent.name
        # `--data` (ipc/perf/temp) — на обычном томе, но отдельным на прогон:
        # общий service-каталог накапливает данные прошлых версий/наборов.
        os.environ["XGEN_SERVICE_ROOT"] = str(
            Path("xgen-service") / run_name)
        ramdisk.prepare_environment(ram_root, run_name)
        # Рабочий корень на RAM — разрешённый для уборки (workdir.is_safe).
        os.environ["XGEN_WORK_ROOT"] = str(Path(args.work).parent)
        print("RAM: %s -> staging %s" % (ram_root, target), flush=True)
    if kinds == ["Configuration"]:
        from ..pair import configuration as pair_configuration

        payload = ([args.body]
                   if getattr(args, "body", None) is not None else None)
        try:
            document = pair_configuration.build(
                target, model, version=args.version,
                xml_version=args.xml_version, limit=args.limit,
                compatibility=getattr(args, "compatibility", None),
                properties=payload, bodies=getattr(args, "bodies", False))
        except Exception as error:  # noqa: BLE001 - CLI: показать причину
            print("пара Configuration не собралась: %s" % error,
                  file=sys.stderr)
            return 2
        print("Configuration: %d свойств -> %s" % (document["objects"],
                                                   target))
        if getattr(args, "verify", False):
            code = verify_set.run_configuration_pairs(args, target)
            return _finish_ram(args, target, final_target, code)
        return 0
    from ..progress import stage

    try:
        with stage("генерация left/right: %s" % (args.kind or "all")):
            document = pair_matrix.build(
                model, kinds, target, limit=args.limit, version=args.version,
                xml_version=args.xml_version,
                bodies=args.bodies or bool(args.body),
                body_property=args.body)
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("парная матрица не собралась: %s" % error, file=sys.stderr)
        return 2
    if not args.kind or str(args.kind).lower() == "all":
        code = _attach_configuration_pair(target, model, args, document)
        if code:
            return code
    print("%s: %d объектов на сторону, исключено %d -> %s"
          % (args.kind or "all", document["objects"],
             len(document["excluded"]),
             final_target if ram_root is None else target))
    if getattr(args, "verify", False):
        config_dir = (target / "Configuration"
                      if not args.kind or str(args.kind).lower() == "all"
                      else None)
        code = verify_set.run(args, target, pair_mode=True,
                              configuration_dir=config_dir)
        return _finish_ram(args, target, final_target, code)
    return 0


def pair_case(args) -> int:
    """Один объект, одна дельта: низкоуровневый кейс, не основной режим."""
    from .. import pair as pair_build

    try:
        document = pair_build.build.build(
            args.kind, args.name, args.property,
            values.text(args.left), values.text(args.right),
            args.dst, model=_model(args), version=args.version,
            xml_version=args.xml_version)
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("пара не собралась: %s" % error, file=sys.stderr)
        return 2
    delta = document["delta"][0]
    print("%s: %s = %r -> %r -> %s"
          % (document["object"]["name"], args.property,
             delta["left"], delta["right"], args.dst))
    return 0


def pairs(args) -> int:
    """Устаревшее имя `pair`; остаётся алиасом."""
    return pair(args)


def child_cases(args) -> int:
    if not args.child:
        print("нужен --child (Attribute, TabularSection, Form, …)", file=sys.stderr)
        return 2
    try:
        model = _model(args)
        cases = children.specs(model, args.kind, args.child,
                               parent_name="Родитель", limit=args.limit)
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("дети не собрались: %s" % error, file=sys.stderr)
        return 2
    collection = generate.collection_of(args.kind)
    target = Path(args.dst) / collection
    written = 0
    with versioning.use(args.xml_version):
        for case in cases:
            parent = "%s_%s" % (args.kind, case["uuid"].replace("-", "")[:32])
            text = children.render(args.kind, parent, case)
            path = target / ("%s.xml" % parent)
            path.parent.mkdir(parents=True, exist_ok=True)
            textio.write_xml(path, text)
            written += 1
            if (case["child_kind"] in children.children.EXTERNAL
                    and case["property"] is None):
                folder = children.children.EXTERNAL[case["child_kind"]]
                child_path = target / parent / folder / ("%s.xml" % case["name"])
                textio.write_xml(
                    child_path, children.child_file(args.kind, parent, case))
    print("%s.%s: %d объектов -> %s" % (args.kind, args.child, written, args.dst))
    return 0


def form(args) -> int:
    try:
        with versioning.use(args.xml_version):
            text = forms.build(
                args.kind, args.name,
                attributes=[{"name": name} for name in (args.attribute or [])],
                commands=[{"name": name} for name in (args.command or [])],
                parameters=[{"name": name} for name in (args.parameter or [])],
                elements=[element_spec(item) for item in (args.element or [])])
    except forms.FormError as error:
        print("форма не собралась: %s" % error, file=sys.stderr)
        return 2
    form_name = args.form or "Форма"
    path = (Path(args.dst) / generate.collection_of(args.kind) / args.name
            / "Forms" / form_name / "Ext" / "Form.xml")
    path.parent.mkdir(parents=True, exist_ok=True)
    with versioning.use(args.xml_version):
        textio.write_xml(path, text)
    print("%s.%s: форма %s -> %s" % (args.kind, args.name, form_name, path))
    return 0


def _form_options(args):
    limit = getattr(args, "form_limit", None)
    options = {"limit": args.limit if limit is None else limit}
    if getattr(args, "include_default", False):
        options["include_default"] = True
    return options


def form_elements(args) -> int:
    from ..cases import form_elements as elements

    try:
        element_kind = (args.element or ["InputField"])[-1]
        cases = elements.specs(element_kind, **_form_options(args))
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("элементы не собрались: %s" % error, file=sys.stderr)
        return 2
    collection = generate.collection_of(args.kind)
    written = 0
    for case in cases:
        object_name = "%s_%s" % (args.kind, case["uuid"].replace("-", "")[:32])
        text = elements.render(args.kind, object_name, case)
        path = (Path(args.dst) / collection / object_name / "Forms" / "Форма"
                / "Ext" / "Form.xml")
        path.parent.mkdir(parents=True, exist_ok=True)
        textio.write_xml(path, text)
        written += 1
    print("%s.%s: %d форм -> %s"
          % (args.kind, element_kind, written, args.dst))
    return 0


def pairwise(args) -> int:
    """L2 pairwise-покрытие совместимых свойств одного вида или всех (`all`)."""
    from ..cases import pairwise as pairwise_cases

    model = _model(args)
    target = _default_target(args, "pairwise")
    is_all = not args.kind or str(args.kind).strip().lower() == "all"
    try:
        document = (
            pairwise_cases.build_all(
                model, target, limit=args.limit,
                seed=getattr(args, "seed", 0), version=args.version,
                xml_version=args.xml_version)
            if is_all else pairwise_cases.build(
                model, args.kind, target, limit=args.limit,
                seed=getattr(args, "seed", 0), version=args.version,
                xml_version=args.xml_version)
        )
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("pairwise не собрался: %s" % error, file=sys.stderr)
        return 2
    if is_all:
        print("all pairwise: %d объектов (+%d helpers), %d видов -> %s"
              % (document["objects"], document["helpers"],
                 len(document["kinds"]), target))
        for kind, info in sorted(document["kinds"].items()):
            cov = info["coverage"]
            if info["status"] == "covered":
                print("  %-32s %d obj, %d factors, %d/%d (%.3f)"
                      % (kind, info["objects"], info["factors"],
                         cov["covered_pairs"], cov["total_pairs"], cov["ratio"]))
            else:
                print("  %-32s %s (%s)" % (kind, info["status"], info["reason"]))
        if getattr(args, "verify", False):
            return verify_set.run(args, target, collection=None)
        return 0
    cov = document["coverage"]
    print("%s pairwise: %d объектов, %d факторов, пары %d/%d (%.3f) -> %s"
          % (args.kind, document["objects"], len(document["factors"]),
             cov["covered_pairs"], cov["total_pairs"], cov["ratio"], target))
    if getattr(args, "verify", False):
        return verify_set.run(args, target, collection=document["collection"])
    return 0


def _verify_structural_case(args, pair_merge, ibcmd, designer, base_work: Path,
                            name: str, path: Path, doc: dict) -> dict:
    if doc.get("base_dir"):
        return pair_merge.verify_extension_pair(
            ibcmd, path / doc["base_dir"], path / "left", path / "right",
            base_work / name, ext_name=doc["object"]["name"],
            ext_uuid=doc["object"]["uuid"],
            platform_version=args.version or "unknown",
            xml_version=args.xml_version)
    merge_opts = doc.get("expected_merge") or {}
    expected_side = merge_opts.get("expected_side", "right")
    return pair_merge.verify_merge(
        ibcmd, designer, path / "left", path / "right", base_work / name,
        expected_tree=path / expected_side,
        objects=merge_opts.get("objects"),
        rule=merge_opts.get("rule", "GetFromSecondConfiguration"),
        relation=merge_opts.get("relation", "ConfigurationsNotRelated"),
        platform_version=args.version or "unknown",
        xml_version=args.xml_version,
        allow_deletion=bool(merge_opts.get("allow_deletion")),
        object_order=merge_opts.get("object_order"))


def variants(args) -> int:
    """Отдельная конфигурация на каждый вариант объекта (`VARIANTS.md`)."""
    from ..variants import build as variants_build
    from ..verify import variants as variants_verify

    try:
        model = _model(args)
        kinds = generate.resolve_kinds(args.kind, model, args.xml_version)
        if len(kinds) != 1:
            raise ValueError("нужен один вид (--kind all пока не поддержан)")
        kind = kinds[0]
        if kind == "Configuration":
            raise ValueError("Configuration проверяется через gen pair "
                             "--kind Configuration")
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("варианты не собраны: %s" % error, file=sys.stderr)
        return 2
    source = (getattr(args, "xdto_source", None)
              or os.environ.get("XGEN_XDTO_SOURCE", "platform"))
    if not args.version:
        if source == "edt":
            from ..model import versions

            profile = versions.by_xml(args.xml_version)
            args.version = (profile.get("platform")
                            or platform.version_for_xml(args.xml_version))
        else:
            args.version = platform.version_for_xml(args.xml_version)
    target = _default_target(args, "variants")
    common = {
        "version": args.version,
        "xml_version": args.xml_version,
        "limit": args.limit,
        "property_filter": args.property,
        "family_filter": getattr(args, "family", None),
        "include_default": getattr(args, "include_default", False),
        "include_standard": getattr(args, "with_standard", False),
        "all_values": getattr(args, "all_values", False),
        "compatibility": getattr(args, "compatibility", None),
        "bodies": getattr(args, "bodies", False),
        "config_name": getattr(args, "config_name", "Конфигурация"),
    }
    try:
        if getattr(args, "check", False):
            result = variants_build.build(
                model, kind, target, check=True, **common)
            print("%s: проверка хешей пройдена, кейсов %d"
                  % (kind, result["checked"]))
            return 0
        document = variants_build.build(model, kind, target, **common)
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("варианты не собраны: %s" % error, file=sys.stderr)
        return 2
    set_dir = target / kind
    print("%s: кейсов %d, исключено %d -> %s"
          % (kind, len(document["cases"]), len(document["excluded"]),
             set_dir))
    if not getattr(args, "verify", False):
        return 0
    work = (Path(args.work) if args.work
            else Path("scratch/verify/variants") / kind)
    try:
        from ..model import platform as discovery

        ibcmd = (Path(args.ibcmd) if getattr(args, "ibcmd", None)
                 else discovery.ibcmd(args.version))
        if getattr(args, "designer", None):
            designer = Path(args.designer)
        else:
            try:
                designer = discovery.designer(args.version)
            except Exception:  # noqa: BLE001 - только ibcmd (без Designer)
                designer = None
        result = variants_verify.verify(
            ibcmd, designer, set_dir, work,
            platform_version=args.version, xml_version=args.xml_version,
            report_type=getattr(args, "verify_report_type", "Brief"),
            language=getattr(args, "language", None),
            force=getattr(args, "force_verify", False))
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("варианты не доказаны: %s" % error, file=sys.stderr)
        print("рабочий каталог сохранён: %s" % work, file=sys.stderr)
        return 2
    status = result["evidence"]["status"]
    print("проверка: %s, кейсов %d, ошибок %d"
          % (status, len(result["cases"]), result["errors"]))
    ok = status in ("platform_proven", "platform_normalized")
    if ok:
        from .. import workdir

        workdir.remove(work, protect=(set_dir,),
                       keep=getattr(args, "keep_work", False),
                       label="рабочий каталог")
    else:
        print("рабочий каталог сохранён: %s" % work, file=sys.stderr)
    return 0 if ok else 2


def pair_structural(args) -> int:
    """Структурные парные кейсы: rename, collision, child-*, extension-adopted."""
    import json

    from ..pair import merge as pair_merge
    from ..pair import structural

    model = _model(args)
    target = _default_target(args, "pair-structural")
    selected = getattr(args, "case", None) or "all"
    child_kind = args.child or structural.DEFAULT_CHILD
    try:
        if selected == "all":
            built = structural.build_all(
                args.kind, target, model=model, version=args.version,
                xml_version=args.xml_version, child_kind=child_kind)
            case_dirs = [(name, target / name, built["documents"][name])
                         for name in structural.CASES]
        else:
            doc = structural.build(
                args.kind, selected, target, model=model,
                version=args.version, xml_version=args.xml_version,
                child_kind=child_kind)
            case_dirs = [(selected, target, doc)]
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("структурная пара не собралась: %s" % error, file=sys.stderr)
        return 2
    for name, path, doc in case_dirs:
        print("%s/%s -> %s" % (doc["kind"], name, path))
        if doc.get("adopted_objects"):
            print("  заимствованы: %s" % ", ".join(doc["adopted_objects"]))
    if not getattr(args, "verify", False):
        return 0
    ibcmd, designer = verify_set._executables(args)
    base_work = verify_set._work(args, target)
    failed = False
    for name, path, doc in case_dirs:
        try:
            res = _verify_structural_case(
                args, pair_merge, ibcmd, designer, base_work, name, path, doc)
        except pair_merge.MergeVerifyError as error:
            print("%s: %s" % (name, error), file=sys.stderr)
            failed = True
            continue
        (path / "merge.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        print("%s %s/%s: %s" % (res["invariant"], doc["kind"], name, res["status"]))
        if res.get("platform_merge_performed") is False:
            print("  назначение перенесено в XML, платформенное объединение не выполнялось")
        if res["status"] != "platform_proven":
            failed = True
    return 2 if failed else 0


def validate(args) -> str | None:
    """Обязательные аргументы по подкоманде."""
    if getattr(args, "include_default", False):
        if args.what in ("matrix", "combine"):
            if args.no_forms or (args.what == "matrix" and args.kind == "Configuration"):
                return "--include-default требует генерации форм в матрице"
        elif args.what not in ("variants", "form-fields", "form-elements"):
            return "gen %s не поддерживает --include-default" % args.what
    if args.what in ("combine", "config", "minimal-unchecked", "extension",
                      "external"):
        return None
    if args.what in ("matrix", "pair", "pairs"):
        # `--kind` не обязателен: без него режим берёт все виды (all).
        if args.name:
            return "имя вычисляется из маркера; --name не используется"
        if args.what in ("pair", "pairs") and getattr(
                args, "ram", False) and not getattr(args, "verify", False):
            return "--ram без --verify недопустим: RAM-результат публикуется только после проверки"
        return None
    if args.what == "pair-case":
        if not args.kind:
            return "нужен --kind"
        if not args.property or args.left is None or args.right is None:
            return "нужны --property, --left, --right"
        if args.name:
            return "имя пары вычисляется из маркера; --name не используется"
        return None
    if args.what == "pairwise":
        return None
    if args.what == "variants":
        if not args.kind:
            return "нужен --kind"
        if str(args.kind).strip().lower() == "all":
            return "--kind all для gen variants пока не поддержан"
        if args.name:
            return "имя вычисляется из базовой идентичности; --name не используется"
        return None
    if args.what == "pair-structural":
        return None if args.kind else "нужен --kind"
    if args.what == "children":
        return None if (args.kind and args.child) else "нужны --kind и --child"
    if args.what == "form-elements":
        return None if args.kind else "нужен --kind"
    if args.what == "form-fields":
        return None if args.kind else "нужен --kind"
    if args.what in ("sheets", "templates", "ext-bodies"):
        return None
    if not args.kind or not args.name:
        return "нужны --kind и --name"
    return None


def sheets(args) -> int:
    from ..cases import sheets as sheet_cases

    target = Path(args.dst)
    collection = target / "CommonTemplates"
    written = 0
    for case in sheet_cases.cases():
        spec = sheet_cases.spec(case)
        metadata = generate.render_object(
            "CommonTemplate", spec["name"], uuid=spec["uuid"],
            marker=spec["marker"])
        name = spec["name"]
        metadata_path = collection / ("%s.xml" % name)
        textio.write_xml(metadata_path, metadata)
        body = collection / name / "Ext" / "Template.xml"
        textio.write_xml(body, sheet_cases.render_case(case))
        written += 1
    all_marker = "Sheet_All"
    all_spec = {"name": "CommonTemplate_All", "uuid": None, "marker": all_marker}
    metadata = generate.render_object("CommonTemplate", all_spec["name"])
    textio.write_xml(collection / (all_spec["name"] + ".xml"), metadata)
    body = collection / all_spec["name"] / "Ext" / "Template.xml"
    textio.write_xml(body, sheet_cases.render_all())
    print("макеты: %d + All -> %s" % (written, target))
    return 0


def templates(args) -> int:
    from ..cases import templates as template_cases

    target = _default_target(args, "templates")
    try:
        paths.require_empty_output(target)
    except XgenError as error:
        print("макеты не собраны: %s" % error, file=sys.stderr)
        return 2
    collection = target / "CommonTemplates"
    written = 0
    with versioning.use(args.xml_version):
        for case in template_cases.cases():
            info = template_cases.spec(case)
            name = info["name"]
            textio.write_xml(
                collection / ("%s.xml" % name),
                template_cases.render_metadata(
                    case, xml_version=args.xml_version))
            for relative, payload in template_cases.render_files(case).items():
                path = collection / name / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                textio.write_binary(path, payload)
            written += 1
    print("макеты (TemplateType): %d -> %s" % (written, target))
    return 0


def ext_bodies(args) -> int:
    """Собрать все 9 глубоких `Ext/*` тел (DCS, Rights, Predefined, Flowchart, CI)."""
    from ..bodies import ext_builders

    target = Path(args.dst)
    if target == Path("out/matrix"):
        target = Path("out/ext-bodies")
    with versioning.use(args.xml_version):
        written = ext_builders.write_all(
            target, config_name=args.config_name, xml_version=args.xml_version)
    print("глубокие тела Ext/*: %d -> %s" % (len(written), target))
    return 0


def form_fields(args) -> int:
    from ..cases import form_fields as fields

    element = None
    if args.element:
        element = args.element[-1] if isinstance(args.element, list) \
            else args.element
    with versioning.use(args.xml_version):
        try:
            cases = fields.specs(element, owner_kind=args.kind,
                                 **_form_options(args))
        except Exception as error:  # noqa: BLE001 - CLI: показать причину
            print("кейсы формы не собрались: %s" % error, file=sys.stderr)
            return 2
        collection = generate.collection_of(args.kind)
        target = Path(args.dst)
        written = 0
        for case in cases:
            parent = "%s_%s" % (
                args.kind, case["uuid"].replace("-", "")[:32])
            form_name = "Форма1"
            parent_text = generate.render_object(
                args.kind, parent, children={"forms": [{"name": form_name}]})
            form = children.children.child_data("Form", form_name, args.kind,
                                                parent)
            parent_path = target / collection / ("%s.xml" % parent)
            textio.write_xml(parent_path, parent_text)
            form_path = target / collection / parent / "Forms" / (
                form_name + ".xml")
            textio.write_xml(form_path,
                             generate.render_child(args.kind, "Form", form))
            body = fields.render(args.kind, parent, case)
            body_path = target / collection / parent / "Forms" / form_name / (
                "Ext/Form.xml")
            textio.write_xml(body_path, body)
            written += 1
    print("%s: %d форм -> %s" % (args.kind, written, args.dst))
    return 0

def extension(args) -> int:
    from ..cases import extensions as ext_cases

    target = Path(args.dst)
    if target == Path("out/matrix"):
        target = Path("out/extension")
    is_matrix = getattr(args, "mode", "default") == "matrix"
    ext_name = args.name or ("ТестМатрица" if is_matrix else "ТестРасширение")
    try:
        common = {
            "name": ext_name,
            "prefix": args.prefix,
            "purpose": args.purpose,
            "base_dir": getattr(args, "base_dir", None),
            "xml_version": args.xml_version,
            "compatibility_mode": getattr(args, "compatibility", None),
            "keep_mapping_by_ids": not getattr(args, "no_keep_mapping", False),
            "model": _model(args),
        }
        if is_matrix:
            written = ext_cases.build_extension_matrix(target, **common)
        else:
            written = ext_cases.build_extension(
                target,
                **common,
                include_own=not getattr(args, "no_own", False),
                include_form=not getattr(args, "no_forms", False),
            )
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("расширение не собралось: %s" % error, file=sys.stderr)
        return 2
    print("расширение %s (%s): %d файлов -> %s"
          % (ext_name, args.purpose, len(written), target))
    return 0


def external(args) -> int:
    """Сборка (и опциональная проверка) внешних обработок/отчётов."""
    from .. import external as ext_builder
    from ..model import platform as discovery

    try:
        kinds = ext_builder.resolve_kinds(args.kind)
        model = _model(args)
        target = Path(args.dst)
        if target == Path("out/matrix"):
            target = Path("out/external")
        if args.name and len(kinds) > 1:
            print("--name допустим только для одного --kind", file=sys.stderr)
            return 2
        for kind in kinds:
            name = args.name or kind
            out_dir = target / generate.collection_of(kind)
            written = ext_builder.build(
                kind, name, out_dir, model=model, version=args.version,
                xml_version=args.xml_version)
            print("%s.%s: %d файлов -> %s"
                  % (kind, name, len(written), out_dir))
            if getattr(args, "verify", False):
                designer_exe = (Path(args.designer) if args.designer
                                else discovery.designer(args.version))
                work_root = (Path(args.work) if args.work
                             else Path("scratch/verify/external"))
                work = work_root / kind
                result = ext_builder.verify(
                    designer_exe, kind, name, out_dir, work)
                print("  round-trip: %d/%d exact, missing=%d, extra=%d, diffs=%d"
                      % (result["exact"], result["total"],
                         len(result["missing"]), len(result["extra"]),
                         len(result["diffs"])))
                if not result["ok"]:
                    return 2
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("внешний объект не собрался: %s" % error, file=sys.stderr)
        return 2
    return 0


def run(args) -> int:
    """Точка входа `gen`: краевые числа — только по флагу `--edge-values`."""
    try:
        lang_ctx = languages.use(getattr(args, "languages", None))
        lang_ctx.__enter__()
    except XgenError as error:
        print("ошибка языков: %s" % error, file=sys.stderr)
        return 2
    try:
        with values.use_edge_numbers(getattr(args, "edge_values", False)), \
                values.use_all_values(getattr(args, "all_values", False)):
            return _run(args)
    finally:
        lang_ctx.__exit__(None, None, None)


def _run(args) -> int:
    if getattr(args, "platform_cases", False) and args.what != "matrix":
        print("--platform-cases доступен только для gen matrix", file=sys.stderr)
        return 2
    error = validate(args)
    if error:
        print(error, file=sys.stderr)
        return 2
    handlers = {
        "combine": combine_mode,
        "matrix": matrix,
        "minimal-unchecked": minimal_unchecked,
        "extension": extension,
        "pairs": pairs,
        "config": configuration,
        "build": build,
        "external": external,
        "pair": pair,
        "pair-case": pair_case,
        "pairwise": pairwise,
        "pair-structural": pair_structural,
        "variants": variants,
        "children": child_cases,
        "form": form,
        "form-elements": form_elements,
        "form-fields": form_fields,
        "sheets": sheets,
        "templates": templates,
        "ext-bodies": ext_bodies,
    }
    if args.what == "object":
        try:
            with versioning.use(args.xml_version):
                text = generate.render_object(
                    args.kind, args.name, uuid=args.uuid,
                    xml_version=args.xml_version)
                if args.out:
                    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
                    textio.write_xml(Path(args.out), text)
                else:
                    sys.stdout.write(text)
        except (generate.GenerateError, KeyError) as error:
            print("не собралось: %s" % error, file=sys.stderr)
            return 2
        if args.out:
            print("%s.%s -> %s" % (args.kind, args.name, args.out))
        return 0
    handler = handlers.get(args.what)
    if handler is None:
        print("неизвестная команда: %s" % args.what, file=sys.stderr)
        return 2
    return handler(args)
