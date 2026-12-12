# Домоуправител

Self-hosted уеб приложение за управление на етажна собственост по ЗУЕС: книга на ЕС,
такси и задължения по фондове, плащания, разходи, отчети и личен акаунт за всеки
собственик. Всичко, специфично за сградата, се въвежда от admin панела.

## Локална разработка

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
DJANGO_DEBUG=1 python manage.py migrate
DJANGO_DEBUG=1 python manage.py runserver
pytest
ruff check . && ruff format --check .
```

Ако `POSTGRES_HOST` не е зададен, се ползва SQLite (`db.sqlite3`).

## Docker

```bash
cp .env.example .env   # сменете стойностите change-me
docker compose up -d --build
docker compose exec app python manage.py createsuperuser
```

Без `.env` файл `docker compose` спира веднага. Състоянието се проверява на `/healthz`.
Ако смените `DJANGO_MEDIA_ROOT`, вие отговаряте за правата на тази папка (контейнерът
работи като non-root потребител).

## Настройки

Всички настройки идват от environment variables, вижте `.env.example`. TLS и HSTS
се настройват от бъдещия reverse proxy.

## Регистър

Сгради, входове, обекти, лица и кой какъв е в кой обект (`apps/registry`) се въвеждат от
Django admin.

```bash
python manage.py import_units <building_id> обекти.csv [--dry-run]   # вж. docs/units-import.md
python manage.py check_registry
DJANGO_DEBUG=1 python manage.py seed_demo
```

- `check_registry`: изход 0, ако идеалните части на всяка сграда са 100% (±0.0010) и всеки
  активен обект има собственик днес; иначе изход 1. Празна база също е изход 0.
- `seed_demo`: само за разработка (`DJANGO_DEBUG=1`, иначе отказва без `--force`);
  създава фалшив „Демо блок“ и е идемпотентна. Не се пуска на production.

## Задължения

Фондове, видове задължения и месечно начисляване (`apps/billing`) се въвеждат от Django
admin („Такси и задължения“). Подробности и примери: `docs/charges.md`.

```bash
python manage.py create_default_funds <building_id>
python manage.py generate_charges 2026-01 [--building ID] [--dry-run]
```

- `create_default_funds`: създава началните фондове „Поддръжка“, „Ремонт и обновяване“,
  „Аварии“ (идемпотентно; само за първоначална настройка).
- `generate_charges`: начислява за месеца; повторно пускане не променя записаното.
  Разликите със записаното се показват като предупреждения. `--dry-run` не записва нищо.
- Admin: Периоди → „Начисли за месец“ (преглед → потвърждение); „Затвори избраните периоди“
  спира начисляването за месеца.
- Еднократно задължение (напр. ремонт на покрива): вид със „Еднократно“, `valid_from` = месецът
  на начисляване, `due_date` = падеж; начислява се веднъж на обект.
