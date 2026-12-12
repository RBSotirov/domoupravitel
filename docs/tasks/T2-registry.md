# T2: Регистър на етажната собственост (книга на ЕС)

Repo: `domoupravitel` (private). Прочети `CLAUDE.md` преди да започнеш.

## Контекст (проверено 12.12.2026)
- T1 е merge-нат: Django 5.2 skeleton, `apps/core`, `/healthz`, pytest + ruff, compose
  с postgres. Тестовете вървят на SQLite in-memory (`domoupravitel.settings_test`).
- Тази задача добавя регистъра: сграда, входове, обекти, хора и кой какъв е в кой обект.
  Всичко се въвежда от Django admin. Нищо специфично за реалната сграда не е в кода.
- Реалната сграда има около 100 обекта и **един вход** (потвърдено 12.12.2026). Блокът е
  една етажна собственост: идеалните части се смятат на ниво `Building` и трябва да дават
  100%. Моделът `Entrance` остава (app-ът трябва да работи и за сгради с няколко входа).
  Обектите ще се въвеждат с CSV импорт, а единичните промени ръчно в admin.
- Таксите, фондовете и плащанията НЕ са част от T2 (те са T3–T5), но моделите тук трябва
  да дават нужните данни за тях: етаж, вид, площ, идеални части, брой обитатели и
  собственици с периоди.
- UNKNOWN (остави `TODO:`, не измисляй):
  - точният брой обекти;
  - дали ще трябва импорт на собственици от CSV (засега не).

## Какво да се направи
1. Нов app `apps/registry` с модели (имена на английски, `verbose_name` на български):
   - `Building`: `name`, `address`, `eises_id` (optional, идентификатор в ЕИСЕС),
     `note` (optional). `__str__` = name.
   - `Entrance`: `building` (FK, PROTECT), `name` (напр. „А“, „Вход 1“), `note`.
     Колоната `entrance` в CSV импорта е по избор: ако сградата има точно един вход, празна
     стойност значи този вход.
     Уникално (`building`, `name`).
   - `Unit` (самостоятелен обект): `entrance` (FK, PROTECT), `number` (текст, напр. „12“,
     „Г3“), `floor` (`SmallIntegerField`; 0 = партер, отрицателно = сутерен),
     `kind` (choices: apartment/garage/shop/office/storage/other, с български етикети),
     `area_m2` (`DecimalField(max_digits=8, decimal_places=2)`, > 0),
     `ideal_share_pct` (`DecimalField(max_digits=7, decimal_places=4)`, 0–100),
     `residents_count` (`PositiveSmallIntegerField`, default 0; брой обитатели за такси
     „на човек“, без лични данни за тях), `is_active` (default True), `note`.
     Уникално (`entrance`, `number`). Ordering: вход, етаж, номер.
   - `Person`: `full_name`, `email` (optional), `phone` (optional), `note`.
     **Никакво ЕГН, дата на раждане или адрес на лице.** Без връзка към Django user засега
     (акаунтите са T6).
   - `Occupancy`: `unit` (FK, PROTECT), `person` (FK, PROTECT),
     `role` (choices: owner/tenant/resident, с български етикети),
     `valid_from` (date), `valid_to` (date, optional, празно = сега),
     `fee_exempt` (bool, default False), `fee_exempt_reason` (задължителна, ако е
     освободен), `note`.
     Валидация в `clean()`: `valid_to` ≥ `valid_from`; един и същи човек да няма две
     застъпващи се записа с една и съща роля за един обект.
     Помощни методи/QuerySet: `active_on(date)`, `Unit.owners_on(date)`.
2. Идеални части: функция `ideal_share_report(building)` връща сума и разлика до 100.0000.
   Допуск: ±0.0010. Да НЕ блокира записа на отделен обект (докато се въвеждат, сумата
   естествено не е 100). Показва се:
   - в admin на `Building` като колона „Идеални части“ (сума и ✓/⚠);
   - в management command `check_registry`, който излиза с код ≠ 0, ако някоя сграда не е
     на 100% или има активен обект без собственик към днешна дата.
3. Django admin на български за всички модели: `list_display`, `list_filter`
   (вход, етаж, вид, роля, активен), `search_fields` (номер на обект, име на човек),
   `Occupancy` като inline в `Unit` и в `Person`, `Entrance` inline в `Building`.
   Само staff потребители (стандартният admin).
4. CSV импорт на обекти:
   - Обща логика в `apps/registry/importers.py`, ползвана от двете входни точки по-долу.
   - Колони (заглавен ред задължителен): `entrance`, `number`, `floor`, `kind`, `area_m2`,
     `ideal_share_pct`, `residents_count`. `kind` приема и английската стойност, и
     българския етикет.
   - Encoding UTF-8 (и UTF-8 с BOM от Excel). Разделител `,` или `;` (автоматично).
     Десетична запетая е позволена (`63,45`).
   - Upsert по (`entrance`, `number`) в дадена сграда; липсващ вход се създава.
     Обекти, които ги няма в CSV-то, НЕ се трият и НЕ се деактивират.
   - Валидация на всеки ред; при поне една грешка не се записва нищо (една транзакция).
     Грешките се връщат с номер на ред и поле.
   - Dry-run: показва колко обекта ще се създадат/обновят и новата сума на идеалните части.
   - Management command: `import_units <building_id> <file.csv> [--dry-run]`.
   - В admin: бутон „Импорт на обекти от CSV“ на страницата на `Building` → форма за
     качване → preview (dry-run) → потвърждение → запис. Стандартен Django admin view,
     без външни библиотеки.
   - `docs/units-import.md` на български: формат, пример с 3 реда, какво прави и не прави.
5. Демо данни: management command `seed_demo`, който създава фалшив блок „Демо блок“ с
   2 входа и 12 обекта (вкл. 1 гараж и 1 магазин на партер), идеални части точно 100%,
   6 фалшиви собственици („Иван Тестов“, `ivan@example.com`, ...) и 1 наемател.
   Идемпотентен (втори пуск не дублира). Само за разработка: не се пуска автоматично.
6. Миграции за `registry` (commit-ват се).
7. Тестове в `tests/` (SQLite, без мрежа):
   - модели: уникалности, валидации на `Occupancy` (периоди, застъпване, задължителна
     причина при освобождаване), `owners_on`;
   - `ideal_share_report`: точно 100, под, над, в допуска;
   - импорт: `,` и `;`, BOM, десетична запетая, български `kind`, upsert на съществуващ
     обект, грешен ред → нищо не е записано, dry-run не пише;
   - admin: страниците за всеки модел връщат 200 за superuser; импорт view-то за не-staff
     пренасочва към login;
   - `check_registry` кодове на изход; `seed_demo` е идемпотентен и дава 100%.
8. `README.md`: кратка секция „Регистър“ с командите `import_units`, `check_registry`,
   `seed_demo`.

## Какво да НЕ се пипа
- Без такси, фондове, начисления, плащания, разходи (T3–T5).
- Без login за живущи, покани и акаунти (T6). Без връзка `Person` ↔ Django `User`.
- Без HTMX/JS, без външни библиотеки (стандартният `csv` модул стига).
- Не променяй `CLAUDE.md`, `docs/tasks/`, `compose.yaml`, `Dockerfile` и settings
  (освен добавяне на `apps.registry` в `INSTALLED_APPS`).

## Ограничения
- Всички правила от `CLAUDE.md` важат. Тестови и демо данни са очевидно фалшиви.
  Никакви реални имена, адреси или телефони, дори „за пример“ в документацията.
- Пари и проценти: само `Decimal`, никога `float` (и при парсването на CSV).
- Commit message-ът задължително завършва с един от двата реда:
  `Tests: pytest N passed, ruff clean` (ако си ги пуснал) или
  `Tests NOT run: <причина>`.

## Quality gate
- Преглеждам diff-а преди merge.
- На сървъра в отделен worktree: `pytest` и `ruff check . && ruff format --check .`
  минават.
- След deploy: `seed_demo` не се пуска на production. Реалните обекти ги импортирам аз
  от CSV, а `check_registry` трябва да покаже 100%.
