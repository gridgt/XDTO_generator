"""Детерминированный генератор покрывающих массивов L2 (pairwise).

Строит минимальный набор строк, покрывающий 100% совместимых пар
`(свойство A, состояние a) × (свойство B, состояние b)` алгоритмом IPO
(In-Parameter-Order) с фиксированным seed (`GOAL.md` §4, §8 п.6).
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from pathlib import Path

from .. import generate, identity, languages, paths, versioning
from ..errors import XgenError
from ..proof import digest

EDS_SUBKINDS = generate.EDS_SUBKINDS
CONSTRAINTS_FILE = paths.DATA / "cases" / "pairwise_constraints.json"
UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
REFERENCE_TYPES = frozenset({
    "MDObjectRef", "MDListType", "FieldList", "TypeDescription",
    "CharacteristicsDescription", "CharacteristicTypes",
})


class PairwiseError(XgenError):
    """Не удалось построить покрывающий массив pairwise."""


def load_constraints(path: Path | None = None) -> dict:
    """Загрузить декларативные ограничения совместимости из JSON."""
    target = path or CONSTRAINTS_FILE
    if not target.is_file():
        return {}
    return json.loads(target.read_text(encoding="utf-8"))


def _ordered_values(values: list, rng: random.Random) -> list[int]:
    indices = list(range(len(values)))
    if len(indices) > 1:
        shift = rng.randrange(len(indices))
        indices = indices[shift:] + indices[:shift]
    return indices


def _best_value(row: dict[str, int], name: str, domain_size: int,
                assigned: list[str], uncovered: set,
                rng: random.Random,
                pair_ok) -> int:
    """Выбрать значение фактора `name`, закрывающее максимум новых пар."""
    order = _ordered_values(list(range(domain_size)), rng)
    best_val = None
    best_gain = -1
    for val in order:
        if pair_ok and not all(
                pair_ok(other, row[other], name, val) for other in assigned):
            continue
        gain = 0
        for other in assigned:
            key = (other, row[other], name, val)
            alt = (name, val, other, row[other])
            if key in uncovered or alt in uncovered:
                gain += 1
        if gain > best_gain:
            best_gain = gain
            best_val = val
    return best_val


def covering_array(factors: list[tuple[str, list]], *,
                   pair_allowed=None, seed: int = 0) -> list[dict]:
    """Построить детерминированный pairwise-массив алгоритмом IPO.

    `factors` — список `(имя_фактора, [значения])`.
    `pair_allowed(prop_a, val_a, prop_b, val_b) -> bool` — опциональный
    фильтр совместимости пар значений.
    """
    if not factors:
        return []
    for name, vals in factors:
        if not vals:
            raise PairwiseError("пустой домен у фактора: %s" % name)

    # Сортируем по убыванию размера домена (при равенстве — по имени):
    # так IPO даёт более компактный массив и не зависит от входного порядка.
    ordered = sorted(factors, key=lambda item: (-len(item[1]), item[0]))
    names = [name for name, _ in ordered]
    domains = {name: list(vals) for name, vals in ordered}
    rng = random.Random(seed)

    def idx_ok(pa: str, ia: int, pb: str, ib: int) -> bool:
        if pair_allowed is None:
            return True
        return bool(pair_allowed(pa, domains[pa][ia], pb, domains[pb][ib]))

    if len(ordered) == 1:
        name = names[0]
        return [{name: val} for val in domains[name]]

    # Инициализация: декартово произведение двух самых широких факторов.
    n0, n1 = names[0], names[1]
    rows: list[dict[str, int]] = []
    for i0 in range(len(domains[n0])):
        for i1 in range(len(domains[n1])):
            if idx_ok(n0, i0, n1, i1):
                rows.append({n0: i0, n1: i1})
    if not rows:
        raise PairwiseError(
            "нет совместимых пар между %s и %s" % (n0, n1))

    # Расширение по одному фактору: сначала горизонтально, потом вертикально.
    for pos in range(2, len(names)):
        cur = names[pos]
        prev = names[:pos]
        cur_size = len(domains[cur])
        uncovered: set[tuple[str, int, str, int]] = set()
        for other in prev:
            for oi in range(len(domains[other])):
                for ci in range(cur_size):
                    if idx_ok(other, oi, cur, ci):
                        uncovered.add((other, oi, cur, ci))

        # Горизонтальный рост: дописать значение к существующим строкам.
        for row in rows:
            val = _best_value(row, cur, cur_size, prev, uncovered, rng, idx_ok)
            if val is None:
                continue
            row[cur] = val
            for other in prev:
                uncovered.discard((other, row[other], cur, val))

        # Вертикальный рост: закрыть оставшиеся пары новыми строками.
        while uncovered:
            other, oi, _, ci = min(uncovered)
            new_row: dict[str, int] = {other: oi, cur: ci}
            assigned = [other, cur]
            for factor in prev:
                if factor in new_row:
                    continue
                val = _best_value(
                    new_row, factor, len(domains[factor]),
                    assigned, set(), rng, idx_ok)
                if val is not None:
                    new_row[factor] = val
                    assigned.append(factor)
            rows.append(new_row)
            for done in prev:
                if done in new_row:
                    uncovered.discard((done, new_row[done], cur, ci))

    # Перевести индексы обратно в значения (пропуски оставляют None, если пара
    # несовместима ни с одним значением фактора).
    result: list[dict] = []
    for row in rows:
        out = {}
        for name in names:
            if name in row:
                out[name] = domains[name][row[name]]
        result.append(out)
    return result


def pair_coverage(factors: list[tuple[str, list]], rows: list[dict], *,
                  pair_allowed=None) -> dict:
    """Точный коэффициент покрытия всех совместимых пар (L2)."""
    covered: set[tuple] = set()
    total = 0
    uncovered: list[dict] = []
    for i in range(len(factors)):
        pa, va = factors[i]
        for j in range(i + 1, len(factors)):
            pb, vb = factors[j]
            for ia, a in enumerate(va):
                for ib, b in enumerate(vb):
                    if pair_allowed and not pair_allowed(pa, a, pb, b):
                        continue
                    total += 1
                    hit = any(
                        pa in row and pb in row
                        and row[pa] == a and row[pb] == b
                        for row in rows)
                    if hit:
                        covered.add((pa, ia, pb, ib))
                    elif len(uncovered) < 20:
                        uncovered.append({
                            "a": [pa, ia], "b": [pb, ib]})
    count = len(covered)
    return {
        "covered_pairs": count,
        "total_pairs": total,
        "ratio": (count / total) if total else 1.0,
        "uncovered": uncovered,
    }


def _normalize_children(value, name: str):
    if isinstance(value, str):
        return UUID_RE.sub("@", value.replace(name, "@"))
    if isinstance(value, tuple):
        return tuple(_normalize_children(item, name) for item in value)
    if isinstance(value, list):
        return [_normalize_children(item, name) for item in value]
    if isinstance(value, dict):
        return {k: _normalize_children(v, name) for k, v in value.items()}
    return value


def _dependency_props(kind: str, rules: dict) -> dict[str, str]:
    """Свойства, участвующие в `propertyCompanions` / `propertyDependencies`."""
    reasons: dict[str, str] = {}
    for trigger, comps in (rules.get("propertyCompanions") or {}).items():
        reasons.setdefault(trigger, "участвует в propertyCompanions")
        for target in (comps or {}):
            reasons.setdefault(target, "зависит от %s (propertyCompanions)" % trigger)
    deps = (rules.get("propertyDependencies") or {}).get(kind) or {}
    for trigger, by_val in deps.items():
        reasons.setdefault(trigger, "участвует в propertyDependencies")
        for comps in (by_val or {}).values():
            for target in (comps or {}):
                reasons.setdefault(
                    target, "зависит от %s (propertyDependencies)" % trigger)
    return reasons


def extract_factors(model, kind: str, *, rules: dict | None = None,
                    limit: int | None = None,
                    only: set[str] | None = None,
                    exclude: set[str] | None = None,
                    constraints: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Выделить независимые совместимые свойства вида для pairwise (L2)."""
    from . import variants

    rules = rules or variants.load_rules()
    constraints = constraints if constraints is not None else load_constraints()
    kind_cfg = (constraints.get("kinds") or {}).get(kind) or {}
    skip_cfg = set(kind_cfg.get("excludeProperties") or ())
    extra_skip = (exclude or set()) | skip_cfg
    dep_reasons = _dependency_props(kind, rules)
    prop_types = {prop.name: prop.type_name for prop in model.properties(kind)}

    specs = variants.specs(model, kind, rules=rules, limit=limit)
    groups: dict[str, list[dict]] = {}
    order: list[str] = []
    excluded: list[dict] = []
    seen_excluded: set[str] = set()

    def drop(prop: str, reason: str) -> None:
        if prop not in seen_excluded:
            seen_excluded.add(prop)
            excluded.append({"kind": kind, "property": prop, "reason": reason})

    for spec in specs:
        prop = spec.get("property")
        if not prop or "." in prop:
            continue
        if only is not None and prop not in only:
            continue
        if prop in extra_skip:
            reason = (kind_cfg.get("reason")
                      if prop in skip_cfg and kind_cfg.get("reason")
                      else "исключено правилами pairwise")
            drop(prop, reason)
            continue
        if prop in dep_reasons:
            drop(prop, dep_reasons[prop])
            continue
        if spec.get("type") or spec.get("predefined"):
            drop(prop, "вариант с телом/стилем")
            continue
        if spec.get("form_name") or spec.get("self_template"):
            drop(prop, "требует внешних файлов (форма/макет)")
            continue
        if spec.get("companions"):
            drop(prop, "требует парного свойства (companions)")
            continue
        if prop_types.get(prop) in REFERENCE_TYPES:
            drop(prop, "ссылочный тип (%s)" % prop_types[prop])
            continue
        described = str((spec.get("synonym") or {}).get("value") or "")
        states = groups.setdefault(prop, [])
        if any(item["described"] == described for item in states):
            continue
        states.append({
            "described": described,
            "value": spec["value"],
            "children": _normalize_children(spec.get("children") or {},
                                            spec["name"]),
        })
        if prop not in order:
            order.append(prop)

    factors = []
    for prop in order:
        states = groups[prop]
        if len(states) < 2:
            drop(prop, "меньше двух уникальных состояний")
            continue
        if any(item["children"] != states[0]["children"] for item in states[1:]):
            drop(prop, "дети различаются между состояниями")
            continue
        factors.append({
            "property": prop,
            "states": [{"label": item["described"], "value": item["value"]}
                       for item in states],
        })
    return factors, excluded


def _pair_filter(kind: str, constraints: dict):
    """Построить предикат `pair_allowed(pa, la, pb, lb)` из данных JSON."""
    rules = ((constraints.get("kinds") or {}).get(kind) or {}).get(
        "forbiddenPairs") or []
    if not rules:
        return None
    forbidden = {
        frozenset(((item["a"][0], str(item["a"][1])),
                   (item["b"][0], str(item["b"][1]))))
        for item in rules
    }

    def allowed(pa: str, la: str, pb: str, lb: str) -> bool:
        return frozenset(((pa, str(la)), (pb, str(lb)))) not in forbidden

    return allowed


def _row_identity(kind: str, index: int, assignment: dict[str, str]) -> dict:
    payload = json.dumps(assignment, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    short = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
    marker = identity.marker(kind, value="r%03d:%s" % (index, short),
                             role="pairwise")
    return {
        "marker": marker,
        "uuid": identity.uuid_of(marker),
        "name": identity.object_name(kind, marker),
    }


def _row_specs(kind: str, factors: list[dict], *, seed: int,
               rules: dict, constraints: dict) -> tuple[list[dict], list[dict], list, dict]:
    """Построить строки IPO и описания объектов одного вида."""
    from . import variants

    factor_labels = [(item["property"], [s["label"] for s in item["states"]])
                     for item in factors]
    value_map = {
        item["property"]: {s["label"]: s["value"] for s in item["states"]}
        for item in factors
    }
    pair_ok = _pair_filter(kind, constraints)
    rows = covering_array(factor_labels, pair_allowed=pair_ok, seed=seed)
    cov = pair_coverage(factor_labels, rows, pair_allowed=pair_ok)
    if len(factors) < 2:
        cov["reason"] = "меньше 2 независимых факторов"
    specs = []
    records = []
    for idx, assignment in enumerate(rows):
        ident = _row_identity(kind, idx, assignment)
        ov = [{"property": prop, "value": value_map[prop][label]}
              for prop, label in sorted(assignment.items())]
        specs.append({
            "key": (kind, ident["name"]),
            "uuid": ident["uuid"],
            "marker": ident["marker"],
            "children": variants._minimal_children(kind, ident["name"], rules),
            "overrides": ov,
        })
        records.append({
            "index": idx,
            "name": ident["name"],
            "uuid": ident["uuid"],
            "values": dict(sorted(assignment.items())),
        })
    return specs, records, factor_labels, cov


def _apply_specs(specs, objects, uuids, synonyms, markers, children,
                 overrides, helper_input=None) -> None:
    for item in specs:
        key = item["key"]
        objects.append(key)
        uuids[key], markers[key] = item["uuid"], item["marker"]
        synonyms[key] = languages.items(item["marker"])
        if item["children"]:
            children[key] = item["children"]
        overrides[key] = item["overrides"]
        if helper_input is not None:
            helper_input.append({"kind": key[0], "name": key[1],
                                 "uuid": item["uuid"],
                                 "overrides": item["overrides"]})


def _collect_kind(model, kind: str, *, limit: int | None, seed: int,
                  rules: dict, only: set[str] | None,
                  exclude: set[str] | None,
                  constraints: dict) -> tuple[list[dict] | None, dict | None, str | None]:
    if kind in EDS_SUBKINDS:
        return None, None, "подвид ExternalDataSource"
    if not generate.has_template(kind):
        return None, None, "нет шаблона вида"
    factors, excluded = extract_factors(
        model, kind, rules=rules, limit=limit,
        only=only, exclude=exclude, constraints=constraints)
    if not factors:
        empty_cov = {"covered_pairs": 0, "total_pairs": 0,
                     "ratio": 1.0, "uncovered": []}
        entry = {"status": "skipped", "reason": "нет независимых факторов",
                 "objects": 0, "factors": 0, "excluded": excluded,
                 "coverage": empty_cov}
        return None, entry, "нет независимых факторов"
    specs, records, labels, cov = _row_specs(
        kind, factors, seed=seed, rules=rules, constraints=constraints)
    entry = {
        "status": "covered" if len(factors) >= 2 else "single_factor",
        "reason": cov.get("reason"), "objects": len(records),
        "factors": len(labels), "excluded": excluded, "coverage": cov,
    }
    return specs, entry, None


def build_all(model, dst, *, kinds: list[str] | None = None,
              limit: int | None = None, seed: int = 0,
              version: str | None = None, xml_version: str = "2.20",
              rules: dict | None = None, only: set[str] | None = None,
              exclude: set[str] | None = None,
              constraints: dict | None = None) -> dict:
    """Собрать единую L2 pairwise-конфигурацию по всем корневым видам."""
    from . import helpers, variants

    rules = rules or variants.load_rules()
    constraints = constraints if constraints is not None else load_constraints()
    dst = Path(dst)
    paths.require_empty_output(dst)
    selected = (list(kinds) if kinds is not None
                else generate.resolve_kinds(None, model, xml_version))
    objects, helper_input = [], []
    uuids, synonyms, markers, children, options, overrides = {}, {}, {}, {}, {}, {}
    per_kind, skipped = {}, []
    with versioning.use(xml_version), versioning.use_model(model):
        for kind in selected:
            specs, entry, skip_reason = _collect_kind(
                model, kind, limit=limit, seed=seed, rules=rules,
                only=only, exclude=exclude, constraints=constraints)
            if skip_reason:
                skipped.append({"kind": kind, "reason": skip_reason})
            if entry is not None:
                per_kind[kind] = entry
            if specs:
                _apply_specs(specs, objects, uuids, synonyms, markers,
                             children, overrides, helper_input)
        if not objects:
            raise PairwiseError(
                "нет тестовых объектов pairwise, пропущено видов: %d. "
                "Проверьте фильтры и --limit" % len(skipped))
        helper_specs = helpers.specs(helper_input)
        for spec in helper_specs:
            key = (spec["kind"], spec["name"])
            objects.append(key)
            children[key] = helpers.children(spec)
            synonyms[key] = languages.items(spec.get("marker") or spec["name"])
            options[key] = {"modules": spec.get("modules", False), "help": False}
        generate.build_configuration(
            dst, objects, model=model, version=version,
            xml_version=xml_version, object_uuids=uuids,
            object_synonyms=synonyms, object_markers=markers,
            object_children=children, object_options=options,
            object_overrides=overrides)
        document = {
            "schema_version": 1, "level": "L2", "kind": "all", "seed": seed,
            "objects": len(objects) - len(helper_specs),
            "helpers": len(helper_specs), "kinds": per_kind, "skipped": skipped,
            "inputs_sha256": digest.tree_digest(dst),
        }
        (dst / "pairwise.json").write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        return document


def build(model, kind: str, dst, *, limit: int | None = None,
          seed: int = 0, version: str | None = None,
          xml_version: str = "2.20", rules: dict | None = None,
          only: set[str] | None = None,
          exclude: set[str] | None = None,
          constraints: dict | None = None) -> dict:
    """Собрать конфигурацию с L2 pairwise-объектами и записать `pairwise.json`."""
    from . import variants

    if not kind or str(kind).strip().lower() == "all":
        return build_all(
            model, dst, limit=limit, seed=seed, version=version,
            xml_version=xml_version, rules=rules, only=only,
            exclude=exclude, constraints=constraints)
    rules = rules or variants.load_rules()
    constraints = constraints if constraints is not None else load_constraints()
    with versioning.use(xml_version), versioning.use_model(model):
        dst = Path(dst)
        paths.require_empty_output(dst)
        factors, excluded = extract_factors(
            model, kind, rules=rules, limit=limit,
            only=only, exclude=exclude, constraints=constraints)
        if not factors:
            raise PairwiseError("нет совместимых свойств для pairwise: %s" % kind)
        specs, row_records, factor_labels, cov = _row_specs(
            kind, factors, seed=seed, rules=rules, constraints=constraints)

        objects, uuids, synonyms, markers, children, overrides = [], {}, {}, {}, {}, {}
        _apply_specs(specs, objects, uuids, synonyms, markers, children, overrides)

        generate.build_configuration(
            dst, objects, model=model, version=version,
            xml_version=xml_version, object_uuids=uuids,
            object_synonyms=synonyms, object_markers=markers,
            object_children=children, object_overrides=overrides)

        document = {
            "schema_version": 1,
            "level": "L2",
            "kind": kind,
            "collection": generate.collection_of(kind),
            "seed": seed,
            "objects": len(row_records),
            "factors": [{"property": p, "values": vals}
                        for p, vals in factor_labels],
            "excluded": excluded,
            "coverage": cov,
            "rows": row_records,
            "inputs_sha256": digest.tree_digest(dst),
        }
        (dst / "pairwise.json").write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        return document
