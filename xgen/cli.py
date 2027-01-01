"""CLI: `python -m xgen <команда>`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import defaults, lint, paths, render


def _model_source(args):
    """Выбранный источник XDTO-модели и каталог EDT из аргументов/окружения."""
    source = (getattr(args, "xdto_source", None)
              or os.environ.get("XGEN_XDTO_SOURCE", "platform"))
    edt_dir = getattr(args, "edt_dir", None)
    if edt_dir is None and os.environ.get("XGEN_EDT_DIR"):
        edt_dir = Path(os.environ["XGEN_EDT_DIR"])
    return source, edt_dir


def _source_args():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--xdto-source", choices=("platform", "edt"),
        default=os.environ.get("XGEN_XDTO_SOURCE", "platform"),
        help="источник XDTO-модели: ресурсы установленной платформы "
             "или *.xdto из поставки EDT (XGEN_XDTO_SOURCE)")
    parser.add_argument(
        "--edt-dir", type=Path,
        default=(Path(os.environ["XGEN_EDT_DIR"])
                 if os.environ.get("XGEN_EDT_DIR") else None),
        help="каталог поставки EDT (корень, data или plugins; XGEN_EDT_DIR)")
    return parser


def _cmd_lint(args) -> int:
    return lint.main([
        "--root", str(args.root),
        *(["--json", str(args.json)] if args.json else []),
        *(["--max-literals", str(args.max_literals)]
          if args.max_literals is not None else []),
    ])


def _cmd_render(args) -> int:
    data = json.loads(Path(args.data).read_text(encoding="utf-8"))
    templates = render.template_set(args.root or paths.TEMPLATES)
    text = templates.render(args.template, data,
                            omit_empty=args.omit_empty, strict=args.strict)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


def _cmd_defaults(args) -> int:
    if args.what == "probe":
        from . import defaults_probe
        from .model import platform

        try:
            ibcmd = Path(args.ibcmd) if args.ibcmd else platform.ibcmd(args.version)
        except platform.PlatformError as error:
            print("нет ibcmd: %s" % error, file=sys.stderr)
            return 2
        collection = args.collection or defaults_probe.collections().get(args.kind)
        if args.kind == "Configuration":
            work = args.work or (paths.PROJECT_ROOT / "scratch" / "probe-Configuration")
            try:
                document = defaults_probe.probe_configuration(ibcmd, work)
            except (defaults_probe.ProbeError, OSError) as error:
                print("прогон не удался: %s" % error, file=sys.stderr)
                return 2
            target = defaults_probe.write_defaults(document)
            print("Configuration: %d свойств -> %s"
                  % (len(document["properties"]), target))
            return 0
        if not collection:
            print("неизвестный вид %s: укажите --collection" % args.kind,
                  file=sys.stderr)
            return 2
        work = args.work or (paths.PROJECT_ROOT / "scratch" / ("probe-" + args.kind))
        try:
            document = defaults_probe.probe(ibcmd, args.kind, collection,
                                            args.name, work, keep=args.keep)
        except (defaults_probe.ProbeError, OSError) as error:
            print("прогон не удался: %s" % error, file=sys.stderr)
            return 2
        target = (Path(args.out) if args.out
                  else defaults_probe.write_defaults(document))
        if args.out:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
        if document["refused"]:
            print("%s: отказ платформы — %s" % (args.kind, document["refused"]))
        else:
            print("%s: %d свойств, %d детей, форма %s -> %s"
                  % (args.kind, len(document["properties"]),
                     len(document["children"]), document["minimal_form"], target))
        return 0
    if args.what == "standard":
        document = defaults.kind_document(args.kind)
        if not document:
            print("нет дефолтов вида: %s" % args.kind, file=sys.stderr)
            return 2
        payload = {
            "standardAttributes": defaults.standard_attributes(args.kind),
            "standardTabularSections": defaults.standard_tabular_sections(args.kind),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if args.what == "object":
        payload = defaults.object_defaults(args.kind)
        if not payload:
            print("вид не измерен: %s" % args.kind, file=sys.stderr)
            return 2
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    return 2


def _cmd_model(args) -> int:
    from .model import platform, xdto

    source, edt_dir = _model_source(args)
    version = args.version
    if source == "edt" and not version and args.bin:
        version = Path(args.bin).parent.name
    try:
        if source == "edt":
            model = xdto.XDToModel.from_source(
                version, source="edt", edt_dir=edt_dir)
            label = "EDT %s" % (version or "latest")
        else:
            binary = Path(args.bin) if args.bin else platform.find(version)
            model = xdto.XDToModel.from_platform_bin(binary)
            label = binary.parent.name
    except (platform.PlatformError, xdto.ModelError) as error:
        print("ошибка модели: %s" % error, file=sys.stderr)
        return 2
    dangling = model.dangling_types()
    print("платформа: %s" % label)
    print("видов: %d, перечислений: %d, типов: %d"
          % (len(model.kinds), len(model.enums), len(model.type_names)))
    print("свойств Document: %d" % len(model.properties("Document")))
    print("порядок детей Document: %s"
          % ", ".join(model.child_object_order("Document")))
    print("висячих типов: %d" % len(dangling))
    if dangling:
        print("  " + ", ".join(dangling[:20]))
    if args.what == "kinds":
        for kind in sorted(model.kinds):
            print("%-42s %d" % (kind, len(model.kinds[kind])))
    return 0


def _cmd_schema(args) -> int:
    from . import paths, schema

    if args.what == "import":
        if not args.xsd:
            print("нужен --xsd", file=sys.stderr)
            return 2
        try:
            document = schema.parse(Path(args.xsd), args.version or "")
        except (schema.SchemaError, OSError) as error:
            print("XSD не читается: %s" % error, file=sys.stderr)
            return 2
        out = Path(args.out) if args.out else (
            paths.DATA / "schema" / ((args.version or "unknown") + ".json"))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        print("видов: %d, типов: %d -> %s"
              % (len(document["kinds"]), len(document["types"]), out))
        return 0

    version = args.version or ""
    path = paths.DATA / "schema" / (version + ".json")
    if not path.is_file():
        print("нет схемы %s: выполните xgen schema import" % path, file=sys.stderr)
        return 2
    document = schema.load(path)

    if args.what == "order":
        print("kind: %s" % args.kind)
        print("properties: %s" % ", ".join(schema.kind_property_order(document, args.kind)))
        print("children:   %s" % ", ".join(schema.kind_child_order(document, args.kind)))
        print("internal_info: %s"
              % schema.internal_info_required(document, args.kind))
        return 0

    problems = schema.compare_templates(document, paths.TEMPLATES,
                                        paths.DEFAULTS / "kinds")
    errors = [item for item in problems if item["level"] == "error"]
    hints = [item for item in problems if item["level"] == "hint"]
    print("расхождений с платформой: %d, подсказок XSD: %d"
          % (len(errors), len(hints)))
    for item in errors:
        print("  ОШИБКА %s: %s" % (item["kind"], item["file"]))
        print("    платформа: %s" % ", ".join(item["expected"][:8]))
        print("    шаблон:    %s" % ", ".join(item["actual"][:8]))
    for item in hints[:10]:
        if "missing" in item:
            print("  подсказка %s: нет %s" % (item["kind"], ", ".join(item["missing"][:6])))
        else:
            print("  подсказка %s: порядок отличается от XSD" % item["kind"])
    return 1 if errors else 0


def _cmd_gen(args) -> int:
    from .commands import gen as gen_commands

    return gen_commands.run(args)


def _cmd_cf(args) -> int:
    from . import cf

    if args.what == "unpack":
        if not args.target:
            print("нужен каталог назначения", file=sys.stderr)
            return 2
        try:
            cf.unpack_file(args.file, args.target)
        except (OSError, ValueError) as error:
            print("не распаковалось: %s" % error, file=sys.stderr)
            return 2
        print("%s -> %s" % (args.file, args.target))
        return 0
    if args.what == "pack":
        if not args.target:
            print("нужен путь .cf", file=sys.stderr)
            return 2
        try:
            cf.pack_folder(args.file, args.target)
        except (OSError, ValueError) as error:
            print("не собралось: %s" % error, file=sys.stderr)
            return 2
        print("%s -> %s" % (args.file, args.target))
        return 0
    data = Path(args.file).read_bytes()
    detected = cf.detect_format(data)
    print("%s: format %s, container %s, %d байт"
          % (args.file, detected[0] if detected else "?",
             cf.is_v8_container(data), len(data)))
    if cf.is_v8_container(data):
        for name, value in cf.parse(data).items():
            kind = "каталог" if isinstance(value, dict) else "%d байт" % len(value)
            print("  %-40s %s" % (name, kind))
    return 0


def _cmd_verify(args) -> int:
    from .model import platform as discovery
    from .proof import manifest
    from .verify import pair, quick, round_trip

    if args.what == "manifest":
        path = args.report or (args.set / "manifest.json")
        if not path.is_file():
            # Совместимость: старые наборы писали `_manifest.json` рядом.
            path = args.set / "_manifest.json"
        try:
            document = manifest.read(path)
            manifest.verify_files(args.set, document)
            evidence = document.get("evidence")
            status = evidence.get("status") if isinstance(
                evidence, dict) else None
            if status is not None and status != "platform_proven":
                print("манифест не подтверждён: статус %s" % status,
                      file=sys.stderr)
                return 1
        except (OSError, ValueError, KeyError) as error:
            print("манифест не подтверждён: %s" % error, file=sys.stderr)
            return 1
        print("манифест подтверждён: %d файлов" %
              len(document.get("files", [])))
        return 0
    if args.what == "corpus":
        collection = args.collection
        if not collection:
            collection = next((path.name for path in sorted(args.set.iterdir())
                               if path.is_dir()
                               and next(path.glob("*.xml"), None)), None)
        if not collection:
            print("нужен --collection", file=sys.stderr)
            return 2
        try:
            ibcmd_exe = (Path(args.ibcmd) if args.ibcmd
                         else discovery.ibcmd(args.version))
            designer_exe = (Path(args.designer) if args.designer
                            else discovery.designer(args.version))
            document = round_trip.round_trip(
                ibcmd_exe, args.set,
                args.work or Path("scratch/verify") / args.set.name,
                set_name=args.name or args.set.name,
                collection=collection,
                platform_version=args.version or "unknown",
                xml_version=args.xml_version, isolate=args.isolate,
                designer_exe=designer_exe)
        except Exception as error:  # noqa: BLE001 - CLI: показать причину
            print("набор не доказан: %s" % error, file=sys.stderr)
            return 2
        report = args.report or (args.set.parent
                                 / (args.set.name + "_manifest.json"))
        manifest.write(report, document)
        print("%s: %s, файлов %d, манифест %s"
              % (args.name or args.set.name,
                 document["evidence"]["status"],
                 len(document.get("files", [])), report))
        return 0
    if args.what == "quick":
        try:
            ibcmd_exe = (Path(args.ibcmd) if args.ibcmd
                         else discovery.ibcmd(args.version))
            designer_exe = (Path(args.designer) if args.designer
                            else discovery.designer(args.version))
            document = quick.verify(
                ibcmd_exe, args.set,
                args.work or Path("scratch/verify") / args.set.name,
                set_name=args.name or args.set.name,
                platform_version=args.version or "unknown",
                xml_version=args.xml_version, designer_exe=designer_exe)
        except Exception as error:  # noqa: BLE001 - CLI: показать причину
            print("набор не принят: %s" % error, file=sys.stderr)
            return 2
        report = args.report or (args.set / "manifest.json")
        manifest.write(report, document)
        print("%s: %s, файлов %d, манифест %s"
              % (args.name or args.set.name,
                 document["evidence"]["status"],
                 len(document.get("files", [])), report))
        return 0
    if args.what == "configs":
        from .verify import config_matrix

        try:
            ibcmd_exe = (Path(args.ibcmd) if args.ibcmd
                         else discovery.ibcmd(args.version))
            designer_exe = (Path(args.designer) if args.designer
                            else discovery.designer(args.version))
            work = (args.work or Path("scratch/verify/configs")
                    / args.set.name)
            result = config_matrix.verify_matrix(
                ibcmd_exe, designer_exe, args.set, work,
                property_name=args.property,
                report_type=args.report_type)
        except Exception as error:  # noqa: BLE001 - CLI: показать причину
            print("сравнение не удалось: %s" % error, file=sys.stderr)
            return 2
        print("%s: сравнено %d, изменено %d, равно %d, "
              "dropped %d, input_only %d, stored_external %d, "
              "не сравнимо %d, ошибок %d"
              % (args.set, len(result["cases"]), result["changed"],
                 result["equal"], result["dropped"], result["input_only"],
                 result["stored_external"], result["ignored"],
                 result["errors"]))
        print("отчёт: %s" % (Path(args.set) / "compare.json"))
        return 2 if result["errors"] else 0
    if args.what not in ("pair", "pairs"):
        return 2
    try:
        if not args.version:
            args.version = discovery.version_for_xml(args.xml_version)
        ibcmd_exe = Path(args.ibcmd) if args.ibcmd else discovery.ibcmd(args.version)
        designer_exe = (Path(args.designer) if args.designer
                        else discovery.designer(args.version))
        work = args.work or Path("scratch/pair-verify")
        if args.what == "pairs":
            from .commands import verify_set

            target = Path(args.set)
            args.work = work
            args.ibcmd = ibcmd_exe
            args.designer = designer_exe
            args.verify_report_type = args.report_type
            return verify_set.run_pairs(args, target)
        result = pair.verify(ibcmd_exe, designer_exe, args.set, work,
                             platform_version=args.version or "unknown",
                             xml_version=args.xml_version,
                             report_type=args.report_type,
                             language=args.language)
        if args.merge:
            from .pair import merge as pair_merge

            meta = json.loads((args.set / "pair.json").read_text(encoding="utf-8"))
            merge_opts = meta.get("expected_merge") or {}
            expected_side = merge_opts.get("expected_side", "right")
            merge_res = pair_merge.verify_merge(
                ibcmd_exe, designer_exe, args.set / "left", args.set / "right",
                Path(work) / "merge",
                expected_tree=args.set / expected_side,
                objects=merge_opts.get("objects"),
                rule=merge_opts.get("rule", "GetFromSecondConfiguration"),
                relation=merge_opts.get("relation", "ConfigurationsNotRelated"),
                platform_version=args.version or "unknown",
                xml_version=args.xml_version,
                allow_deletion=bool(merge_opts.get("allow_deletion")),
                object_order=merge_opts.get("object_order"))
            result["merge"] = merge_res
            manifest.safe_target(
                args.set, args.set / "merge.json").write_text(
                json.dumps(merge_res, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8")
            if merge_res["status"] != "platform_proven":
                result["evidence"]["status"] = "merge_mismatch"
            manifest.safe_target(
                args.set, args.set / "compare.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8")
    except Exception as error:  # noqa: BLE001 - CLI: показать причину
        print("пара не доказана: %s" % error, file=sys.stderr)
        return 2
    changed = result["compare"]
    if "states" in changed:
        print("%s: %s, различий %d, отчёт %s/compare.json"
              % (args.set, changed["object"], len(changed["states"]), args.set))
    else:
        print("%s: изменён %s, свойств %d, отчёт %s/compare.json"
              % (args.set, changed["object"], len(changed["properties"]), args.set))
    status = result["evidence"]["status"]
    return 0 if status == "platform_proven" else 2


def _cmd_coverage(args) -> int:
    from . import coverage
    from .model import edt, platform, xdto

    source, edt_dir = _model_source(args)
    try:
        model = xdto.XDToModel.from_source(
            args.version, source=source, edt_dir=edt_dir,
            binary=Path(args.bin) if args.bin else None)
    except (edt.EdtError, platform.PlatformError, xdto.ModelError) as error:
        print("нет модели: %s" % error, file=sys.stderr)
        return 2
    if args.set:
        from . import coverage_set

        if not Path(args.set).is_dir():
            print("нет набора: %s" % args.set, file=sys.stderr)
            return 2
        if args.json:
            try:
                coverage_set.validate_report_path(args.set, args.json)
            except ValueError as error:
                print("отчёт не записан: %s" % error, file=sys.stderr)
                return 2
        document = coverage_set.report(model, args.set)
        for line in coverage_set.summary_lines(document):
            print(line)
        if args.json:
            coverage.write(document, args.json)
            print("отчёт: %s" % args.json)
        return 0
    if args.reference:
        from . import coverage_compare

        document = coverage_compare.compare(model, args.reference)
        for line in coverage_compare.summary_lines(document):
            print(line)
        if args.json:
            coverage_compare.write(document, args.json)
            print("отчёт: %s" % args.json)
        if args.markdown:
            args.markdown.parent.mkdir(parents=True, exist_ok=True)
            args.markdown.write_text(coverage_compare.markdown(document),
                                     encoding="utf-8")
            print("markdown: %s" % args.markdown)
        return 0
    document = coverage.report(model)
    for line in coverage.summary_lines(document):
        print(line)
    if args.json:
        coverage.write(document, args.json)
        print("отчёт: %s" % args.json)
    return 0


def _cmd_coverage_variants(args) -> int:
    import csv

    from . import coverage_variants
    from .model import xdto

    try:
        model = xdto.XDToModel.from_source(args.version, binary=args.bin)
        counts, failed = coverage_variants.report(model, args.pairs, args.dst, args.refusals)
    except (OSError, ValueError, csv.Error) as error:
        print("Ошибка подсчёта вариантов — %s" % error, file=sys.stderr)
        return 2
    print("Вариантов — %d. Отчёты в %s" % (sum(counts.values()), args.dst))
    for verdict in coverage_variants.VERDICTS:
        print("%s — %d" % (verdict, counts[verdict]))
    return int(args.strict and failed)


def _cmd_digest(args) -> int:
    from . import digest, generate
    from .cases import variants
    from .model import edt, platform, xdto

    kinds = list(args.kind)
    if args.all:
        kinds = sorted(generate.descriptors())
    if not kinds:
        print("нужен --kind или --all", file=sys.stderr)
        return 2
    source, edt_dir = _model_source(args)
    try:
        if source == "edt":
            version = args.version or edt.latest_family(edt_dir)
            model = xdto.XDToModel.from_source(
                version, source="edt", edt_dir=edt_dir)
        else:
            binary = Path(args.bin) if args.bin else platform.find(args.version)
            version = binary.parent.name
            model = xdto.XDToModel.from_platform_bin(binary)
    except (edt.EdtError, platform.PlatformError, xdto.ModelError) as error:
        print("нет модели: %s" % error, file=sys.stderr)
        return 2
    document = digest.compute(
        model, kinds, limit=args.limit, rules=variants.load_rules(),
        platform_version=version, xml_version=args.xml_version)
    if args.write:
        path = digest.write(document, args.file)
        print("digest: %d видов -> %s" % (len(document["kinds"]), path))
        return 0
    if not args.file.is_file():
        print("нет эталона %s; запустите с --write" % args.file,
              file=sys.stderr)
        return 2
    report = digest.compare(digest.read(args.file), document,
                            only=None if args.all else kinds)
    for line in digest.summary_lines(report):
        print(line)
    return 0 if report["ok"] else 1


def _cmd_versions(args) -> int:
    from . import generate
    from .model import edt, platform, versions, xdto

    source, edt_dir = _model_source(args)
    try:
        if args.version:
            items = [versions.profile(
                args.version, source=source, edt_dir=edt_dir)]
        else:
            items = versions.installed(source=source, edt_dir=edt_dir)
    except (edt.EdtError, platform.PlatformError, xdto.ModelError) as error:
        print("нет профиля версии: %s" % error, file=sys.stderr)
        return 2
    descriptors = generate.descriptors()
    failed = False
    for item in items:
        if "error" in item:
            print("%s: %s" % (item["platform"], item["error"]))
            continue
        order = item["child_order"]
        missing = [kind for kind in order
                   if kind not in descriptors
                   or not any(paths.TEMPLATES.rglob(kind + "_template.xml"))]
        print("%s -> %s: видов %d, порядок %d%s"
              % (item["platform"], item["xml"], item["kinds"], len(order),
                 (", без шаблона: " + ", ".join(missing)) if missing else ""))
        failed = failed or bool(missing)
    return 1 if args.check and failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="xgen", description="Генератор метаданных 1С из XDTO-модели")
    sub = parser.add_subparsers(dest="command", required=True)
    source_parent = _source_args()

    p_lint = sub.add_parser("lint", help="аудит шаблонов-пустышек")
    p_lint.add_argument("--root", type=Path, default=paths.TEMPLATES)
    p_lint.add_argument("--json", type=Path)
    p_lint.add_argument("--max-literals", type=int)
    p_lint.set_defaults(func=_cmd_lint)

    p_render = sub.add_parser("render", help="отрендерить шаблон по данным JSON")
    p_render.add_argument("template")
    p_render.add_argument("--data", required=True)
    p_render.add_argument("--root", type=Path)
    p_render.add_argument("--out", type=Path)
    p_render.add_argument("--omit-empty", action="store_true")
    p_render.add_argument("--strict", action="store_true")
    p_render.set_defaults(func=_cmd_render)

    p_defaults = sub.add_parser("defaults", help="показать дефолты вида")
    p_defaults.add_argument("what", choices=("standard", "object", "probe"))
    p_defaults.add_argument("kind")
    p_defaults.add_argument("--collection")
    p_defaults.add_argument("--name", default="CovDefaults")
    p_defaults.add_argument("--ibcmd", type=Path)
    p_defaults.add_argument("--version")
    p_defaults.add_argument("--work", type=Path)
    p_defaults.add_argument("--out", type=Path)
    p_defaults.add_argument("--keep", action="store_true")
    p_defaults.set_defaults(func=_cmd_defaults)

    p_versions = sub.add_parser(
        "versions", help="профили версий: платформа → формат выгрузки",
        parents=[source_parent])
    p_versions.add_argument("--version")
    p_versions.add_argument("--check", action="store_true")
    p_versions.set_defaults(func=_cmd_versions)

    p_model = sub.add_parser("model", help="XDTO-модель платформы",
                             parents=[source_parent])
    p_model.add_argument("what", choices=("check", "kinds"), default="check",
                         nargs="?")
    p_model.add_argument("--version")
    p_model.add_argument("--bin", type=Path)
    p_model.set_defaults(func=_cmd_model)

    p_schema = sub.add_parser("schema", help="XSD выгрузки (структура и порядок)")
    p_schema.add_argument("what", choices=("import", "order", "check"))
    p_schema.add_argument("kind", nargs="?", default="")
    p_schema.add_argument("--xsd", type=Path)
    p_schema.add_argument("--version")
    p_schema.add_argument("--out", type=Path)
    p_schema.set_defaults(func=_cmd_schema)

    p_gen = sub.add_parser("gen", help="сборка объектов",
                           parents=[source_parent])
    p_gen.add_argument("what", choices=("object", "matrix", "build", "config",
                                        "minimal-unchecked", "extension",
                                        "external",                                        "form-fields", "combine",
                                        "pair", "pair-case", "pairs",
                                        "pairwise", "pair-structural",
                                        "variants",
                                        "children", "form",
                                        "form-elements", "sheets",
                                        "templates", "ext-bodies"))
    p_gen.add_argument("--child")
    p_gen.add_argument("--case",
                       help="структурный кейс pair-structural: "
                            "rename, collision, child-add, child-remove, "
                            "child-reorder, extension-adopted, all")
    p_gen.add_argument("--seed", type=int, default=0,
                       help="seed генератора pairwise (по умолчанию 0)")
    p_gen.add_argument("--form")
    p_gen.add_argument("--attribute", action="append")
    p_gen.add_argument("--command", action="append")
    p_gen.add_argument("--parameter", action="append")
    p_gen.add_argument("--element", action="append")
    p_gen.add_argument(
        "--kind",
        help="вид для matrix/pair/pairwise/minimal-unchecked; "
             "без флага или all — все корневые виды")
    p_gen.add_argument("--name")
    p_gen.add_argument("--property")
    p_gen.add_argument("--family",
                       help="фильтр семейств gen variants: property, standard, "
                            "child, nested, body, ... (через запятую); "
                            "standard включается только явно")
    p_gen.add_argument("--with-standard", action="store_true",
                       help="gen variants: включить семейство standard "
                            "(по умолчанию отключено)")
    p_gen.add_argument("--check", action="store_true",
                       help="gen variants: сверить хеши с variants.json без платформы")
    p_gen.add_argument("--force-verify", action="store_true",
                       help="gen variants --verify: не использовать кеш проверки")
    p_gen.add_argument("--left")
    p_gen.add_argument("--right")
    p_gen.add_argument("--uuid")
    p_gen.add_argument("--out", type=Path)
    p_gen.add_argument("--dst", type=Path, default=Path("out/matrix"))
    p_gen.add_argument("--limit", type=int)
    p_gen.add_argument("--version")
    p_gen.add_argument("--xml-version", default=None)
    p_gen.add_argument("--bin", type=Path)
    p_gen.add_argument("--no-modules", action="store_true")
    p_gen.add_argument("--bodies", action="store_true",
                       help="писать тела Ext/* (по умолчанию не пишутся)")
    p_gen.add_argument("--edge-values", action="store_true",
                       help="краевые числовые значения (значение-1, часто -1) "
                            "в кейсах; по умолчанию только представимые")
    p_gen.add_argument("--all-values", action="store_true",
                       help="снять лимиты количества значений на свойство "
                            "в том числе для форм")
    p_gen.add_argument("--include-default", action="store_true",
                       help="включить значения по умолчанию в формы и gen variants")
    p_gen.add_argument("--platform-cases", action="store_true",
                       help="gen matrix: различать детей по владельцу, учесть "
                            "отказы платформы и записать явные значения свойств")
    p_gen.add_argument("--body",
                       help="кейс одного тела, например ObjectModule")
    p_gen.add_argument("--verify", action="store_true",
                       help="доказать набор платформой и записать manifest.json")
    p_gen.add_argument("--work", type=Path,
                       help="рабочий каталог доказательства (по умолчанию scratch/verify/<набор>)")
    p_gen.add_argument("--ram", action="store_true",
                       help="сборка/проверка на RAM-диске (для pair только "
                            "с --verify); в --dst только .cf, платформенные "
                            "XML и манифесты после успеха")
    p_gen.add_argument("--keep-work", action="store_true",
                       help="не удалять рабочий каталог после доказательства")
    p_gen.add_argument("--verify-report-type", choices=("Brief", "Full"),
                       default="Full",
                       help="формат отчёта /CompareCfg при --verify для пар")
    p_gen.add_argument("--ibcmd", type=Path)
    p_gen.add_argument("--designer", type=Path)
    p_gen.add_argument("--no-helpers", action="store_true",
                       help="не добавлять служебные объекты (update_dbcfg)")
    p_gen.add_argument("--no-forms", action="store_true",
                       help="не добавлять варианты элементов форм")
    p_gen.add_argument("--form-limit", type=int, default=argparse.SUPPRESS,
                       help="значений на свойство формы (matrix и combine: 2, "
                            "при --all-values без ограничения)")
    p_gen.add_argument("--kinds", nargs="*", default=None,
                       help="устаревший список видов для combine; используйте --kind")
    p_gen.add_argument("--config-name", default="Конфигурация")
    p_gen.add_argument(
        "--languages", default=None,
        help="коды языков через запятую, например ru,en или ru,en,ro "
             "(по умолчанию ru)")
    p_gen.add_argument("--compatibility",
                       help="режим совместимости конфигурации, например Version8_3_27")
    p_gen.add_argument("--object", action="append",
                       help="Kind:Name для gen config (можно несколько)")
    p_gen.add_argument("--purpose", choices=("Patch", "Customization", "AddOn"),
                       default="Customization",
                       help="назначение расширения для gen extension")
    p_gen.add_argument("--prefix", default="Расш_",
                       help="префикс имён собственных объектов для gen extension")
    p_gen.add_argument("--base-dir", type=Path,
                       help="каталог XML-выгрузки базовой конфигурации для UUID в gen extension")
    p_gen.add_argument("--no-keep-mapping", action="store_true",
                       help="KeepMappingToExtendedConfigurationObjectsByIDs=false")
    p_gen.add_argument("--no-own", action="store_true",
                       help="не добавлять собственные объекты в gen extension")
    p_gen.add_argument("--mode", choices=("default", "matrix"),
                       default="default",
                       help="режим gen extension: default или matrix (все виды, PropertyState, события, 8.5.4)")
    p_gen.set_defaults(func=_cmd_gen)

    p_cf = sub.add_parser("cf", help="CF-контейнер: unpack/pack/info")
    p_cf.add_argument("what", choices=("unpack", "pack", "info"))
    p_cf.add_argument("file")
    p_cf.add_argument("target", nargs="?")
    p_cf.set_defaults(func=_cmd_cf)

    p_verify = sub.add_parser("verify", help="проверки на платформе")
    p_verify.add_argument("what", choices=("pair", "pairs", "corpus",
                                           "configs", "quick", "manifest"))
    p_verify.add_argument("--set", required=True, type=Path)
    p_verify.add_argument("--work", type=Path)
    p_verify.add_argument("--version")
    p_verify.add_argument("--xml-version", default=None)
    p_verify.add_argument("--ibcmd", type=Path)
    p_verify.add_argument("--designer", type=Path)
    p_verify.add_argument("--collection")
    p_verify.add_argument("--property")
    p_verify.add_argument("--name")
    p_verify.add_argument("--report", type=Path)
    p_verify.add_argument("--report-type", choices=("Brief", "Full"),
                          default="Brief",
                          help="формат отчёта /CompareCfg: Brief или Full")
    p_verify.add_argument("--language",
                          help="код языка сеанса /CompareCfg, en → /Len")
    p_verify.add_argument("--isolate", action="store_true")
    p_verify.add_argument("--merge", action="store_true",
                          help="дополнительно проверить /MergeCfg (инвариант I10)")
    p_verify.set_defaults(func=_cmd_verify)

    p_cov = sub.add_parser("coverage", help="карта покрытия по XDTO-модели",
                           parents=[source_parent])
    p_cov.add_argument("--version")
    p_cov.add_argument("--bin", type=Path)
    p_cov.add_argument("--json", type=Path, default=Path("out/coverage.json"))
    p_cov.add_argument("--reference", type=Path,
                       help="эталонная матрица (XML с маркерами) для сравнения")
    p_cov.add_argument("--set", type=Path,
                       help="покрытие по фактическому набору (manifest.json + Ext)")
    p_cov.add_argument("--markdown", type=Path)
    p_cov.set_defaults(func=_cmd_coverage)

    p_variants = sub.add_parser("coverage-variants", help="сверка вариантов с выгрузкой платформы")
    p_variants.add_argument("--version")
    p_variants.add_argument("--bin", type=Path)
    p_variants.add_argument("--pair", dest="pairs", nargs=2, type=Path, action="append",
                            required=True, metavar=("SOURCE", "EXPORT"),
                            help="каталоги исходных XML и выгрузки, можно повторять")
    p_variants.add_argument("--refusals", type=Path, help="CSV с отказами платформы")
    p_variants.add_argument("--dst", type=Path, default=Path("out/coverage-variants"))
    p_variants.add_argument("--strict", action="store_true",
                            help="код 1 при неполном покрытии, потере или неизвестной замене")
    p_variants.set_defaults(func=_cmd_coverage_variants)

    p_digest = sub.add_parser(
        "digest", help="хеш матрицы в памяти и сверка с эталоном",
        parents=[source_parent])
    p_digest.add_argument("--kind", action="append", default=[])
    p_digest.add_argument("--all", action="store_true")
    p_digest.add_argument("--limit", type=int)
    p_digest.add_argument("--file", type=Path,
                          default=Path("tests/fixtures/matrix_digest.json"))
    p_digest.add_argument("--write", action="store_true")
    p_digest.add_argument("--version")
    p_digest.add_argument("--bin", type=Path)
    p_digest.add_argument("--xml-version", default=None)
    p_digest.set_defaults(func=_cmd_digest)

    args = parser.parse_args(argv)
    if getattr(args, "xml_version", None) is None:
        args.xml_version = "2.20"
        if getattr(args, "version", None):
            from .model import versions

            args.xml_version = (versions.xml_version(args.version)
                                or args.xml_version)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
