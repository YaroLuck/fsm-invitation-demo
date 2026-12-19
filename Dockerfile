# Образ демо-приложения: Django + DRF + django-fsm + graphviz для диаграмм.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_DB_PATH=/data/db.sqlite3

# graphviz (бинарник dot) нужен для рендера SVG-диаграммы состояний,
# fonts-dejavu — чтобы в SVG корректно отображалась кириллица.
RUN apt-get update \
    && apt-get install -y --no-install-recommends graphviz fonts-dejavu-core curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN python manage.py collectstatic --noinput

RUN mkdir -p /data
VOLUME ["/data"]
EXPOSE 8000

COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]

CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--timeout", "60"]
