#!/usr/bin/env bash
# Smoke-тест: проверяет приложение целиком через REST API.
#
# Используется в GitHub Actions (против поднятого контейнера) и локально
# (make smoke). Требует только curl и python3.
#
#   BASE_URL=http://127.0.0.1:8000 ./scripts/smoke.sh
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
WORKDIR="${SMOKE_TMPDIR:-$(mktemp -d "${TMPDIR:-/tmp}/fsm-smoke.XXXXXX")}"
mkdir -p "$WORKDIR"
MANAGER_JAR="$WORKDIR/manager.jar"
GUEST_JAR="$WORKDIR/guest.jar"
FAILED=0

green() { printf '\033[32m%s\033[0m\n' "$1"; }
red() { printf '\033[31m%s\033[0m\n' "$1"; }
step() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }

# assert_status <ожидание> <факт> <описание> [тело ответа]
assert_status() {
  local expected="$1" actual="$2" what="$3" body="${4:-}"
  if [[ "$actual" == "$expected" ]]; then
    green "  ok   $what -> $actual"
  else
    red "  FAIL $what -> ожидали $expected, получили $actual"
    [[ -n "$body" ]] && red "       $body"
    FAILED=1
  fi
}

# assert_true <описание> <команда...>
assert_true() {
  local what="$1"
  shift
  if "$@" >/dev/null 2>&1; then
    green "  ok   $what"
  else
    red "  FAIL $what"
    FAILED=1
  fi
}

# json <файл> <путь.через.точку> — печатает значение (или пусто, если поля нет)
json() {
  python3 -c "
import json, sys
try:
    data = json.load(open(sys.argv[1]))
    for key in sys.argv[2].split('.'):
        data = data[int(key)] if isinstance(data, list) else data[key]
except Exception:
    sys.exit(0)
print(json.dumps(data, ensure_ascii=False) if isinstance(data, (dict, list, bool)) else data)
" "$1" "$2"
}

# csrftoken из cookie-jar (файла может ещё не быть — тогда пусто)
csrf_token() {
  [[ -f "${1:-}" ]] || return 0
  awk '$6 == "csrftoken" { print $7 }' "$1" 2>/dev/null | tail -1
}

get() { # get <путь> <куда сохранить> [cookie-jar]
  curl -sS -o "$2" -w '%{http_code}' -b "${3:-/dev/null}" "$BASE_URL$1"
}

post() { # post <путь> <json-тело> <куда сохранить> [cookie-jar]
  local path="$1" body="$2" out="$3" jar="${4:-/dev/null}" token
  local -a headers=()
  token=$(csrf_token "$jar")
  [[ -n "$token" ]] && headers=(-H "X-CSRFToken: $token")
  curl -sS -o "$out" -w '%{http_code}' -X POST "$BASE_URL$path" \
    -b "$jar" -c "$jar" -H 'Content-Type: application/json' \
    ${headers+"${headers[@]}"} -d "$body"
}

step "Ожидание готовности $BASE_URL"
code=000
for _ in $(seq 1 40); do
  code=$(curl -sS -o "$WORKDIR/health.json" -w '%{http_code}' "$BASE_URL/api/health/" || true)
  [[ "$code" == "200" ]] && break
  sleep 1
done
assert_status 200 "$code" "GET /api/health/" "$(cat "$WORKDIR/health.json" 2>/dev/null || true)"
green "       $(cat "$WORKDIR/health.json" 2>/dev/null || true)"

step "Публичные эндпоинты"
assert_status 200 "$(get /api/ "$WORKDIR/root.json")" "GET /api/ (корень API)"
assert_status 200 "$(get /api/invitations/ "$WORKDIR/list.json")" "GET /api/invitations/"
assert_status 200 "$(get /api/events/ "$WORKDIR/events.json")" "GET /api/events/"
assert_status 200 "$(get /api/invitations/stats/ "$WORKDIR/stats.json")" "GET /api/invitations/stats/"
assert_status 200 "$(get /api/chart/ "$WORKDIR/chart.json")" "GET /api/chart/ (JSON-граф)"
assert_status 200 "$(get /api/chart.dot "$WORKDIR/chart.dot")" "GET /api/chart.dot"
assert_status 200 "$(get /api/chart.svg "$WORKDIR/chart.svg")" "GET /api/chart.svg"
assert_status 200 "$(get / "$WORKDIR/client.html")" "GET / (REST-клиент)"
assert_status 200 "$(get /static/client/app.js "$WORKDIR/app.js")" "GET /static/client/app.js"
assert_true "DOT содержит digraph" grep -q digraph "$WORKDIR/chart.dot"
assert_true "SVG отрендерен graphviz" grep -q "<svg" "$WORKDIR/chart.svg"

EVENT_ID=$(python3 -c "
import json, sys
events = json.load(open('$WORKDIR/events.json'))['results']
future = [e for e in events if not e['is_started']]
print((future or events)[0]['id'])
")
green "       событие для проверки: #$EVENT_ID (ещё не началось)"

step "Вход менеджером (POST /api/auth/login/)"
assert_status 200 "$(post /api/auth/login/ '{"username":"manager","password":"manager123"}' \
  "$WORKDIR/login.json" "$MANAGER_JAR")" "login manager"
assert_status 200 "$(get /api/auth/session/ "$WORKDIR/session.json" "$MANAGER_JAR")" "GET /api/auth/session/"
assert_true "сессия принадлежит manager" test manager = "$(json "$WORKDIR/session.json" username)"
assert_true "у manager есть право can_cancel_invitation" \
  test true = "$(json "$WORKDIR/session.json" "permissions.can_cancel_invitation")"

step "Создание приглашения через REST (статус всегда draft)"
assert_status 201 "$(post /api/invitations/ \
  "{\"event\":$EVENT_ID,\"guest_name\":\"Smoke Test\",\"guest_email\":\"smoke@example.com\",\"message\":\"Проверка CI\"}" \
  "$WORKDIR/created.json" "$MANAGER_JAR")" "POST /api/invitations/"
INVITATION_ID=$(json "$WORKDIR/created.json" id)
assert_true "приглашение #$INVITATION_ID создано в статусе draft" \
  test draft = "$(json "$WORKDIR/created.json" state)"

step "Защита состояния: status нельзя поменять PATCH-ем"
code=$(curl -sS -o "$WORKDIR/patched.json" -w '%{http_code}' -X PATCH \
  -b "$MANAGER_JAR" -H 'Content-Type: application/json' \
  -H "X-CSRFToken: $(csrf_token "$MANAGER_JAR")" \
  -d '{"state":"accepted"}' "$BASE_URL/api/invitations/$INVITATION_ID/")
assert_status 200 "$code" "PATCH state=accepted" "$(cat "$WORKDIR/patched.json")"
assert_true "protected-поле осталось draft" test draft = "$(json "$WORKDIR/patched.json" state)"

step "Доступные переходы: API сам говорит, что можно нажать"
assert_status 200 "$(get "/api/invitations/$INVITATION_ID/transitions/" \
  "$WORKDIR/tr_manager.json" "$MANAGER_JAR")" "GET transitions (manager)"
assert_true "manager видит send()" python3 -c "
import json, sys
data = json.load(open('$WORKDIR/tr_manager.json'))
allowed = {t['name'] for t in data['transitions'] if t['allowed']}
sys.exit(0 if 'send' in allowed else 1)
"
# SessionAuthentication стоит первой и не отдаёт WWW-Authenticate, поэтому
# DRF отвечает 403 (а не 401) — без браузерного диалога логина.
assert_status 403 "$(curl -sS -o /dev/null -w '%{http_code}' -X POST \
  -H 'Content-Type: application/json' -d '{}' \
  "$BASE_URL/api/invitations/$INVITATION_ID/transitions/send/")" "POST send без авторизации"

step "Переход send (draft -> sent)"
assert_status 200 "$(post "/api/invitations/$INVITATION_ID/transitions/send/" '{}' \
  "$WORKDIR/sent.json" "$MANAGER_JAR")" "POST transitions/send/"
assert_true "статус стал sent" test sent = "$(json "$WORKDIR/sent.json" state)"

step "Повторный send отклоняется автоматом"
assert_status 409 "$(post "/api/invitations/$INVITATION_ID/transitions/send/" '{}' \
  "$WORKDIR/again.json" "$MANAGER_JAR")" "POST transitions/send/ повторно"
assert_true "ошибка invalid_state" test invalid_state = "$(json "$WORKDIR/again.json" error)"
green "       $(cat "$WORKDIR/again.json")"

step "Права: guest не может отменить приглашение"
assert_status 200 "$(post /api/auth/login/ '{"username":"guest","password":"guest123"}' \
  "$WORKDIR/login_guest.json" "$GUEST_JAR")" "login guest"
assert_status 403 "$(post "/api/invitations/$INVITATION_ID/transitions/cancel/" '{}' \
  "$WORKDIR/forbidden.json" "$GUEST_JAR")" "POST cancel от guest"
green "       $(cat "$WORKDIR/forbidden.json")"

step "Сценарий гостя: открыл -> принял"
assert_status 200 "$(post "/api/invitations/$INVITATION_ID/transitions/mark_viewed/" '{}' \
  "$WORKDIR/viewed.json" "$GUEST_JAR")" "POST mark_viewed"
assert_true "статус viewed" test viewed = "$(json "$WORKDIR/viewed.json" state)"
code=$(post "/api/invitations/$INVITATION_ID/transitions/accept/" '{}' \
  "$WORKDIR/accepted.json" "$GUEST_JAR")
if [[ "$code" == "200" ]]; then
  green "  ok   accept -> $(json "$WORKDIR/accepted.json" state), мест осталось $(json "$WORKDIR/accepted.json" seats_left)"
  # обратный переход: гость передумал, место освобождается (accepted -> viewed)
  assert_status 200 "$(post "/api/invitations/$INVITATION_ID/transitions/withdraw/" '{}' \
    "$WORKDIR/withdrawn.json" "$GUEST_JAR")" "POST withdraw"
  assert_true "статус снова viewed, место освобождено" \
    test viewed = "$(json "$WORKDIR/withdrawn.json" state)"
elif [[ "$code" == "409" ]]; then
  green "  ok   accept заблокирован условием: $(json "$WORKDIR/accepted.json" reason)"
else
  red "  FAIL accept вернул $code: $(cat "$WORKDIR/accepted.json")"
  FAILED=1
fi

step "Журнал переходов заполняется сигналами django-fsm"
assert_status 200 "$(get "/api/invitations/$INVITATION_ID/logs/" "$WORKDIR/logs.json" "$GUEST_JAR")" "GET logs"
assert_true "в журнале send(manager) и mark_viewed(guest)" python3 -c "
import json, sys
rows = {r['transition']: r for r in json.load(open('$WORKDIR/logs.json'))}
ok = rows.get('send', {}).get('actor') == 'manager' and rows.get('mark_viewed', {}).get('actor') == 'guest'
sys.exit(0 if ok else 1)
"

step "Отмена менеджером (право can_cancel_invitation) -> терминальный статус"
# из accepted отменить нельзя — автомат требует сначала отозвать согласие
assert_status 200 "$(post "/api/invitations/$INVITATION_ID/transitions/cancel/" '{}' \
  "$WORKDIR/cancelled.json" "$MANAGER_JAR")" "POST transitions/cancel/"
assert_true "статус cancelled" test cancelled = "$(json "$WORKDIR/cancelled.json" state)"
assert_status 200 "$(get "/api/invitations/$INVITATION_ID/transitions/" \
  "$WORKDIR/tr_final.json" "$MANAGER_JAR")" "GET transitions в терминальном статусе"
assert_true "is_terminal = true, исходящих переходов нет" \
  test true = "$(json "$WORKDIR/tr_final.json" is_terminal)"

step "Выход"
assert_status 200 "$(post /api/auth/logout/ '{}' "$WORKDIR/logout.json" "$MANAGER_JAR")" "POST /api/auth/logout/"
assert_true "сессия завершена" test false = "$(json "$WORKDIR/logout.json" authenticated)"

printf '\n'
if [[ "$FAILED" == "0" ]]; then
  green "SMOKE OK: все проверки пройдены ($BASE_URL)"
  rm -rf "$WORKDIR"
  exit 0
fi
red "SMOKE FAILED: есть непройденные проверки, артефакты в $WORKDIR"
exit 1
