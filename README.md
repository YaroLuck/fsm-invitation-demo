# Конечный автомат статусов приглашения на Django + django-fsm

[![CI](https://github.com/YaroLuck/fsm-invitation-demo/actions/workflows/ci.yml/badge.svg)](https://github.com/YaroLuck/fsm-invitation-demo/actions/workflows/ci.yml)
[![GitHub Pages](https://img.shields.io/badge/pages-документация%20автомата-1e3a8a)](https://yaroluck.github.io/fsm-invitation-demo/)
![Python](https://img.shields.io/badge/python-3.10%2B-3776ab)
![Django](https://img.shields.io/badge/Django-5.2%20LTS-092e20)
![django-fsm](https://img.shields.io/badge/django--fsm-5.1-00b140)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Прототип, который показывает, как вести объект с несколькими статусами через
специализированную библиотеку конечных автоматов, а не через `if/elif` в сервисах.

* **Библиотека автомата:** [`django-fsm`](https://pypi.org/project/django-fsm/) 5.1
  (классический API: `FSMField` + декоратор `@transition`).
* **Домен:** приглашение гостя на событие — 8 статусов, 9 переходов, условия,
  права, обработка ошибок (`on_error`), аудит и оптимистичная блокировка.
* **REST API:** Django REST Framework. Клиент **не знает** правил процесса: он
  спрашивает у API «какие переходы сейчас доступны?» и рисует кнопки.
* **Django admin:** кнопки переходов прямо в форме объекта, диаграмма состояний,
  массовые действия — всё через тот же код автомата.
* **Клиент:** минимальное одностраничное приложение на ванильном JS, ходит
  **только** через REST API.
* **CI/CD:** GitHub Actions — линт, тесты, проверка миграций, сборка и публикация
  Docker-образа в GHCR, smoke-тест контейнера и публикация документации автомата
  на GitHub Pages. Секреты не нужны, используется встроенный `GITHUB_TOKEN`.

![Диаграмма состояний приглашения](docs/state-machine.svg)

Диаграмма генерируется из кода модели (`make docs`, эндпоинт `/api/chart.svg`),
поэтому не может «отстать» от реализации.

---

## Содержание

- [Быстрый старт](#быстрый-старт)
- [Демо-пользователи](#демо-пользователи)
- [Что посмотреть в первую очередь](#что-посмотреть-в-первую-очередь)
- [Как устроен автомат](#как-устроен-автомат)
- [REST API](#rest-api)
- [Django admin](#django-admin)
- [Клиент](#клиент)
- [Тесты](#тесты)
- [CI/CD в GitHub Actions](#cicd-в-github-actions)
- [Команды управления](#команды-управления)
- [Структура проекта](#структура-проекта)
- [Настройки](#настройки)
- [Ограничения прототипа](#ограничения-прототипа)

---

## Быстрый старт

### Вариант 1 — локально (Python 3.10+, нужен `graphviz` для SVG)

```bash
make install      # создаст .venv и поставит зависимости (включая ruff)
make run          # миграции + демо-данные + сервер на http://127.0.0.1:8000
```

Без `make`:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo        # демо-пользователи, события, 11 приглашений
.venv/bin/python manage.py runserver 8000
```

`graphviz` (бинарник `dot`) нужен только для SVG-диаграммы:
`sudo apt install graphviz fonts-dejavu-core`. Без него приложение работает,
а вместо картинки отдаётся заглушка и DOT-исходник.

### Вариант 2 — Docker

```bash
docker compose up --build      # http://localhost:8000
```

В образе уже есть `graphviz` и шрифты; при старте выполняются миграции и
наполнение демо-данными (`DEMO_SEED=1`). SQLite живёт в volume `db-data`.
Приложение запускается под gunicorn, статику отдаёт WhiteNoise — поэтому всё
работает и при `DJANGO_DEBUG=0` (именно так его проверяет CI).

Отдельно собрать и запустить образ:

```bash
make docker-run PORT=8000      # == docker build + docker run -p 8000:8000
```

### Вариант 3 — готовый образ из GHCR

CI публикует образ в GitHub Container Registry (теги `latest`, `main`, `sha-<rev>`,
`v*`):

```bash
docker pull ghcr.io/yaroluck/fsm-invitation-demo:latest
docker run -d -p 8000:8000 -e DJANGO_DEBUG=0 -e DJANGO_ALLOWED_HOSTS='*' \
  ghcr.io/yaroluck/fsm-invitation-demo:latest
```

Первая публикация создаёт пакет приватным — чтобы `docker pull` работал без
логина, переключите видимость пакета в *Public* (см. раздел про CI ниже).

### Что откроется

| URL | Что это |
| --- | --- |
| `/` | REST-клиент (таблица приглашений, кнопки переходов, журнал, диаграмма) |
| `/admin/` | Django-админка с кнопками переходов |
| `/api/` | Корень API (список всех эндпоинтов) |
| `/api/chart.svg` | Диаграмма автомата со счётчиками по статусам |
| `docs/index.html` | Сгенерированная документация автомата (в CI публикуется на GitHub Pages) |

## Демо-пользователи

Создаются командой `seed_demo`:

| Логин / пароль | Роль | Что может в автомате |
| --- | --- | --- |
| `admin` / `admin123` | staff + superuser | всё, включая вход в `/admin/` |
| `manager` / `manager123` | право `invitations.can_cancel_invitation` | `send`, `retry_send`, `remind`, `expire`, `cancel` |
| `guest` / `guest123` | обычный пользователь | действия гостя: `mark_viewed`, `accept`, `decline`, `withdraw` |

Права проверяет сам автомат (`permission=...` в декораторе), а не view: один и тот
же запрет действует и в REST API, и в админке, и в массовых действиях.

## Что посмотреть в первую очередь

1. **Клиент `/`** → войдите как `manager`. Доступные кнопки для каждого
   приглашения разные: их набор приходит из API, а не зашит в интерфейс.
2. Приглашение «Наталья Орлова» — событие уже началось, поэтому `send`
   заблокирован, и кнопка показывает причину («Событие … уже началось»).
3. Приглашение «Сергей Зайцев» — места закончились, `accept` заблокирован
   условием `has_free_seats`.
4. Приглашение «Кирилл Лебедев» — статус «Ошибка доставки»: сработал
   `on_error=FAILED` при имитации сбоя почты. Есть переход `retry_send`.
5. Войдите как `guest` — кнопки организатора исчезнут, останутся действия гостя.
6. В админке `/admin/invitations/invitation/` те же переходы — кнопками;
   в списке есть ссылка на диаграмму состояний.
7. `POST /api/invitations/{id}/transitions/accept/` из-под `guest`, когда мест
   нет, возвращает **409** с машиночитаемой причиной (см. ниже).

## Как устроен автомат

Всё объявляется в модели — библиотека следит за статусом сама
([`invitations/models.py`](invitations/models.py)):

```python
class Invitation(FSMModelMixin, ConcurrentTransitionMixin, models.Model):
    # protected=True — прямое присваивание invitation.state = "sent" запрещено
    state = FSMField(
        "Статус",
        default=InvitationState.DRAFT,
        choices=InvitationState.choices,
        protected=True,
        db_index=True,
    )

    @transition(
        field=state,
        source=InvitationState.DRAFT,
        target=InvitationState.SENT,
        conditions=[this.event_not_started],  # guard + человекочитаемая причина
        permission=this.can_manage,  # проверка прав на объекте
        on_error=InvitationState.FAILED,  # сбой доставки -> аварийный статус
        label="Отправить",
    )
    def send(self) -> None:
        self.delivery_error = ""
        deliver_invitation(self)  # может бросить DeliveryError
        self.sent_at = timezone.now()

    def event_not_started(self) -> State.CONDITION:
        """Событие ещё не началось"""
        if self.event_id and self.event.is_started:
            return State.CONDITION(False, f"Событие «{self.event.title}» уже началось")
        return State.CONDITION(True)
```

Что здесь используется из `django-fsm` и зачем:

| Механизм | Где | Зачем |
| --- | --- | --- |
| `FSMField(protected=True)` | `Invitation.state` | статус нельзя поменять присваиванием или через сериализатор |
| `@transition(source, target)` | 9 методов | рёбра автомата; вызов из неверного статуса → `TransitionNotAllowed` |
| `source=[...]`, `target=RETURN_VALUE(...)` | `remind` | самопетля: напоминание не меняет статус |
| `conditions=[this.<метод>]` + `State.CONDITION` | `event_not_started`, `has_free_seats`, `is_overdue` | guard-ы с причиной отказа, которая доезжает до UI |
| `permission=this.can_manage` | `send`, `remind`, `expire`, `retry_send` | права как функция от пользователя |
| `permission="invitations.can_cancel_invitation"` | `cancel` | права как строковый Django-permission |
| `permission=None` | `mark_viewed`, `accept`, `decline`, `withdraw` | действия гостя — любому аутентифицированному |
| `on_error=InvitationState.FAILED` | `send`, `retry_send` | побочный эффект упал → аварийный статус сохраняется |
| `custom={"payload": ["reason"]}` | `decline` | API сам понимает, какие поля тела запроса принимает переход |
| `post_transition` сигнал | `invitations/signals.py` | журнал переходов (аудит) без единой строчки в бизнес-коде |
| `ConcurrentTransitionMixin` | `Invitation` | оптимистичная блокировка: устаревшая копия не перезапишет статус |
| `django_fsm.chart` | `invitations/charts.py` | DOT/SVG-диаграмма из объявления автомата |

Статусы: `draft`, `sent`, `viewed`, `accepted`, `declined`, `expired`,
`cancelled` и `failed`. Терминальные (нет исходящих переходов): `expired`,
`cancelled`.

Переходы (полная таблица — в `docs/index.html` или `GET /api/chart/`):

| Переход | Из → В | Условия | Права | Особенность |
| --- | --- | --- | --- | --- |
| `send` | draft → sent | событие не началось | `can_manage` | `on_error=failed` |
| `retry_send` | failed → sent | событие не началось | `can_manage` | `on_error=failed` |
| `mark_viewed` | sent → viewed | — | любой | действие гостя |
| `remind` | sent → sent, viewed → viewed | — | `can_manage` | `RETURN_VALUE`, самопетля |
| `accept` | viewed/declined → accepted | событие не началось, есть места | любой | |
| `decline` | sent/viewed/accepted → declined | событие не началось | любой | payload `reason` |
| `withdraw` | accepted → viewed | — | любой | освобождает место |
| `expire` | sent/viewed/declined → expired | срок ответа истёк | `can_manage` | обычно из cron |
| `cancel` | draft/sent/viewed/declined/failed → cancelled | — | `can_cancel_invitation` | |

Единая точка выполнения перехода — `perform_transition()`
([`invitations/fsm.py`](invitations/fsm.py)): проверяет права, вызывает метод,
сохраняет объект (в том числе аварийный статус при `on_error`) и пробрасывает
исключения автомата наружу. Её используют и REST API, и админка, и команды —
поэтому правила не «разъезжаются» между интерфейсами.

## REST API

Авторизация — сессия (для клиента) или HTTP Basic (для curl/скриптов).
Чтение открыто всем, изменения и переходы требуют авторизации.

| Метод и путь | Назначение |
| --- | --- |
| `GET /api/` | корень API |
| `GET /api/health/` | живость + счётчики (для smoke-теста) |
| `GET /api/invitations/` | список; фильтры `state`, `event`, `search`, `overdue=1`; `?transitions=0` отключает расчёт доступных переходов |
| `POST /api/invitations/` | создать (всегда `draft`) |
| `GET /api/invitations/{id}/` | детали + доступные переходы |
| `PATCH/PUT /api/invitations/{id}/` | изменить данные (поле `state` только для чтения) |
| `GET /api/invitations/{id}/transitions/` | **что можно сделать сейчас и почему нельзя остальное** |
| `POST /api/invitations/{id}/transitions/{name}/` | выполнить переход |
| `GET /api/invitations/{id}/logs/` | журнал переходов объекта |
| `GET /api/invitations/stats/` | счётчики по статусам и событиям |
| `GET /api/events/` | события (вместимость, свободные места, началось ли) |
| `GET /api/chart/` | граф автомата в JSON + DOT |
| `GET /api/chart.svg`, `GET /api/chart.dot` | диаграмма (`?plain=1` — «честный» DOT из библиотеки) |
| `GET /api/auth/session/`, `POST /api/auth/login/`, `POST /api/auth/logout/` | сессия клиента |

Пример ответа `GET /api/invitations/6/transitions/` — клиент рисует кнопки
именно отсюда, включая причины отказа:

```json
{
  "id": 6,
  "current_state": "viewed",
  "is_terminal": false,
  "transitions": [
    {
      "name": "accept",
      "label": "Принять",
      "targets": ["accepted"],
      "allowed": false,
      "conditions_met": false,
      "has_permission": true,
      "reason": "Свободных мест нет (вместимость 2)",
      "payload_fields": [],
      "on_error": null,
      "permission": "любой аутентифицированный пользователь",
      "url": "http://127.0.0.1:8000/api/invitations/6/transitions/accept/"
    }
  ]
}
```

Контракт ошибок перехода — всегда 409/403 с машиночитаемым `error`
([`config/exceptions.py`](config/exceptions.py)):

| HTTP | `error` | Когда |
| --- | --- | --- |
| 409 | `invalid_state` | переход невозможен из текущего статуса |
| 409 | `conditions_unmet` | не выполнено условие (+ `condition`, `reason`) |
| 409 | `side_effect_failed` | побочный эффект упал, статус уже `failed` через `on_error` |
| 409 | `concurrent_transition` | объект изменился в базе, пока готовился запрос |
| 403 | `permission_denied` | не хватает прав на переход |
| 404 | `unknown_transition` | такого перехода нет в автомате |

Примеры в curl (Basic Auth, чтобы не возиться с CSRF):

```bash
BASE=http://127.0.0.1:8000

# какие переходы доступны
curl -s $BASE/api/invitations/1/transitions/ | python3 -m json.tool

# отправить приглашение (организатор)
curl -s -X POST $BASE/api/invitations/1/transitions/send/ -u manager:manager123

# отклонить с причиной (payload объявлен в декораторе перехода)
curl -s -X POST $BASE/api/invitations/1/transitions/decline/ -u guest:guest123 \
     -H 'Content-Type: application/json' -d '{"reason": "командировка"}'

# повторный send -> 409 invalid_state
curl -i -X POST $BASE/api/invitations/1/transitions/send/ -u manager:manager123
```

Полная end-to-end проверка API — `make smoke` (см. [`scripts/smoke.sh`](scripts/smoke.sh)):
скрипт проходит весь сценарий, включая негативные проверки прав, условий и
повторного перехода. Тот же скрипт выполняется в CI против Docker-контейнера.

## Django admin

`FSMTransitionAdminMixin` ([`invitations/fsm_admin.py`](invitations/fsm_admin.py)) —
небольшой переиспользуемый миксин, написанный для этого проекта (готовый
`django-fsm-admin` не работает на современном Django):

* кнопки доступных переходов в форме объекта, недоступные — с причиной и `disabled`;
* поля, объявленные в `custom={"payload": [...]}`, спрашиваются в форме;
* ссылка на диаграмму состояний в списке объектов;
* перехват `POST` — переход выполняется через `perform_transition`, ошибки
  автомата показываются сообщением, а не трейсбеком;
* журнал переходов — inline только для чтения;
* массовые действия (`remind_selected`, `expire_overdue`, `cancel_selected`)
  используют тот же автомат и честно сообщают, какие объекты пропущены и почему.

## Клиент

[`invitations/static/client/app.js`](invitations/static/client/app.js) — ~400 строк
ванильного JS без сборки и зависимостей. Всё, что он знает про процесс, приходит
из API: вход, таблица приглашений с фильтрами, кнопки переходов (включая причину
недоступности и поле `reason` для `decline`), журнал переходов, статистика и
встроенная SVG-диаграмма.

## Тесты

68 тестов, четыре группы:

| Файл | Что проверяет |
| --- | --- |
| [`test_state_machine.py`](invitations/tests/test_state_machine.py) | сам автомат: разрешённые и запрещённые переходы, условия и их причины, права, `on_error`, журнал из сигналов, `protected`-поле, `ConcurrentTransition` |
| [`test_api.py`](invitations/tests/test_api.py) | REST: CRUD, контракты ошибок 409/403/404, payload перехода, диаграмма, статистика, вход/выход |
| [`test_admin.py`](invitations/tests/test_admin.py) | админка: кнопки переходов, заблокированные переходы с причиной, inline-журнал, массовые действия |
| [`test_commands.py`](invitations/tests/test_commands.py) | команды: `seed_demo`, `expire_invitations` (включая `--dry-run`), `export_fsm_docs` |

```bash
make test              # или .venv/bin/python manage.py test invitations
make check             # линт + тесты + проверка миграций (как в CI)
```

## CI/CD в GitHub Actions

Один workflow — [`.github/workflows/ci.yml`](.github/workflows/ci.yml), три job-а.
Внешние секреты не нужны: образ публикуется встроенным `GITHUB_TOKEN`.

| Job | Что делает |
| --- | --- |
| `quality` | ставит `graphviz`, прогоняет `ruff check` + `ruff format --check`, проверяет, что миграций не хватает (`makemigrations --check`), гоняет тесты, собирает документацию автомата в `docs/` и выкладывает её артефактом |
| `smoke` | собирает Docker-образ (buildx + кэш GHA), запускает контейнер, прогоняет `scripts/smoke.sh` против живого REST API, при успехе пушит образ в `ghcr.io/<owner>/<repo>` с тегами `latest`, ветки, SemVer и SHA |
| `pages` | публикует `docs/` на GitHub Pages (только для `main`) |

Триггеры: push в `main`, теги `v*`, pull requests, ручной запуск.
Concurrent-группа отменяет устаревшие прогоны.

Что уже настроено в этом репозитории (повторите то же в своём форке):

1. **Settings → Actions → General → Workflow permissions** → *Read and write
   permissions* — иначе пуш образа в GHCR не пройдёт (настроено через API).
2. **Settings → Pages → Source** → *GitHub Actions* (настроено).
3. После первого прогона образ появляется в **Packages**; чтобы его можно было
   `docker pull` без авторизации, в настройках пакета включите visibility
   *Public* — это делается только вручную, через веб-интерфейс пакета.

Результаты: [прогоны Actions](https://github.com/YaroLuck/fsm-invitation-demo/actions/workflows/ci.yml) ·
[документация на Pages](https://yaroluck.github.io/fsm-invitation-demo/) ·
образ `ghcr.io/yaroluck/fsm-invitation-demo`.

Локальный прогон того же сценария:

```bash
make docker-build
docker run -d --name fsm -p 8000:8000 -e DJANGO_DEBUG=0 fsm-invitation-demo:local
BASE_URL=http://127.0.0.1:8000 ./scripts/smoke.sh
docker rm -f fsm
```

## Команды управления

| Команда | Назначение |
| --- | --- |
| `python manage.py seed_demo [--reset]` | демо-пользователи, события и приглашения во всех статусах (переходы выполняются по-настоящему, поэтому журнал заполняется сам) |
| `python manage.py expire_invitations [--dry-run]` | просрочить приглашения с истёкшим сроком ответа — пример системного вызова перехода без пользователя |
| `python manage.py export_fsm_docs --output docs` | выгрузить документацию автомата: `index.html`, `state-machine.svg`, `state-machine.dot`, `fsm-report.json` |

`make help` показывает все цели Makefile.

## Структура проекта

```
config/                 настройки, корневые URL, FSM-обработчик ошибок DRF
invitations/
  models.py             Event, Invitation (FSMField + @transition), InvitationLog
  fsm.py                perform_transition, describe_transitions, current_actor
  fsm_admin.py          переиспользуемый миксин для кнопок переходов в админке
  admin.py              регистрация моделей и массовые действия
  services.py           «доставка письма» и DeliveryError (побочные эффекты)
  signals.py            журнал переходов через post_transition
  charts.py             DOT/SVG/JSON диаграмма (в т.ч. django_fsm.chart)
  api.py, api_urls.py   REST API
  serializers.py        DRF-сериализаторы
  views.py, urls.py     страница клиента
  static/client/        app.js, styles.css — минимальный REST-клиент
  templates/            клиент и шаблоны админки
  tests/                68 тестов
  management/commands/  seed_demo, expire_invitations, export_fsm_docs
scripts/smoke.sh        end-to-end проверка через REST (используется в CI)
docs/                   сгенерированная документация автомата
Dockerfile, docker-compose.yml, docker/entrypoint.sh, Makefile
```

## Настройки

Все параметры — переменными окружения, значения по умолчанию подходят для демо:

| Переменная | По умолчанию | Смысл |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | demo-значение | **обязательно** задать в бою |
| `DJANGO_DEBUG` | `1` | режим отладки |
| `DJANGO_ALLOWED_HOSTS` | `*` | через запятую |
| `DJANGO_DB_PATH` | `data/db.sqlite3` | файл базы (в контейнере — `/data/db.sqlite3`) |
| `DJANGO_TIME_ZONE` | `UTC` | тайм-зона |
| `DJANGO_LOG_LEVEL` | `INFO` | уровень логов приложения |
| `DEMO_DELIVERY_FAILURE_RATE` | `0` | доля «падающих» отправок, чтобы показать `on_error` |
| `DEMO_SEED` | `1` | наполнять ли базу демо-данными при старте контейнера |

## Ограничения прототипа

Осознанно не сделано, чтобы не утяжелять демо:

* SQLite и dev-сервер/gunicorn без HTTPS, кэша и очереди задач;
* «доставка письма» — запись в лог вместо реальной SMTP/очереди;
* переход `POST` не обёрнут в `transaction.atomic()`: так аварийный статус из
  `on_error` остаётся в базе (в бою лучше explicit-транзакция с сохранением
  `FAILED` во вложенной транзакции);
* нет токенов/ссылок для гостя: действия гостя выполняются от имени
  аутентифицированного пользователя демо-учётки;
* нет пагинации журнала, метрик, i18n и rate limiting.

## Лицензия

MIT — см. [LICENSE](LICENSE).
