"""Сборка и проверка образца на Windows. Порядок запуска описан в SAMPLE.md."""

import argparse
import csv
import ctypes
import gzip
import hashlib
import json
import subprocess
import tarfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from shutil import copyfile, copytree

from xgen import cli
from xgen.model import platform

VERSION = "8.3.27.2214"


def run(*args):
    if cli.main(list(map(str, args))):
        raise RuntimeError("Ошибка команды " + str(args[0]))


def generate(dst, kind, *flags):
    run("gen", "matrix", "--version", VERSION, "--xml-version", "2.20",
        "--xdto-source", "platform", "--kind", kind, "--all-values", "--platform-cases",
        "--dst", dst, *flags)


def native(folder, db, data, action, target=None, extension=None):
    args = [platform.ibcmd(VERSION), "infobase"]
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
                if not ctypes.windll.kernel32.SetProcessAffinityMask(
                        ctypes.c_void_p(int(process._handle)), 1):
                    raise ctypes.WinError()
                code = process.wait(timeout=600)
            except BaseException:
                process.kill()
                raise
    with (folder / "proof.csv").open("a", encoding="utf-8", newline="") as f:
        csv.writer(f, delimiter=";").writerow(
            [action, db.name, process.pid, code, round(time.monotonic() - start, 3)])
    if code:
        raise RuntimeError(f"Ошибка ibcmd ({code}), журнал {log}")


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


def check(root, trees):
    with (root / "files.tsv").open("x", encoding="utf-8") as report:
        for folder in trees:
            files = digest(folder / "native")
            if not files or files != digest(folder / "again"):
                raise RuntimeError(f"Выгрузки различаются в {folder}")
            for path, sha in sorted(files.items()):
                print((folder.relative_to(root) / path).as_posix(), sha, sep="\t", file=report)
    for export in ("native", "again"):
        pairs = [arg for folder in trees for arg in ("--pair", folder / "src", folder / export)]
        run("coverage-variants", "--version", VERSION, "--dst", root / "check" / export, *pairs)
    for name in ("variants.csv", "summary.md"):
        if (root / "check/native" / name).read_bytes() != (root / "check/again" / name).read_bytes():
            raise RuntimeError(f"Различаются отчёты {name}")
    with (root / "check/native/variants.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    if len(rows) != 6551 or any(row["verdict"] == "not in the source" for row in rows):
        raise RuntimeError("Неполный набор исходных вариантов")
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


def filled_root(src, cases, profile):
    """В отдельной конфигурации проверяем непустые значения при тех же адресатах."""
    from xgen import textio, values, versioning
    from xgen.cases import configuration
    from xgen.model.xdto import XDToModel

    model = XDToModel.from_source(VERSION)
    with values.use_all_values(True), versioning.use("2.20"), versioning.use_model(model):
        specs = {c["name"]: c for c in configuration.specs(model, limit=None, bodies=False)}
    changes = []
    for i in profile["filled"]:
        changes.extend(specs[cases[i]["name"]]["overrides"])
    changes.extend([
        {"property": "Synonym", "value": values.local("Образец")},
        {"property": "Content", "value": values.item("Constant.Константа_Конфигурация")},
        {"property": "RequiredMobileApplicationPermissions", "value": {"inner": profile["permission"]}},
    ])
    path = src / "Configuration.xml"
    textio.write_xml(path, values.apply_overrides(path.read_text(encoding="utf-8-sig"), changes))


def prepare_small(roots, root):
    from xgen import paths

    doc = json.loads((roots / "_manifest.json").read_text(encoding="utf-8"))
    profile = json.loads((paths.DATA / "sample.json").read_text(encoding="utf-8"))
    cases = doc["cases"]
    if len(cases) != 163 or len(doc["extensions"]) != 21:
        raise ValueError("Изменился состав вариантов корня")
    selected = [cases[i] for i in profile["cases"]]
    small = root / "small"
    for index, case in enumerate(selected + doc["extensions"] + [cases[profile["standalone"]]]):
        src = small / f"{index:02}" / "src"
        copytree(roots / case["name"], src)
        if index == len(selected) + len(doc["extensions"]):
            filled_root(src, cases, profile)


def run_small(root, data):
    work = root / "small-db"
    work.mkdir()
    pair = databases(work, data)
    for folder in sorted((root / "small").iterdir()):
        xml = ET.parse(folder / "src/Configuration.xml")
        props = xml.find("./{*}Configuration/{*}Properties")
        extension = None
        if props.find("{*}ConfigurationExtensionPurpose") is not None:
            extension = props.findtext("{*}Name")
        cycle(folder, pair, data, extension)


def form_controls(root, rows, mode):
    """Одинаковые владельцы и UUID форм. Меняем только проверяемое свойство."""
    from xgen import textio, values, xmlwrite
    from xgen.commands import combine
    from xgen.model.xdto import XDToModel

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
    combine._configuration(dst, objects, XDToModel.from_source(VERSION))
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dst", type=Path)
    parser.add_argument("--data", type=Path, required=True)
    args = parser.parse_args()
    platform.ibcmd(VERSION)
    root = args.dst.resolve()
    data = args.data.resolve()
    root.mkdir(parents=True)
    generate(root / "src", "all", "--include-default", "--bodies")
    fill_examples(root / "src")
    generate(root / "roots", "Configuration")
    prepare_small(root / "roots", root)
    work = root / "main"
    work.mkdir()
    cycle(root, databases(work, data), data)
    run_small(root, data)
    trees = [root, *sorted((root / "small").iterdir())]
    rows = check(root, trees)
    pack(root, trees)
    prove(root, data, rows)


if __name__ == "__main__":
    main()
