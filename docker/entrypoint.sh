#!/bin/sh
set -eu

python manage.py migrate --noinput

exec gunicorn domoupravitel.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers "${GUNICORN_WORKERS:-3}" \
    --access-logfile - \
    --error-logfile -
