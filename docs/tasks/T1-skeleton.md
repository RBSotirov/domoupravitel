# T1: Skeleton на Django проекта

Repo: `domoupravitel` (private). Прочети `CLAUDE.md` преди да започнеш.

## Контекст (проверено 12.12.2026)
- Repo-то е празно, има само `CLAUDE.md`, `.gitignore` и `docs/tasks/`.
- Целта на проекта е в `CLAUDE.md`. Тази задача прави само скелета, без домейн модели
  (те са в T2 и следващите).
- App-ът ще върви като Docker Compose stack на Linux сървър (Docker Compose v2) и ще се
  deploy-ва ръчно през Komodo. Reverse proxy с TLS ще се сложи пред него по-късно,
  не е част от задачата.
- Средата, в която работиш, може да няма Python. Тестовете ще се пуснат отделно на сървъра.
- UNKNOWN: публичният хост (поддомейн), SMTP доставчикът, портът, на който ще слуша
  app-ът на сървъра. Не ги измисляй: env variables с безопасни defaults.

## Какво да се направи
1. Django 5.2 LTS проект с package `domoupravitel/` (settings, urls, wsgi, asgi) и app
   `apps/core/`. Структура по `CLAUDE.md`.
2. Settings само от environment variables (без допълнителни библиотеки за config):
   - `DJANGO_SECRET_KEY` (задължителен, когато `DJANGO_DEBUG` не е включен; без него
     app-ът да не тръгва), `DJANGO_DEBUG` (default off), `DJANGO_ALLOWED_HOSTS` и
     `DJANGO_CSRF_TRUSTED_ORIGINS` (comma-separated).
   - База: `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`,
     `POSTGRES_PORT`. Ако `POSTGRES_HOST` липсва, ползвай SQLite файл (само за локални
     тестове и разработка).
   - `LANGUAGE_CODE="bg"`, `TIME_ZONE="Europe/Sofia"`, `USE_TZ=True`.
   - Security настройки, когато DEBUG е off: `SECURE_PROXY_SSL_HEADER`
     (`HTTP_X_FORWARDED_PROTO`), `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`,
     `SECURE_CONTENT_TYPE_NOSNIFF`, `X_FRAME_OPTIONS="DENY"`. HSTS и SSL redirect да са
     управлявани от env и изключени по default (TLS се прави от proxy-то).
   - Static файлове чрез WhiteNoise, `STATIC_ROOT=/app/staticfiles`.
     `MEDIA_ROOT` от env (default `/app/media`).
3. Healthcheck endpoint `GET /healthz`: JSON `{"status": "ok", "db": "ok"}` с HTTP 200;
   ако заявка `SELECT 1` към базата гръмне, `{"status": "error", "db": "error"}` с 503.
   Без login, без кеширане, без информация за версии или грешки в отговора.
4. Начална страница `/` с базов шаблон `templates/base.html` (mobile-first, viewport meta,
   `lang="bg"`) и текст „Домоуправител“. Django admin на `/admin/`.
5. `Dockerfile`: `python:3.12-slim`, non-root user, `pip install -r requirements.txt`,
   `collectstatic` при build, старт с gunicorn на порт 8000. `HEALTHCHECK` към `/healthz`
   (с Python stdlib, без curl в image-а). Отделен entrypoint скрипт, който пуска
   `migrate --noinput` и после gunicorn.
6. `compose.yaml` с два service-а:
   - `db`: `postgres:16-alpine`, named volume за данните, `pg_isready` healthcheck,
     без публикуван порт.
   - `app`: build от `Dockerfile`, `depends_on` db с `condition: service_healthy`,
     `env_file: .env`, named volume за media, порт `${APP_BIND:-127.0.0.1}:${APP_PORT:-8000}:8000`,
     `restart: unless-stopped`.
   - Собствена Docker мрежа само за двата service-а.
7. `.env.example` с всички променливи и фиктивни стойности (`change-me`), с кратък
   коментар на български за всяка. `.env` остава в `.gitignore` (вече е там).
8. `requirements.txt` (Django ~=5.2, psycopg[binary] 3, gunicorn, whitenoise) и
   `requirements-dev.txt` (`-r requirements.txt`, pytest, pytest-django, ruff), с pin-нати
   minor версии.
9. `pyproject.toml` с конфигурация на ruff (line-length 100, правила E, F, I, B, UP, DJ)
   и pytest (`DJANGO_SETTINGS_MODULE`, `testpaths = ["tests"]`).
10. Тестове в `tests/` (SQLite, без мрежа):
    - `/healthz` връща 200 и очаквания JSON;
    - `/healthz` връща 503, когато базата гърми (mock на cursor-а);
    - `/` връща 200 и съдържа „Домоуправител“;
    - settings без `DJANGO_SECRET_KEY` и с DEBUG off хвърлят грешка.
11. `README.md` на български: какво е проектът (2–3 изречения), локална разработка
    (venv, pytest, ruff), стартиране с `docker compose up -d --build` и как се създава
    superuser (`docker compose exec app python manage.py createsuperuser`).

## Какво да НЕ се пипа
- Без домейн модели (сгради, обекти, такси, плащания): те са в T2+.
- Без HTMX и JS файлове засега; без CDN линкове.
- Без reverse proxy, TLS, backup, email/SMTP, Celery или Redis.
- Не променяй `CLAUDE.md` и `docs/tasks/`.

## Ограничения
- Всички правила от `CLAUDE.md` важат (без реални външни заявки, без лични данни и тайни).
- Не стартирай контейнери и не пипай нищо извън checkout-а.
- Ако не можеш да пуснеш `pytest` и `ruff`, напиши в commit message-а
  `Tests NOT run: <причина>`.

## Quality gate
- Преглеждам diff-а преди merge.
- На сървъра в отделен worktree: `pytest` и `ruff check . && ruff format --check .`
  минават; `docker compose up -d --build` с тестов `.env` тръгва, двата контейнера са
  healthy и `/healthz` връща 200.
- Първото реално пускане на сървъра го правя аз.
