#!/bin/sh
# Точка входа контейнера: миграции + демо-данные, затем команда из CMD.
set -e

python manage.py migrate --noinput

if [ "${DEMO_SEED:-1}" = "1" ]; then
    python manage.py seed_demo || true
fi

exec "$@"
