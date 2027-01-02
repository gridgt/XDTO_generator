"""Варианты XDTO и результат их проверки по нативной выгрузке."""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import NamedTuple

from . import form_model, paths, variant_xml
from .errors import XgenError

UNDECLARED = "omitted, default not in the model"
VERDICTS = ("written", "empty only", "default", UNDECLARED, "changed", "lost",
            "refused", "not in the source")
EXTRA_VERDICTS = ("element missing", "not checked", "skipped", "timeout")
FIELDS = ("area", "type", "property", "value")


def _catalog(model, rules, *, complete=False):
    fm = model.form_model
    if not fm:
        raise XgenError(model.form_model_error or "Нет модели форм платформы")
    profile = form_model.profile()["model"]
    removed = {} if complete else profile.get("removed_enum_values", {})
    extra = () if complete else rules["extra_excluded_pairs"].get(fm.get("platform_version"), [])
    excluded = Counter(fm.get("excluded", {}))
    excluded.setdefault("form", fm.get("ignored_count", 0))
    variants = set()
    declared = {}
    booleans = set()

    def add(area, kind, prop, typ, enums):
        values = ("true", "false") if typ == "boolean" else enums.get(typ, ())
        if not complete and area == "md" and kind in rules["service_kinds"]:
            excluded["service"] += 1
            excluded["service_values"] += len(values)
            return
        if not complete and prop in rules["extension_only"]:
            excluded["extension"] += 1
            excluded["extension_values"] += len(values)
            return
        key = (area, kind, prop)
        if typ == "boolean":
            booleans.add(key)
        if not complete and area == "md" and typ == "ExternalProperty":
            excluded["body"] += 1
        elif area == "md" and kind + "." + prop in extra:
            excluded["extra"] += 1
        else:
            variants.add((*key, ""))
        for value in values:
            if not value:
                excluded["empty"] += 1
            elif value in removed.get(typ, ()):
                excluded["removed"] += 1
            else:
                variants.add((*key, value))

    for kind, props in model.kinds.items():
        for prop in props:
            add("md", kind, prop.name, prop.type_name, model.enums)
    enums = {**model.enums, **fm["enums"]}
    kinds = {item["element"]: item["properties"] for item in fm["kinds"]}
    kinds["Form"] = fm["root_properties"]
    for kind, props in kinds.items():
        for prop in props:
            add("form", kind, prop["name"], prop["type"], enums)
            if prop.get("default") is not None and not prop.get("inferred_default"):
                declared["form", kind, prop["name"]] = prop["default"]
    return variants, excluded, set(kinds), declared, booleans


def _refusals(path, variants, version):
    result = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f, delimiter=";", strict=True)
        if not set((*FIELDS, "message")).issubset(rows.fieldnames or ()):
            raise XgenError("Для отказов нужны столбцы area;type;property;value;message")
        for row in rows:
            if row.get("platform_version") and row["platform_version"] != version:
                continue
            key = tuple(row[k] for k in FIELDS)
            if key not in variants or not (row["message"] or "").strip() or None in row:
                raise XgenError("Ошибка в списке отказов, строка %d — %s" % (rows.line_num, key))
            result.setdefault(key, ("refused", path.name, row["message"]))
    return result


def _replacements(version):
    observations = form_model.profile().get("cases", {}).get("export_observations", ())
    return {("form", kind, rule["property"], value): target
            for sample in observations if version and sample["platform_version"] == version
            for rule in sample.get("changed", ()) for kind in rule["kinds"]
            for value, target in rule["values"].items()}


def _observe(variants, observations, booleans, replacements):
    # На каждый исход храним число мест и один пример, даже если совпадение уже есть.
    seen = defaultdict(dict)
    bare = {}
    controls = defaultdict(dict)
    domains = defaultdict(set)
    for area, kind, name, value in variants:
        if value:
            domains[area, kind].add(name)

    for area, kind, source, native, place, identity, missing in observations:
        if native is not None:
            for name in domains[area, kind] - source.keys() - native.keys():
                prop = (area, kind, name)
                bare[prop] = min(place, bare.get(prop, place))
        for name, nodes in source.items():
            prop = (area, kind, name)
            pair = (*prop, "")
            if pair not in variants and name not in domains[area, kind]:
                continue
            returned = native.get(name) if native is not None else None
            if prop in booleans:
                variant_xml.normalize_boolean(nodes)
                variant_xml.normalize_boolean(returned or ())
            value = variant_xml.scalar(nodes)
            key = (*prop, value) if value and (*prop, value) in variants else pair
            if native is None:
                status, reason = missing
            else:
                status, reason = variant_xml.compare(nodes, returned)
            if status == "written" and key[-1]:
                controls[prop][value] = min(place, controls[prop].get(value, place))
            known = (status == "changed" and key in replacements
                     and len(nodes) == len(returned) == 1
                     and not len(nodes[0]) and not len(returned[0])
                     and nodes[0].attrib == returned[0].attrib
                     and returned[0].text == replacements[key])
            result = status, variant_xml.empty(nodes), known
            example = place, identity, reason
            count, first = seen[key].get(result, (0, example))
            seen[key][result] = count + 1, min(first, example)
    return seen, controls, bare


def _omission(key, declared, controls, bare):
    prop, value = key[:3], key[-1]
    reason = "Элемент вернулся без свойства. "
    if key[0] == "md":
        return "lost", "У объекта метаданных пропало свойство"
    if not value:
        return "lost", reason + "Нет сохранённого примера"
    if prop not in declared:
        return UNDECLARED, reason + "В модели нет явного умолчания"
    if declared[prop] != value:
        return "lost", reason + "В модели другое умолчание — " + declared[prop]
    if prop not in bare:
        return "lost", reason + "Нет примера без свойства и на входе, и в выгрузке"
    other = sorted(controls[prop].keys() - {value})
    if not other:
        return "lost", reason + "Нет другого сохранённого значения"
    reason += "Свойство отсутствует в обоих XML в %s. " % bare[prop]
    reason += "Сохранилось значение %s в %s" % (other[0], controls[prop][other[0]])
    return "default", reason


class _Row(NamedTuple):
    verdict: str
    place: str
    reason: str
    proven: str
    lost_count: int
    changed_count: int
    known_changes: int
    undeclared_count: int
    first_difference: str
    element_missing_count: int

    def fails(self):
        if self.changed_count > self.known_changes:
            return True
        return self.verdict != "refused" and (
            self.verdict in ("lost", "empty only", "not in the source", UNDECLARED, *EXTRA_VERDICTS)
            or self.lost_count > 0 or self.element_missing_count > 0 or self.undeclared_count > 0)


def _resolve(variants, evidence, refused, declared):
    # Контроль может встретиться позже. Учитываем результат и у значения, и у пары.
    seen, controls, bare = evidence
    priority = ("written", "empty only", "changed", "default", UNDECLARED, "lost", *EXTRA_VERDICTS)
    best = {}
    proven = defaultdict(set)
    counts = defaultdict(Counter)
    differences = {}
    for key, outcomes in seen.items():
        pair = (*key[:3], "")
        for (status, empty, known), (count, (place, identity, reason)) in outcomes.items():
            if status in ("written", "empty only"):
                proven[pair].add("empty" if empty else "nonempty")
            elif status == "omitted":
                if key[0] == "md" and empty:
                    status, reason = "empty only", "Платформа опустила пустое свойство метаданных"
                else:
                    status, reason = _omission(key, declared, controls, bare)
            sample = (empty, priority.index(status), place, reason)
            for target in {key, pair}:
                best[target] = min(sample, best.get(target, sample))
                counts[target][status] += count
                if known:
                    counts[target]["known"] += count
                if status in ("lost", "element missing", "changed", UNDECLARED):
                    example = (status == UNDECLARED, known, place, identity, reason)
                    differences[target] = min(example, differences.get(target, example))
    for key in sorted(variants):
        verdict, place, reason = "not in the source", "", "В исходных XML нет примера"
        if key in best:
            _, n, place, reason = best[key]
            verdict = priority[n]
        if key in refused and verdict in ("lost", "element missing", "not in the source"):
            verdict, place, reason = refused[key]
        matches = ",".join(sorted(proven.get(key, ())))
        if matches == "empty" and verdict != "empty only":
            reason += ". Совпало только пустое значение"
        group = counts[key]
        example = " ".join(differences[key][2:]) if key in differences else ""
        yield key, _Row(verdict, place, reason, matches, group["lost"], group["changed"],
                        group["known"], group[UNDECLARED], example, group["element missing"])


def _markdown(rows, excluded, version):
    verdicts = VERDICTS + tuple(v for v in EXTRA_VERDICTS if any(r.verdict == v for r in rows.values()))
    empty = sum(row.proven == "empty" for row in rows.values())
    mixed = sum(row.verdict == "written" and (row.lost_count + row.element_missing_count + row.changed_count > 0)
                for row in rows.values())
    lines = ["# Варианты XDTO " + version, "", "Всего вариантов — %d." % len(rows),
             "Пар, у которых совпало только пустое значение, — %d." % empty,
             "Строк written с потерями или заменами в других местах — %d." % mixed, "",
             "## Исключения", "", "| Причина | Пары | Значения |", "|---|---:|---:|"]
    for group, reason in (
        ("service", "Служебные виды"),
        ("extension", "Только для расширений"),
        ("attribute", "XML-атрибуты и идентификаторы элементов форм"),
        ("complex", "Свойства форм без простого представления значения"),
        ("form", "Свойства форм, которые платформа не выгружает"),
        ("body", "Внешние тела (ExternalProperty)"),
        ("extra", "Пары без примеров в исходном замере, значения оставлены"),
    ):
        lines.append("| %s | %d | %d |" % (reason, excluded[group], excluded[group + "_values"]))
    lines.append("| Значения, которые платформа не принимает (профиль форм) | 0 | %d |"
                 % excluded["removed"])
    lines.append("| Пустые значения перечислений, поле value занято парой | 0 | %d |"
                 % excluded["empty"])
    for area, title in (("md", "Метаданные"), ("form", "Элементы форм")):
        counts = defaultdict(Counter)
        for (section, kind, _, value), row in rows.items():
            if section == area:
                counts[kind]["Значения" if value else "Пары"] += 1
                counts[kind][row.verdict] += 1
        lines += ["", "## " + title, "", "| Тип | Пары | Значения | " + " | ".join(verdicts) + " |",
                  "|---|" + "---:|" * (2 + len(verdicts))]
        total = sum(counts.values(), Counter())
        for name, group in [*sorted(counts.items()), ("Итого", total)]:
            numbers = [str(group[key]) for key in ("Пары", "Значения", *verdicts)]
            lines.append("| %s | %s |" % (name, " | ".join(numbers)))
    unknown = [key for key, row in rows.items() if key[-1] and row.undeclared_count]
    if unknown:
        lines += ["", "## Пропуски без явного умолчания в модели", ""]
        lines.append("Значений с пропусками — %d. В скобках указан итог по значению." % len(unknown))
        for key in unknown:
            _, kind, name, value = key
            lines.append("- `%s.%s = %s` (%s)" % (kind, name, value, rows[key].verdict))
    return "\n".join(lines) + "\n"


def report(model, pairs, dst: Path, refusals=None, *, complete=False, timed_out=None, skipped=None):
    """Записать оба отчёта и вернуть счётчики и признак ошибки строгой проверки."""
    for target in (dst / "variants.csv", dst / "summary.md"):
        if target.is_symlink() or (refusals and target.exists() and target.samefile(refusals)):
            raise XgenError("Небезопасный путь отчёта %s" % target)
    rules = json.loads((paths.DATA / "coverage_variants.json").read_text(encoding="utf-8"))
    variants, excluded, kinds, declared, booleans = _catalog(model, rules, complete=complete)
    version = model.form_model.get("platform_version") or ""
    refused = _refusals(refusals, variants, version) if refusals else {}
    bodies = None
    if complete:
        bodies = {kind: [p.name for p in props if p.type_name == "ExternalProperty"]
                  for kind, props in model.kinds.items()}
    evidence = _observe(variants, variant_xml.observations(pairs, kinds, bodies), booleans,
                        _replacements(version))
    rows = dict(_resolve(variants, evidence, refused, declared))
    for sources, verdict, reason in (
        (skipped, "skipped", "Импорт группы пропущен по списку. Для проверки нужен --retry-stalled"),
        (timed_out, "timeout", "Импорт группы не завершился за 600 с. Результат отдельной пары неизвестен"),
    ):
        for key, place in (sources or {}).items():
            if rows[key].verdict == "not in the source":
                rows[key] = rows[key]._replace(verdict=verdict, place=place, reason=reason)
    dst.mkdir(parents=True, exist_ok=True)
    with (dst / "variants.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        # Отдельный счётчик пропавших элементов есть только у полного образца.
        end = None if complete else _Row._fields.index("element_missing_count")
        writer.writerow((*FIELDS, *_Row._fields[:4], "platform_version", *_Row._fields[4:end]))
        writer.writerows((*key, *row[:4], version, *row[4:end]) for key, row in rows.items())
    (dst / "summary.md").write_text(_markdown(rows, excluded, version), encoding="utf-8")
    counts = Counter(row.verdict for row in rows.values())
    return counts, any(row.fails() for row in rows.values())
