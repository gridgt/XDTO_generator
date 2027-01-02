"""Повторные пробы отказов. Сообщение читаем только из журнала текущего запуска."""

import csv
import json
import xml.etree.ElementTree as ET

import sample_metadata
from xgen import textio, values, versioning
from xgen.cases import configuration, eds, variants
from xgen.coverage_variants import FIELDS


class NativeError(RuntimeError):
    def __init__(self, action, code, log):
        super().__init__(f"Ошибка ibcmd ({code}), журнал {log}")
        self.action = action
        self.log = log


def extension(src):
    props = ET.parse(src / "Configuration.xml").find("./{*}Configuration/{*}Properties")
    if props.find("{*}ConfigurationExtensionPurpose") is not None:
        return props.findtext("{*}Name")
    return None


def _message(path):
    raw = path.read_bytes()
    try:
        log = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        log = raw.decode("cp866")
    lines = [s.removeprefix("[ERROR] ").strip() for s in log.splitlines() if s.startswith("[ERROR] ")]
    if not lines:
        raise RuntimeError(f"Нет сообщения платформы в {path}")
    return lines


def try_one(native, folder, db, data, row):
    """Отказ при экспорте проверяется только после успешного импорта."""
    src = folder / "src"
    ext = extension(src)
    target = row.get("action", "import")
    try:
        native(folder, db, data, "import", src, ext)
        if target == "export":
            native(folder, db, data, "export", folder / "native", ext)
    except NativeError as error:
        if error.action != target:
            raise
        lines = _message(error.log)
        # Начало сообщения XDTO содержит абсолютный путь к исходному файлу.
        expected = row["message"]
        for line in lines:
            if line == expected or line.endswith((". " + expected, " - " + expected)):
                return line
        raise RuntimeError(f"Изменился отказ в {error.log}: {lines[0]}") from error
    raise RuntimeError(f"Платформа приняла вариант в {folder}")


def check(native, root, data, rows):
    """Сверить все отказы до публикации CSV, включая исходное значение."""
    if not rows:
        return None
    results = []
    for index, row in enumerate(rows):
        folder = root / "refused" / str(index)
        kind, prop, value = (row[k] for k in FIELDS[1:])
        if row["area"] == "form":
            path, = (folder / "src").glob("Catalogs/*/Forms/*/Ext/Form.xml")
            node = ET.parse(path).find("./{*}ChildItems/{*}" + kind)
        else:
            path = folder / "src/Configuration.xml"
            node = ET.parse(path).find(f"./{{*}}{kind}/{{*}}Properties")
        if node is None or node.findtext("{*}" + prop) != value:
            raise RuntimeError(f"Нет исходного значения {kind}.{prop}={value} в {path}")
        # Импорт старого режима совместимости меняет базу даже при отказе экспорта.
        db = folder / "db"
        native(folder, db, data, "create")
        message = try_one(native, folder, db, data, row)
        message = message.replace(str(folder), folder.relative_to(root).as_posix())
        results.append([versioning.sample_profile()["platform_version"], *(row[k] for k in FIELDS), message])
    path = root / "refusals.csv"
    with path.open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out, delimiter=";")
        writer.writerow(["platform_version", *FIELDS, "message"])
        writer.writerows(results)
    return path


def composites(native, root, db, data, model):
    """Составные типы дают отдельные пробы, но не новые ключи перечислений."""
    version = versioning.sample_profile()["platform_version"]
    manifest = json.loads((root / "src/_manifest.json").read_text(encoding="utf-8"))
    missing = {i["name"] for i in manifest["excluded"] if i.get("kind") == "ExternalDataSource"
               and "value" in i}
    with values.use_all_values(True), versioning.use_model(model):
        rules = variants.platform_rules(model, version)
        for spec in eds.specs(model, rules):
            refusal = eds.refusal(spec, version)
            if not refusal:
                continue
            name = spec["name"]
            missing.remove(name)
            folder = root / "composite" / name[-12:]
            src = folder / "src"
            text, files = eds.render(name, spec)
            textio.write_xml(src / "ExternalDataSources" / (name + ".xml"), text)
            configuration.write_root_files(src / "ExternalDataSources" / name, files)
            sample_metadata.with_helpers(src, [("ExternalDataSource", name)], model)
            try_one(native, folder, db, data, {"message": refusal["reason"]})
    if missing:
        raise RuntimeError(f"Не проверены отказы по составным типам: {sorted(missing)}")
