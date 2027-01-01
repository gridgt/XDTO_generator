# Реестр возможностей: что перенесено, что впереди

**Статус:** нормативный реестр. Отвечает на вопрос «ничего не потеряли?».
Машинная копия — `data/capabilities.json`, проверяется тестом
`tests/test_capabilities.py`.

Источник инвентаря — `metadata_tools` (только чтение):
32 файла `Core/scripts` и 8 модулей генераторного кластера `Core/*.py`.

---

## 1. Правило переноса

1. **Ничего не удаляем из списка молча.** У каждой единицы инвентаря есть
   статус: `done`, `partial`, `planned`, `skip`, `no`.
2. **Статус `done` подтверждается тестом** или командой (колонка «доказательство»).
3. **`skip` и `no` — только с причиной.** Дубли (`mxl_to_xlsx — копия.py`) и
   чужой слой (bracket/CF-сборка) не переносятся осознанно.
4. **Лучшее, а не всё.** Переносим то, что служит цели `GOAL.md`; остальное
   фиксируем как `no` с объяснением.
5. Порядок — по приоритетам `P1 → P2 → P3`; внутри приоритета — по зависимостям.

---

## 2. Скрипты (32)

Статусы: **P** — `partial`, **◻** — `planned`, **×** — `skip`.

| Скрипт | Строк | Возможность | Куда | Статус |
|---|---:|---|---|---|
| `build_document_from_template` | 226 | объект из шаблона + спецификации | `xgen/generate.py` | **P** (без спецификации) |
| `verify_empty_defaults` | 284 | пустые виды и их дефолты | `xgen/defaults_probe.py` | **P** (снятие есть, сверки нет) |
| `gen_xdto_matrix` | 2 690 | матрица вариантов | `values` + `cases/variants` | **P** (свойства) |
| `gen_kind_template` | 602 | шаблон вида из дампа | `metadata/templates_from_dump` | ◻ (шаблоны уже перенесены) |
| `gen_matrix_all` | 119 | все виды в одной выгрузке | `cli/gen_matrix` | ◻ P2 |
| `run_matrix_all` | 102 | прогон по видам с проверкой | `cli/run_matrix` | ◻ P2 |
| `make_empty_config` | 117 | конфигурация из пустых видов | `cases/empty` | ◻ P3 |
| `gen_defined_types4` | 202 | типы `DefinedType.Type`: Ref/Object, DocumentRef, WSReferenceManager; Selection/List/ConstantManager платформа отвергает | `xgen/values.py` | ✓ P3 |
| `gen_eds_matrix` | 485 | матрица детей EDS; вложенные файлы пишет и `build_object` | `cases/eds` + `generate.py` | ✓ P2 |
| `gen_attribute_matrix` | 1 381 | корпус маркеров реквизитов | `cases/attribute_matrix` | ◻ P2 |
| `gen_catalog_object_matrix` | 413 | корпус маркеров справочника | `cases/catalog_matrix` | ◻ P2 |
| `analyze_corpus_types` | 200 | представления типов из корпусов | `corpus/observe` | ◻ P2 |
| `diff_catalog_properties` | 296 | дифференциал слота | `analysis/slots` | ◻ P2 |
| `analyze_attribute_matrix` | 814 | XML-свойство → слот `{27,…}` | `analysis/slots` | ◻ P2 |
| `verify_descriptor_structure` | 181 | позиционная структура CF | `analysis/descriptor` | ◻ P2 |
| `coverage_compare` | 140 | паритет покрытия v1/v2 | `analysis/coverage` | ◻ P2 |
| `verify_xdto_matrix` | 433 | load → dump, нормализация, отчёт | `verify/round_trip` | **P** (два круга + манифест) |
| `platform_matrix_cycle` | 132 | X0→CF1→X1→CF2→X2 | `platform/round_trip` | ◻ P1 |
| `cf_cycle` | 183 | DESIGNER: load/dump/unpack | `platform/designer` | ◻ **P1** (нужен для `pair`) |
| `gen_template_matrix` | 375 | корпус макетов по словарю | `bodies/sheets/matrix` | ◻ P2 |
| `probe_vocab_gaps` | 322 | зонд словаря против платформы | `probe/vocab_gaps` | ◻ P2 |
| `audit_vocab_names` | 294 | аудит имён словаря | `bodies/sheets/audit` | ◻ P2 |
| `compare_template_matrix` | 245 | сравнение макетов по значению | `bodies/sheets/compare` | ◻ P2 |
| `build_sheet_vocabulary_sets` | 174 | входы наборов из зонда | `bodies/sheets/sets` | ◻ P3 |
| `probe_style_codes` | 324 | коды StyleItem в CF | `probe/style_codes` | ◻ P3 |
| `mxl_to_xlsx` | 1 369 | MXL → XLSX | `bodies/sheets/mxl` | ◻ P3 (extra) |
| `gen_enum_json` | 185 | enum-коды из EDT | `vocab/enums` | ◻ P3 |
| `gen_style_values` | 62 | таблицы стилей | `vocab/styles` | ◻ P3 |
| `gen_config_tree` | 822 | дерево из YAML | `vocab/config_tree` | ◻ P3 |
| `build_dump_index` | 114 | uuid → файл дампа | `corpus/index` | ◻ P3 |
| `import_type_code_fixture` | 235 | фикстура type_codes | `fixtures/type_codes` | ◻ P3 |
| `mxl_to_xlsx — копия` | 1 367 | дубль конвертера | — | **×** |

---

## 3. Модули (8)

| Модуль | Строк | Возможность | Куда | Статус |
|---|---:|---|---|---|
| `res_bundle` | 469 | чтение ICU `.res` | `xgen/model/res.py` | **done** |
| `xdto_model` | 238 | виды, свойства, перечисления | `xgen/model/xdto.py` | **done** |
| `template_render` | 192 | рендерер | `xgen/render.py` | **done** |
| `template_object` | 613 | сборка объекта | `xgen/generate.py` | **P** |
| `template_configuration` | 122 | корень дампа | `xgen/generate.py` | **done** |
| `xdto_props` | 429 | домены значений + запись | `xgen/values.py` | **done** |
| `xdto_matrix` | 858 | варианты и комбинации | `xgen/cases/variants.py` | **P** (свойства; дети — далее) |
| `external_files` | 162 | модули, справка, права, WSDL | `xgen/bodies/` | ◻ **P1** |

Не переносим (`no`): `bformat`, `bracket`, `canonical`, `config`, `cfproject`,
`io`, `slots`, `stub*`, `schemas`, `gui_base`, `clipboard`, `config_paths`,
`merge_settings`, `node_fields` — это CF-слой другого продукта (сборка `.cf`,
буфер, GUI). Генератору нужен только XML-дамп и его проверка.

---

## 4. Что нового уже есть в `xgen` (в источниках этого не было)

| Возможность | Доказательство |
|---|---|
| Проба платформенных дефолтов «голым» объектом | `tests/test_defaults_probe.py` |
| `authoritative`-флаг: истина только у прогона, не у шаблона | `tests/test_order.py` |
| XSD → JSON и проверка порядка (подсказка, не истина) | `tests/test_order.py` |
| Линтер пустышек: литералы, GUID, дубли имён | `tests/test_lint.py` |
| `coverage-variants` сравнивает значения XDTO с нативной выгрузкой, отмечает пустые примеры, проверяет умолчания и учитывает отказы. В CSV виден результат по каждому варианту, в Markdown — итоги по типам и причины исключений. | `tests/test_coverage_variants.py`, [описание команды](README.md#какие-варианты-сохранила-платформа) |
| `omit_empty`: пустое значение = элемент не пишется | `tests/test_render.py` |
| Режим `pair` (проект) | `PAIR_MODE.md` |
| Режим `gen variants`: `base/` + по конфигурации на вариант, baseline-профили, дельты и кеш платформенной проверки | `VARIANTS.md`, `tests/test_variants.py` |
| Минимально загружаемые без контроля: `gen minimal-unchecked` (Конфигуратор `-NoCheck`, с 8.3.20) | `tests/test_minimal.py`, `DEFAULTS.md` §7 |

`make_empty_config` (P3) — отдельный, проверяемый режим минимально
загружаемых объектов; новый `minimal-unchecked` его не заменяет.

---

## 5. План по приоритетам

### P1 — без этого нет цели

| Шаг | Что | Критерий |
|---|---|---|
| 1 | `values` (`xdto_props`): домены по типу XDTO | **сделано**: `tests/test_values.py` |
| 2 | `cases/variants` (`xdto_matrix`): свойство → пары | **сделано для свойств**: 127 тестов; дети и стандартные части — далее |
| 3 | `bodies` (`external_files`): модули, справка, права, WSDL | объект собирается с телами, тела — с провенансом |
| 4 | `template_configuration`: корень + Language + декларации | дерево из N объектов грузится платформой |
| 5 | `verify/round_trip` (`verify_xdto_matrix` + 2 круга) | набор проходит два круга, манифест с диджестами |

### P2 — диагностика и словари

`platform/designer` (+`/CompareCfg`, `/MergeCfg`) → `pair`; затем `analysis/slots`,
`descriptor`, `coverage`, `cases/*matrix`, `bodies/sheets/*`.

### P3 — справочные данные и утилиты

`vocab/*`, `xform/defined_types`, `corpus/index`, `fixtures/type_codes`,
`probe/style_codes`, `mxl_to_xlsx`.

---

## 6. Как проверяется реестр

`tests/test_capabilities.py`:

1. в реестре ровно 32 скрипта и 8 модулей;
2. статусы только из допустимого набора;
3. у каждого `done`/`partial` есть `target`;
4. каждый `target` для `done` существует как файл в проекте;
5. приоритеты покрывают все `planned`-единицы.

Так «забыть» возможность можно только осознанно — с записью в реестре.
