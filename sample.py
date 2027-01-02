"""Сборка и проверка образца на Windows. Порядок запуска описан в SAMPLE.md."""

import argparse
from collections import Counter
import csv
import ctypes
import gzip
import hashlib
import json
import re
import subprocess
import tarfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from shutil import copyfile, copytree

import sample_forms
import sample_metadata
import sample_refusals
from xgen import cli, paths, versioning
from xgen.model import platform, versions
from xgen.model.xdto import XDToModel

VERSION = "8.3.27.2214"


def version():
    return versioning.sample_profile().get("platform_version", VERSION)


def profile_for(build):
    profile = json.loads((paths.DATA / "sample.json").read_text(encoding="utf-8"))
    if build != profile["platform_version"]:
        name = profile["profiles"].get(build)
        if not name:
            raise ValueError(f"Нет профиля образца для {build}")
        profile = json.loads((paths.DATA / name).read_text(encoding="utf-8"))
    if profile["platform_version"] != build or profile["xml_version"] != versions.xml_version(build):
        raise ValueError(f"Профиль не соответствует сборке {build}")
    profile["resilience"] = json.loads((paths.DATA / "sample/adopted.json").read_text(encoding="utf-8"))["objects"]
    return profile


def run(*args):
    if cli.main(list(map(str, args))):
        raise RuntimeError("Ошибка команды " + str(args[0]))


def generate(dst, kind, *flags):
    run("gen", "matrix", "--version", version(), "--xml-version", versioning.current(),
        "--xdto-source", "platform", "--kind", kind, "--all-values", "--platform-cases",
        "--dst", dst, *flags)


def native(folder, db, data, action, target=None, extension=None):
    args = [platform.ibcmd(version()), "infobase"]
    if action == "create":
        args += ["create", "--create-database", "--locale=ru_RU"]
    else:
        args += ["config", action, target]
    if extension:
        args.append("--extension=" + extension)
    args += ["--data=" + str(data), "--db-path=" + str(db)]
    log = folder / (action + "-" + db.name + ".log")
    start = time.monotonic()
    with log.open("xb") as out:
        with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out,
                              stderr=subprocess.STDOUT) as process:
            try:
                cpu = versioning.sample_profile().get("cpu")
                if cpu is not None:
                    handle = ctypes.c_void_p(int(process._handle))
                    if not ctypes.windll.kernel32.SetProcessAffinityMask(handle, ctypes.c_size_t(1 << cpu)):
                        raise ctypes.WinError()
                code = process.wait(timeout=600)
            except subprocess.TimeoutExpired:
                process.kill()
                code = "timeout"
            except BaseException:
                process.kill()
                raise
    with (folder / "proof.csv").open("a", encoding="utf-8", newline="") as f:
        csv.writer(f, delimiter=";").writerow(
            [action, db.name, process.pid, code, round(time.monotonic() - start, 3)])
    if code == "timeout":
        raise subprocess.TimeoutExpired(args, 600)
    if code:
        raise sample_refusals.NativeError(action, code, log)


def databases(folder, data):
    pair = folder / "db1", folder / "db2"
    for db in pair:
        native(folder, db, data, "create")
    return pair


def cycle(folder, pair, data, extension=None):
    first, second = pair
    cf = folder / ("sample.cfe" if extension else "sample.cf")
    native(folder, first, data, "import", folder / "src", extension)
    native(folder, first, data, "export", folder / "native", extension)
    native(folder, first, data, "save", cf, extension)
    native(folder, second, data, "load", cf, extension)
    native(folder, second, data, "export", folder / "again", extension)


def digest(folder):
    return {p.relative_to(folder): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


def independent_exports(root, trees, data):
    """Выгрузить каждый CF ещё раз в отдельной базе без импортов XML."""
    db = root / "main/db3"
    native(root / "main", db, data, "create")
    for folder in trees:
        cf = folder / "sample.cf"
        if cf.is_file():
            out = folder / "independent"
            out.mkdir()
            native(out, db, data, "load", cf)
            native(out, db, data, "export", out / "again")


def compare_exports(folder):
    files = digest(folder / "native")
    again = digest(folder / "again")
    if not files or files.keys() != again.keys():
        raise RuntimeError(f"Выгрузки различаются в {folder}")
    changed = {path for path in files if files[path] != again[path]}
    if versioning.sample_profile().get("zero_config_version_suffix") and (folder / "sample.cf").is_file():
        if again != digest(folder / "independent/again"):
            raise RuntimeError(f"Выгрузки из двух загрузок CF различаются в {folder}")
        info = Path("ConfigDumpInfo.xml")
        if changed == {info}:
            direct = (folder / "native" / info).read_bytes()
            expected = re.sub(rb'( configVersion="[0-9a-f]{32})[0-9a-f]{8}"', rb'\g<1>00000000"', direct)
            if expected == (folder / "again" / info).read_bytes():
                with (folder / "differences.tsv").open("x", encoding="utf-8") as report:
                    print(info, files[info], again[info], sep="\t", file=report)
                return files
    if changed:
        raise RuntimeError(f"Выгрузки различаются в {folder}")
    return files


def check(root, trees, refusal_path=None, full=None, timed_out=None, skipped=None):
    with (root / "files.tsv").open("x", encoding="utf-8") as report:
        for folder in trees:
            files = compare_exports(folder)
            with (folder / "native/Configuration.xml").open("rb") as stream:
                _, element = next(ET.iterparse(stream, events=("start",)))
                if element.get("version") != versioning.current():
                    raise RuntimeError(f"Неожиданный формат выгрузки в {folder}")
            for path, sha in sorted(files.items()):
                print((folder.relative_to(root) / path).as_posix(), sha, sep="\t", file=report)
    from xgen import coverage_variants

    for export in ("native", "again"):
        pairs = [(folder / "src", folder / export) for folder in trees]
        coverage_variants.report(full, pairs, root / "check" / export, refusal_path,
                                 complete=True, timed_out=timed_out, skipped=skipped)
    for name in ("variants.csv", "summary.md"):
        if (root / "check/native" / name).read_bytes() != (root / "check/again" / name).read_bytes():
            raise RuntimeError(f"Различаются отчёты {name}")
    with (root / "check/native/variants.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    if len(rows) != versioning.sample_profile()["variants"] or any(
            row["platform_version"] != version() or row["verdict"] == "not in the source"
            for row in rows):
        raise RuntimeError("Неполный набор исходных вариантов")

    def key(row):
        return tuple(row[k] for k in ("area", "type", "property", "value"))

    expected = {key(row) for row in versioning.sample_profile().get("variant_refusals", ())}
    if expected != {key(row) for row in rows if row["verdict"] == "refused"}:
        raise RuntimeError("Список отказов не совпал с отчётом")
    copyfile(root / "check/native/variants.csv", root / "variants.csv")
    return rows


def pack(root, trees):
    """Сжать все деревья каждой стороны одним потоком, без дат и имён владельцев."""
    for side in ("src", "native"):
        with (root / (side + ".tar.gz")).open("xb") as out, \
                gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=0) as gz, \
                tarfile.open(fileobj=gz, mode="w|") as archive:
            for folder in trees:
                for path in sorted((folder / side).rglob("*")):
                    if path.is_file() and path.name != "_manifest.json":
                        info = tarfile.TarInfo(path.relative_to(root).as_posix())
                        info.size = path.stat().st_size
                        with path.open("rb") as source:
                            archive.addfile(info, source)


def fill_examples(root):
    """Непустые комментарии по типам и связи с существующей константой."""
    from xgen import textio, values, xmlwrite

    seen = set()
    comment_xml = xmlwrite.element("Comment", values.text("Образец"))
    for path in sorted(root.rglob("*.xml")):
        if "Ext" in path.relative_to(root).parts:
            continue
        body = path.read_text(encoding="utf-8-sig")
        if "<Comment/>" not in body:
            continue
        changed = body
        for owner in ET.fromstring(body).iter():
            props = owner.find("{*}Properties")
            if props is None:
                continue
            kind = owner.tag.split("}")[-1]
            comment = props.find("{*}Comment")
            if comment is None or comment.text or kind in seen:
                continue
            seen.add(kind)
            changed = changed.replace("<Comment/>", comment_xml)
        if changed != body:
            # Повторная нормализация убрала бы явные значения двоичного хранения.
            path.write_bytes(textio.encode_xml(changed))

    ref = "Constant.Константа_UpdateDBCfg"
    link = dict(inner=values.fragment("choice_parameter_link", name="Отбор.Владелец",
                                      path=ref, change="Clear"))
    by_type = dict(inner=values.fragment("type_link", path=ref, item="0"))
    for kind in ("Constant", "CommonAttribute"):
        path = root / (kind + "s") / (kind + "_Base.xml")
        text = xmlwrite.write_in_properties(path.read_text(encoding="utf-8-sig"),
                                           "ChoiceParameterLinks", link)
        textio.write_xml(path, xmlwrite.write_in_properties(text, "LinkByType", by_type))
    field = min(root.glob("ExternalDataSources/*/Cubes/*/DimensionTables/*.xml"))
    text = field.read_text(encoding="utf-8-sig")
    if "<ChoiceParameterLinks/>" not in text:
        raise ValueError(field)
    textio.write_xml(field, text.replace("<ChoiceParameterLinks/>",
                                         xmlwrite.element("ChoiceParameterLinks", link), 1))
    form = min(root.glob("DataProcessors/*/Forms/*.xml"))
    textio.write_xml(form, xmlwrite.write_in_properties(
        form.read_text(encoding="utf-8-sig"), "ExtendedPresentation", values.local("Образец")))


def root_specs():
    from xgen import values
    from xgen.cases import configuration

    model = XDToModel.from_source(version())
    with values.use_all_values(True), versioning.use_model(model):
        return {c["name"]: c["overrides"] for c in configuration.specs(model, limit=None, bodies=False)}


def filled_root(src, cases, specs, indices, profile=None, rename=None):
    """Общие адресаты позволяют проверить несколько разных свойств в одном корне."""
    from xgen import textio, values
    from xgen.cases import variants

    changes = [item for i in indices for item in specs[cases[i]["name"]]]
    if profile:
        changes.extend([
            {"property": "Synonym", "value": values.local("Образец")},
            {"property": "Content", "value": values.item("Constant.Константа_Конфигурация")},
            {"property": "RequiredMobileApplicationPermissions", "value": {"inner": profile["permission"]}},
        ])
    path = src / "Configuration.xml"
    text = values.apply_overrides(path.read_text(encoding="utf-8-sig"), changes)
    for source, target in (rename or {}).items():
        text = variants.use_alias(text, target, {target: source})
    textio.write_xml(path, text)


def prepare_small(roots, root):
    doc = json.loads((roots / "_manifest.json").read_text(encoding="utf-8"))
    profile = versioning.sample_profile()
    cases = doc["cases"]
    if [len(cases), len(doc["extensions"])] != profile["root_counts"]:
        raise ValueError("Изменился состав вариантов корня")
    selected = [cases[i] for i in profile["cases"]]
    specs = root_specs()
    small = root / "small"
    refused = {(r["property"], r["value"]): n
               for n, r in enumerate(profile.get("variant_refusals", ()))
               if r["area"] == "md" and r["type"] == "Configuration"}
    batch = selected + doc["extensions"] + [cases[profile["standalone"]]]
    for index, case in enumerate(batch):
        # Сохраняем номер пробы и при отказе в середине списка.
        number = refused.get((case["property"], case["value"]))
        if number is not None:
            copytree(roots / case["name"], root / "refused" / str(number) / "src")
            continue
        src = small / f"{index:02}" / "src"
        copytree(roots / case["name"], src)
        if index == len(selected) + len(doc["extensions"]):
            filled_root(src, cases, specs, profile["filled"], profile)
        elif index < len(selected):
            key = str(profile["cases"][index])
            group = profile.get("groups", {}).get(key)
            rename = profile.get("rename", {}).get(key)
            if group or rename:
                filled_root(src, cases, specs, group or [], rename=rename)

    if profile.get("resilience"):
        from xgen.cases import sample_extensions

        sample_extensions.build(small, XDToModel.from_source(version()), profile["resilience"], len(batch))


def additional_trees(root):
    # Автономная конфигурация должна остаться последней среди CF.
    return [*sorted(root.glob("extra/*")), *sorted(root.glob("small/*"))]


def run_small(root, data, model=None):
    work = root / "small-db"
    work.mkdir()
    pair = databases(work, data)
    refused = sample_refusals.check(native, root, data,
                                   versioning.sample_profile().get("variant_refusals", ()))
    if model is not None:
        sample_refusals.composites(native, root, pair[0], data, model)
    for folder in additional_trees(root):
        cycle(folder, pair, data, sample_refusals.extension(folder / "src"))
    return refused


def form_controls(root, rows, mode):
    """Одинаковые владельцы и UUID форм. Меняем только проверяемое свойство."""
    from xgen import textio, values, xmlwrite
    from xgen.commands import combine

    dst = root / mode / "src"
    objects, probes = [], []
    for row in rows:
        if row["area"] != "form" or row["verdict"] not in (
                "lost", "omitted, default not in the model"):
            continue
        kind, prop = row["type"], row["property"]
        pair, relative = row["place"].split("/", 1)
        path = Path(relative)
        if pair != "1" or path.parts[0] != "Catalogs":
            raise ValueError(row["place"])
        owner = Path(*path.parts[:2])
        objects.append(("Catalog", owner.name))
        copytree(root / "src" / owner, dst / owner)
        copyfile(root / "src" / owner.with_suffix(".xml"), dst / owner.with_suffix(".xml"))
        form = (dst / path).parents[1].with_suffix(".xml")
        uid = ET.parse(form).find("{*}Form").get("uuid")
        other = next((item["value"] for item in rows if item["type"] == kind
                      and item["area"] == "form" and item["property"] == prop
                      and item["value"] and item["verdict"] == "written"), "")
        probes.append((kind, prop, row["value"], other, uid + ".0"))
        if mode != "full":
            text = (dst / path).read_text(encoding="utf-8-sig")
            (start, end), = xmlwrite.blocks(text, prop)
            value = xmlwrite.element(prop, values.text(other)) if other and mode == "other" else ""
            textio.write_xml(dst / path, text[:start] + value + text[end:])
    combine._configuration(dst, objects, XDToModel.from_source(version()), versioning.current())
    return probes


def prove(root, data, rows):
    """Записать SHA-256 распакованных тел форм, без служебных записей контейнера."""
    from xgen import cf
    from xgen.cf import container

    db = root / "controls"
    native(root, db, data, "create")
    bodies = []
    for mode in ("full", "bare", "other"):
        probes = form_controls(root, rows, mode)
        folder = root / mode
        native(folder, db, data, "import", folder / "src")
        native(folder, db, data, "save", folder / "sample.cf")
        bodies.append(cf.parse_file(str(folder / "sample.cf")))
    # В большом CF оглавление занимает несколько страниц. Ссылки на следующую
    # страницу отсчитываются от начала контейнера после префикса.
    raw = (root / "sample.cf").read_bytes()
    fmt, offset = cf.detect_format(raw)
    main = container._parse_container(raw[offset:], fmt, 0)
    with (root / "controls.csv").open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["type", "property", "value", "control", "body", "full", "bare", "other"])
        for probe in probes:
            if main[probe[-1]] != bodies[0][probe[-1]]:
                raise RuntimeError("Контроль отличается от основной формы " + probe[-1])
            full, bare, other = (tree[probe[-1]] for tree in bodies)
            writer.writerow([*probe, *(hashlib.sha256(body).hexdigest() for body in (full, bare, other))])
            if full != bare or (probe[3] and full == other):
                raise RuntimeError(f"Не подтвердилась проверка тела формы для {probe[0]}.{probe[1]}")


def run_predefined(root, data, full, trees, retry=False):
    """Сначала проверить выделенные наборы, затем оставшиеся пары."""
    folder = root / "predefined"
    pair = databases(folder, data)
    for src in sorted(folder.glob("*/src"), key=lambda p: p.parent.name):
        cycle(src.parent, pair, data)
        trees.append(src.parent)
    if (folder / "src").is_dir():
        sources = sample_forms.residual_sources(root, full)
        # В каркасе формы есть и другие дочерние теги.
        pending = {key: sources[key] for key in sorted(sample_forms.stalled_pairs())}
        if not retry:
            print("Пропущены пары из data/sample/stalled.json (--retry-stalled для проверки):")
            print(", ".join(f"{kind}.{name}" for _, kind, name, _ in pending))
            return pending
        try:
            cycle(folder, pair, data)
        except subprocess.TimeoutExpired as error:
            if "import" not in error.cmd:
                raise
            return pending
        trees.append(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dst", type=Path)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--version", default=VERSION, help="Сборка платформы")
    parser.add_argument("--retry-stalled", action="store_true",
                        help="Импортировать также группу пар, которые раньше не уложились в 600 с")
    parser.add_argument("--cpu", type=int, help="Номер логического процессора для ibcmd, начиная с нуля")
    args = parser.parse_args()
    try:
        profile = profile_for(args.version)
    except ValueError as error:
        parser.error(str(error))
    if args.cpu is not None:
        if not 0 <= args.cpu < ctypes.sizeof(ctypes.c_size_t) * 8:
            parser.error("Номер процессора вне диапазона маски")
        allowed, system = ctypes.c_size_t(), ctypes.c_size_t()
        if not ctypes.windll.kernel32.GetProcessAffinityMask(
                ctypes.c_void_p(-1), ctypes.byref(allowed), ctypes.byref(system)):
            raise ctypes.WinError()
        if not allowed.value & (1 << args.cpu):
            parser.error("Процессор недоступен для этого запуска")
        profile["cpu"] = args.cpu
    with versioning.use_sample(profile):
        rows = build(args.dst.resolve(), args.data.resolve(), args.retry_stalled)
    counts = Counter(row["verdict"] for row in rows)
    print(f"Отчёт для {args.version} — {args.dst / 'variants.csv'}")
    if counts["not checked"] or counts["skipped"] or counts["timeout"]:
        print(f"Проверка неполная. Без загрузки EPF и ERF — {counts['not checked']} ключей. "
              f"Пропущено пар — {counts['skipped']}. Без ответа за 600 с в группе — {counts['timeout']}.")
        return 1
    return 0


def build(root, data, retry=False):
    platform.ibcmd(version())
    root.mkdir(parents=True)
    generate(root / "src", "all", "--include-default", "--bodies")
    fill_examples(root / "src")
    generate(root / "roots", "Configuration")
    prepare_small(root / "roots", root)
    model = XDToModel.from_source(version())
    full = sample_forms.complete(model)
    sample_forms.prepare(root, model, full)
    with versioning.use_model(model):
        sample_metadata.build(root / "extra", root / "src", root / "roots", model)
        sample_metadata.native_examples(root / "src", model)
    work = root / "main"
    work.mkdir()
    cycle(root, databases(work, data), data)
    refusal_path = run_small(root, data, model)
    trees = [root, *additional_trees(root)]
    pending = run_predefined(root, data, full, trees, retry)
    if versioning.sample_profile().get("zero_config_version_suffix"):
        independent_exports(root, trees, data)
    rows = check(root, trees, refusal_path, full, timed_out=pending if retry else None,
                 skipped=None if retry else pending)
    pack(root, trees)
    # Контроли тел привязаны к основной матрице и её CF.
    from xgen import coverage_variants
    rules = json.loads((paths.DATA / "coverage_variants.json").read_text(encoding="utf-8"))
    previous, *_ = coverage_variants._catalog(model, rules)
    prove(root, data, [row for row in rows if row["place"].startswith("1/Catalogs/")
                       and tuple(row[k] for k in coverage_variants.FIELDS) in previous])
    return rows


if __name__ == "__main__":
    raise SystemExit(main())
