# Режим `pair` — две конфигурации с одной identity

**Статус:** проект режима. Дополняет `GOAL.md` (фасет F8 «идентичность/дельта»).

---

## 1. Назначение

Платформа сравнивает и объединяет метаданные **по идентификатору**, а не по
имени. Поэтому проверить её сравнение/объединение можно только на паре
конфигураций, где проверяемый объект имеет **тот же `uuid`, то же имя и тех же
детей**, а отличается **только значением проверяемых свойств**.

Режим `pair` генерирует такую пару, фиксирует ожидаемую дельту, **прогоняет
платформенные `/CompareCfg` и `/MergeCfg`** и сверяет их результат с
заявленным.

```
база (общая идентичность)
   ├── left/    те же uuid/имена, значения A
   └── right/   те же uuid/имена, значения B
        │
        ├── /CompareCfg  → отчёт платформы  ── сверка с pair.json
        └── /MergeCfg    → merged платформы ── сверка с merged/
```

Потребитель получает не только пару, но и **машинно проверенный ответ**: какой
отчёт сравнения платформа обязана выдать и каким должен быть результат
объединения.

---

## 2. Термины

| Термин | Значение |
|---|---|
| **Пара** | два дерева XML и два `.cf`, полученные из одной базы |
| **Сторона** | `left` (основная) и `right` (вторая) |
| **Identity** | `uuid` объекта, имя, `uuid`/`TypeId`/`ValueId` детей, `uuid` корня и служебных объектов |
| **Дельта** | объявленный список отличий `(файл, путь в XML, left, right)` |
| **Платформенная дельта** | отличия, появившиеся после двух кругов платформы (нормализация) |
| **Control-пара** | пара с пустой дельтой: деревья байт-идентичны; платформа обязана не находить отличий |

---

## 3. Почему именно так

| Наивный подход | Что он проверяет на самом деле |
|---|---|
| Два разных объекта (разные `uuid`) | сравнение «добавлен/удалён», а не «изменён» |
| Один объект, разные имена | переименование, а не изменение свойства |
| Разные `uuid` при одинаковом имени | коллизию имён, а не сравнение свойств |
| Одинаковые `uuid`, но деревья собирались раздельно | шум генерации (порядок, `ConfigDumpInfo`, разные дети) |

Правильная пара строится **из одной базы**, поэтому любое отличие в деревьях —
это ровно то, что мы положили, а не артефакт сборки.

---

## 4. Спецификация кейса

```json
{
  "schema_version": 1,
  "case": "same-uuid/same-name/property",
  "kind": "Document",
  "name": "<Kind>_<uuidhex>",
  "identity": {
    "uuid": "shared",
    "name": "shared",
    "child_uuids": "shared",
    "generated_types": "shared"
  },
  "sides": {
    "left":  {"properties": {"NumberLength": "9"}},
    "right": {"properties": {"NumberLength": "12"}}
  },
  "compare": {"mapping": "ByObjectIDs", "report": "Brief"},
  "merge":   {"rule": "MergePrioritizingSecondConfiguration",
              "relation": "ConfigurationsNotRelated"}
}
```

### Правила разрешения identity

| Значение | Что делает |
|---|---|
| `"shared"` | оба получают `det_uuid(kind, name, role)` — один и тот же идентификатор |
| `"own"` | каждая сторона получает `det_uuid(kind, name + side, role)` |
| `"<uuid>"` | явный идентификатор |

`child_uuids` и `generated_types` действуют на детей и `InternalInfo`. По
умолчанию все три — `shared`: режим `pair` не меняет идентичность, если это не
заявлено в кейсе.

### Где задаются значения

Только в `sides.<side>.properties` (и `children`, если кейс про детей). Всё
остальное — из общей базы и шаблона. Поэтому незаданные свойства не могут
разойтись случайно.

---

## 5. Что генерируется

```
out/pair/<kind|all>/
  left/                      XML-дерево основной конфигурации
  right/                     XML-дерево второй
  pairs.json                 кейсы и заявленные дельты
  left.cf, right.cf          .cf сторон (после --verify)
  compare.report.txt         отчёт /CompareCfg (после --verify)
  pair.json                  кейс + identity + дельта + диджесты
  compare.report.txt         отчёт /CompareCfg (UTF-16 → UTF-8 при разборе)
  compare.report.json        разобранный отчёт
  manifest.json              доказательство обеих сторон и обоих прогонов
```

`merged/` строится детерминированно из `left` применением объявленной дельты —
это **заявленный** ожидаемый результат, а не вывод проверяемого инструмента.
`platform-merge.cf` — то, что реально сделала платформа; они сравниваются.

### `pair.json` (схема)

```json
{
  "schema_version": 1,
  "case": "same-uuid/same-name/property",
  "collection": "Documents",
  "object": {"name": "<Kind>_<uuidhex>", "uuid": "11111111-..."},
  "identity": {"uuid": "shared", "name": "shared", "child_uuids": "shared"},
  "delta": [
    {"file": "Documents/<Kind>_<uuidhex>.xml",
     "xml_path": "Document/Properties/NumberLength",
     "left": "9", "right": "12",
     "report_class": "Документ", "report_property": "ДлинаНомера"}
  ],
  "platform_delta": [],
  "sides": {
    "left":  {"tree": "left",  "cf": "left.cf",  "inputs_sha256": "...", "native_sha256": "..."},
    "right": {"tree": "right", "cf": "right.cf", "inputs_sha256": "...", "native_sha256": "..."}
  },
  "expected_merge": {"tree": "merged", "rule": "MergePrioritizingSecondConfiguration"},
  "expected_compare": {"objects": 1, "changed": 1, "added": 0, "deleted": 0, "order_only": 0}
}
```

---

## 6. Инварианты пары (проверяются автоматически)

| # | Инвариант | Проверка | Провал |
|---|---|---|---|
| I1 | Одинаковый набор файлов | множества относительных путей равны | `file_set_mismatch` |
| I2 | Общая идентичность | все `uuid`, `TypeId`, `ValueId` совпадают (при identity=shared) | `identity_mismatch` |
| I3 | Одинаковое имя | `<Name>` совпадает | `name_mismatch` |
| I4 | Дельта ровно заявленная | множества различающихся XML-путей == `delta` | `unexpected_delta` |
| I5 | Дельта переживает платформу | после 2 кругов значения left/right те же, что заданы | `delta_lost` |
| I6 | Control-пара пуста | при пустой дельте деревья и `.cf` байт-идентичны | `control_mismatch` |
| I7 | Служебное исключено | `ConfigDumpInfo.xml` не участвует в сравнении | — |
| I8 | Отказ не скрыт | если сторона отвергнута — `platform_refused` + сообщение | `silent_refusal` |
| **I9** | **Отчёт `/CompareCfg` = дельта** | разобранный отчёт содержит ровно заявленные объекты/свойства | `compare_mismatch` |
| **I10** | **Результат `/MergeCfg` = `merged/`** | экспорт `platform-merge.cf` совпадает с `merged/` | `merge_mismatch` |

**I4 — главный инвариант генерации.** Если генератор случайно поменял ещё одно
свойство, пара проверяет не то, что заявлено. **I9–I10 — главные инварианты
доказательства**: они проверяют не наш генератор, а платформу.

### Платформенная дельта

Некоторые свойства платформа нормализует (например, зависимое поле появляется
при включении флага). Такие отличия **не ошибка**, но обязаны быть записаны:

```json
"platform_delta": [
  {"file": "Documents/<Kind>_<uuidhex>.xml",
   "xml_path": "Document/Properties/FoldersOnTop",
   "reason": "platform default follows Hierarchical=true"}
]
```

Правило: `native_delta = declared_delta ∪ platform_delta`, каждый элемент
`platform_delta` имеет причину. Незаписанное отличие = провал I4.

---

## 7. Матрица кейсов идентичности (фасет F8)

| # | Кейс | uuid | имя | Что проверяет |
|---|---|---|---|---|
| 1 | **control** | shared | shared | отсутствие ложных отличий |
| 2 | **property** | shared | shared | изменение свойства (основной запрос) |
| 3 | **properties-N** | shared | shared | набор свойств, объявленный списком |
| 4 | **rename** | shared | own | переименование при том же `uuid` |
| 5 | **collision** | own | shared | разные объекты с одинаковым именем |
| 6 | **child-add** | shared | shared | добавление ребёнка (ТЧ/реквизит/форма) |
| 7 | **child-remove** | shared | shared | удаление ребёнка |
| 8 | **child-property** | shared | shared | свойство ребёнка (вложенная дельта) |
| 9 | **child-reorder** | shared | shared | порядок детей без семантического изменения |
| 10 | **body** | shared | shared | внешнее тело (модуль/справка/форма) |
| 11 | **standard-attr** | shared | shared | стандартный реквизит |
| 12 | **extension-adopted** | shared | shared | заимствованный объект расширения |

Кейсы 1–3 обязательны для каждого вида и каждого свойства. Кейсы 4–12 — по
одному представителю на вид и на тип ребёнка/тела.

Кейс 5 (`collision`) — единственный, где сравнение **обязано** идти с
`-MappingRule ByObjectName`. Имена и свойства совпадают, поэтому в отчёте
ожидается ноль различий. При явной проверке по `ByObjectIDs` каждый объект
есть только на одной стороне. Ожидаются по одной записи `only_in_first`
и `only_in_second` с тем же видом и именем.

В `extension-adopted` меняется назначение расширения `Configuration`.
Заимствованные объекты перечислены в `pair.json` в поле `adopted_objects`.
Одиночный кейс принимает `--kind Configuration` или вид из этого списка.
В режиме `--case all` этот кейс всегда относится к расширению целиком.

При проверке `extension-adopted` генератор переносит `Customization` → `AddOn`
в копии XML в памяти и побайтно сравнивает результат с правым деревом.
В `merge.json` поле `transfer` описывает этот перенос. Статус `platform_proven`
для `CFE` относится к обратной выгрузке обеих сторон над общей базой.
Платформенное объединение не выполняется (`platform_merge_performed: false`).

---

## 8. Место в покрытии

| Фасет | Элементы | Источник |
|---|---|---|
| **F8. Идентичность/дельта** | 12 кейсов §7 × (вид, свойство, ребёнок, тело) | этот документ |

Критерий полноты не меняется: у каждой ячейки `(вид × F8)` ровно один статус
`proven / refused / not_applicable / excluded`.

---

## 9. CLI

Два основных режима: `matrix` (одна конфигурация) и `pair` (две стороны).
`--kind` — общий фильтр; без флага или с `all` берутся все корневые виды.

Ссылочные свойства (`MDObjectRef`, `MDListType`, `FieldList`) больше не
исключаются целиком: строятся состояния «пусто → ссылка». Формы создаются
у владельца, на них ссылается свойство `Default*Form`/`Auxiliary*Form`.
`selfPath` (`Report.MainDataCompositionSchema`,
`Task.MainAddressingAttribute`) строит собственного ребёнка на обеих
сторонах. `Configuration` из-за влияния на всю конфигурацию проверяется
отдельным набором `out/pair/.../Configuration/<свойство>/{left,right}`.
`Template.TemplateType` у дочернего макета меняет тип внешнего тела
(`Template.xml` ↔ `Template.txt`) и остаётся вне `/CompareCfg`-пары:
платформа показывает его группой «Тип макетов различается», а не свойством
объекта. `AccountingFlag`/`ExtDimensionAccountingFlag` у регистра
бухгалтерии ссылаются на одноимённых детей служебного плана счетов
(`ПризнакУчета1`, `ПризнакУчетаСубконто1`), поэтому план получает эти
дочерние объекты в обеих сторонах пары.

```bash
# матрица одного вида: одна конфигурация, все варианты свойств
xgen gen matrix --kind Catalog --dst out/matrix/catalog

# матрица всех видов
xgen gen matrix --kind all --dst out/matrix/all --bodies

# парная матрица вида: left/right, одна дельта на объект
xgen gen pair --kind Catalog --dst out/pair/catalog

# все виды и доказательство нативной платформой (/CompareCfg)
xgen gen pair --kind all --dst out/pair/all --verify

# один низкоуровневый кейс свойства
xgen gen pair-case --kind Document --property NumberLength \
    --left 9 --right 12 --dst out/pairs/number-length
```

Имя по умолчанию — `Pair_<Property>` (§7 `ARCHITECTURE.md`); `--name` нужен
только если кейсу требуется своё имя.

`--verify` добавляет: сборку `.cf` обеих сторон, два круга каждой стороны,
`/CompareCfg`, `/MergeCfg`, сверку I9–I10 и запись `manifest.json`.

На Windows Конфигуратор и `ibcmd` ограничены `MAX_PATH` (259 символов) и
молча пропускают файлы с более длинным путём при обратной выгрузке. Поэтому
`--verify` до вызова платформы проверяет длину путей `left/right` относительно
рабочего каталога и `left_platform`/`right_platform` набора; при превышении
лимита возвращается явная ошибка. Для `--kind all` используйте короткие
`--dst` и `--work`.

Коды выхода: `0` — пара доказана, дельта и отчёты совпали; `1` — нарушен
инвариант (I1–I10); `2` — платформа отвергла сторону или прогон (записано в
манифест).

---

## 10. Платформенное доказательство: `/CompareCfg` и `/MergeCfg`

Оба режима — batch-команды Конфигуратора, а не GUI, поэтому проверка
автоматическая. Синтаксис и проверенные факты взяты из проекта VendorMerge
(см. §13), здесь приведены только нужные режиму `pair` выводы.

### 10.1 `/CompareCfg` — двусторонняя разница без изменения базы

```text
/F <ib> /CompareCfg
  -FirstConfigurationType  MainConfiguration
  -SecondConfigurationType File
  -SecondConfigurationKey  right.cf
  -MappingRule ByObjectIDs
  -IncludeChangedObjects -IncludeDeletedObjects -IncludeAddedObjects
  -ReportType Brief -ReportFormat txt
  -ReportFile compare.report.txt
  -Out compare.log
```

| Факт | Значение для режима |
|---|---|
| База не меняется | сравнение безопасно и повторяемо |
| Сведения о поддержке не нужны | пара в свежей ИБ работает |
| `-MappingRule ByObjectIDs` | основной режим: объект сопоставляется по `uuid` |
| `-MappingRule ByObjectName` | кейс `collision`, где `uuid` разные |
| Отчёт `Brief/txt` — UTF-16, строки через табуляцию | нужен разбор и перевод в UTF-8 |
| Маркеры отчёта | `***` изменён, `-->` только в основной, `<---` только во второй, `^` изменён порядок |
| Имена классов — русские | нужен словарь `ru ↔ en` из ресурсов платформы |

Разбор отчёта даёт `compare.report.json`:

```json
{"objects": [{"full_name": "Документ.<Kind>_<uuidhex>", "kind": "Document",
              "name": "<Kind>_<uuidhex>", "state": "changed",
              "properties": [{"name": "ДлинаНомера", "xml_name": "NumberLength",
                              "state": "changed"}]}]}
```

Сверка с `pair.json.delta` — инвариант I9. Любой лишний объект, свойство или
маркер состояния = провал.

### 10.2 `/MergeCfg` — фактическое объединение

```text
/F <ib> /MergeCfg right.cf -Settings MergeSettings.xml
  -IncludeUnresolvedReferences [auto|on|off]
  [-Extension <имя>] [-Force]
  -Out merge.log
```

`MergeSettings.xml` генерируется режимом из заявленного кейса, а не пишется
руками. Минимум для пары:

```xml
<Settings version="2.20" platformVersion="8.3.27.2214"
          xmlns="http://v8.1c.ru/8.3/config/merge/settings">
  <MainConfiguration><Name>…</Name><Version>…</Version><Vendor/></MainConfiguration>
  <SecondConfiguration><Name>…</Name><Version>…</Version><Vendor/></SecondConfiguration>
  <Parameters>
    <ConfigurationsRelation>ConfigurationsNotRelated</ConfigurationsRelation>
    <AllowMainConfigurationObjectDeletion>false</AllowMainConfigurationObjectDeletion>
    <CopyObjectsMode>false</CopyObjectsMode>
  </Parameters>
  <Objects>
    <Object fullName="Document.<Kind>_<uuidhex>">
      <MergeRule>MergePrioritizingSecondConfiguration</MergeRule>
    </Object>
  </Objects>
</Settings>
```

Проверенные правила, на которые опирается генерация:

| Правило | Значение |
|---|---|
| Допустимые `MergeRule` | `DoNotMerge`, `GetFromSecondConfiguration`, `MergePrioritizingMainConfiguration`, `MergePrioritizingSecondConfiguration`, `MergeWithExternalTool` |
| Умолчание для «дважды изменённого» | `GetFromSecondConfiguration` |
| Файл хранит только отличия от умолчания | генерируем минимальный файл |
| `<Vendor>` — компания, а не конфигурация | заполняется отдельно |
| `ConfigurationsRelation` | `ConfigurationsNotRelated` по умолчанию; для «потомка» — явно |
| `ObjectOrder` | `GetFromMainConfiguration` / `GetFromSecondConfiguration` — ось кейса `child-reorder` |
| `/MergeCfg` отказывает конфигурации на поддержке | наша пара — свежая ИБ без поддержки, отказа быть не должно |

Результат `platform-merge.cf` загружается в свежую ИБ, выгружается в XML и
сравнивается с `merged/` (инвариант I10).

### 10.3 Тела и `id`

Если кейс `body` меняет форму, действует платформенное правило склейки:
элементы формы сопоставляются по `id`, а не по имени; `id` — не identity,
identity — имя (регистронезависимое). Отсюда требования к генератору тел:

1. `id` существующих элементов **сохраняются** между сторонами (иначе
   платформа увидит перестройку, а не изменение).
2. Новым элементам — `max(pool) + 1`, без компактификации.
3. Пулы: элементы + `AutoCommandBar`, реквизиты, команды, колонки (отдельно
   внутри реквизита).
4. У форм расширений диапазон `id` сдвинут (порядка `1 000 000`), чтобы не
   пересекаться с основной конфигурацией.

Поэтому `bodies/forms/` обязана уметь выдавать стабильные `id` от
`(объект, форма, элемент)` — так же детерминированно, как `uuid`.

---

## 11. Что делает потребитель (ручной путь)

| Шаг | Действие | Ожидаемый результат |
|---|---|---|
| 1 | открыть `left.cf` как основную конфигурацию | — |
| 2 | «Сравнить, объединить с конфигурацией из файла» → `right.cf` | ровно `delta`, без добавленных/удалённых объектов |
| 3 | объединить по правилу `merge.rule` | результат совпадает с `merged/` |
| 4 | (опционально) сравнить `left` с самим собой | пустой отчёт (control) |

Автоматический путь (§10) даёт тот же ответ без GUI.

---

## 12. Ограничения

| Вопрос | Решение |
|---|---|
| `/CompareCfg` и `/MergeCfg` — команды Конфигуратора, не `ibcmd` | `platform/designer.py`; `ibcmd` остаётся для двух кругов |
| Отчёт на русском, классы локализованы | словарь `ru ↔ en` строится из ресурсов платформы, а не пишется руками |
| Некоторые свойства тянут зависимые | `platform_delta` с причиной; незаписанное отличие = провал |
| Свойства, влияющие на identity (имя, `uuid`) | отдельные кейсы 4–5, не смешиваются с 2–3 |
| Регистры требуют регистратора | база пары содержит того же регистратора с тем же `uuid` |
| Расширения | два `.cfe` над одной базой; общий `ExtendedConfigurationObject` |
| Внешние обработки/отчёты | два `.epf`/`.erf` с общим `uuid` корня |
| Формы: `id` — не identity | правила §10.3 |

---

## 13. Источники фактов

Проверено проектом VendorMerge (`VendorMerge.7z`), документы:

| Документ | Что взято |
|---|---|
| `docs/COMPARE-CFG.md` | синтаксис `/CompareCfg`, маркеры и формат отчёта, `-MappingRule`, работа без поддержки |
| `docs/MERGE-SETTINGS.md` | структура `MergeSettings.xml`, значения `MergeRule`, `ConfigurationsRelation`, `ObjectOrder` |
| `docs/MERGE-SETTINGS-FACTS.md` | F-001…F-024: допустимые значения, умолчание `GetFromSecondConfiguration`, «файл хранит только отличия» |
| `docs/TERMINOLOGY.md` | роли `main_cfg` / `second_cfg` / `old_vendor_cfg`, режимы `LoadCfg` / `MergeCfg` / `UpdateCfg` |
| `docs/FORM-ID-ALLOCATION.md` | `id` — не identity; сохранение `id`; `max+1`; сдвиг пулов расширений |
| `docs/PLATFORM-FORM-MERGE.md` | склейка элементов формы по `id`, поведение удалений и порядка |

VendorMerge — **источник знаний, не зависимость**: режим `pair` ничего из него
не импортирует и не требует его наличия.

---

## 14. Критерии готовности режима

1. Для каждого вида и каждого свойства есть control-пара и property-пара
   (или `excluded`/`not_applicable` с причиной).
2. I1–I10 проверяются автоматически; I9–I10 — на платформе.
3. Ни одна пара не содержит незаявленного отличия ни в сгенерированном виде,
   ни после двух кругов, ни в отчёте `/CompareCfg`.
4. `pair.json` достаточен, чтобы потребитель проверил свой отчёт сравнения
   без доступа к генератору.
5. Кейсы 1–12 покрыты для пилотных видов (`Document`, `Catalog`, `Task`,
   `InformationRegister`, `CommonModule`) и расширены на остальные виды.
