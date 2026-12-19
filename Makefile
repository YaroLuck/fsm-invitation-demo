# Makefile демо-проекта: короткие команды для локальной разработки и CI.
#
#   make install && make run     — поставить зависимости и поднять сервер
#   make test lint               — проверки, которые выполняет GitHub Actions
#   make smoke                   — end-to-end проверка через REST API
#   make up                      — то же самое в Docker

PYTHON ?= .venv/bin/python
PIP    ?= .venv/bin/pip
RUFF   ?= .venv/bin/ruff
PORT   ?= 8000
BASE_URL ?= http://127.0.0.1:$(PORT)
IMAGE  ?= fsm-invitation-demo:local

.DEFAULT_GOAL := help
.PHONY: help venv install run migrate seed reset test lint format check docs smoke \
        docker-build docker-run up down logs clean

help:  ## Показать список команд
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

venv:  ## Создать виртуальное окружение .venv
	python3 -m venv .venv
	$(PIP) install --upgrade pip

install: venv  ## Установить зависимости (включая dev)
	$(PIP) install -r requirements-dev.txt

migrate:  ## Применить миграции
	$(PYTHON) manage.py migrate

seed: migrate  ## Наполнить базу демо-данными
	$(PYTHON) manage.py seed_demo

reset:  ## Пересоздать демо-данные
	$(PYTHON) manage.py seed_demo --reset

run: seed  ## Запустить сервер разработки на http://127.0.0.1:$(PORT)
	$(PYTHON) manage.py runserver 127.0.0.1:$(PORT)

test:  ## Прогнать тесты
	$(PYTHON) manage.py test invitations

lint:  ## Ruff: ошибки и стиль
	$(RUFF) check .
	$(RUFF) format --check .

format:  ## Ruff: исправить автоматически
	$(RUFF) check . --fix
	$(RUFF) format .

check: lint test  ## Всё, что проверяет CI
	$(PYTHON) manage.py makemigrations --check --dry-run --noinput

docs:  ## Собрать документацию автомата в docs/ (HTML, SVG, DOT, JSON)
	$(PYTHON) manage.py export_fsm_docs --output docs

smoke:  ## End-to-end проверка запущенного приложения через REST
	BASE_URL=$(BASE_URL) ./scripts/smoke.sh

docker-build:  ## Собрать Docker-образ
	docker build -t $(IMAGE) .

docker-run: docker-build  ## Запустить контейнер на порту $(PORT)
	docker run --rm -p $(PORT):8000 $(IMAGE)

up:  ## docker compose up --build
	docker compose up --build

down:  ## docker compose down
	docker compose down

logs:  ## Логи контейнера
	docker compose logs -f

clean:  ## Удалить артефакты и базу демо-данных
	rm -rf .ruff_cache data staticfiles docs
	find . -path ./.venv -prune -o -name '__pycache__' -type d -print0 | xargs -0 rm -rf
