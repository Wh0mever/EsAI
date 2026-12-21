#!/usr/bin/env bash
# Сторож EsAI: раз в пять минут проверяет, что сайт живой, и сообщает, если нет.
#
# Стоит в кроне самого сервера, а не в celery: 15–16.12.2026 диск заполнился, воркеры
# упали, и сообщить об этом было некому — генерации стояли ~23 часа.
#
# Что делает:
#   1. смотрит то, чего не видно изнутри контейнера: контейнеры, ответ сайта, возраст бэкапа;
#   2. поднимает контейнер, который лежит две проверки подряд (docker compose start: ничего
#      не собирает и не пересоздаёт);
#   3. отдаёт данные проверке внутри сайта (manage.py health_check --notify) — она и пишет людям;
#   4. если сам сайт не отвечает на команду — сообщает через любой живой контейнер.
#
# На время выкладки: touch .maintenance (действует два часа, потом сторож снова работает).
# Установка: scripts/healthwatch.cron → /etc/cron.d/esai-healthwatch
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.." || exit 1

LOG_DIR="$PWD/logs"
STATE="$LOG_DIR/healthwatch.down"      # что лежало на прошлой проверке
SILENCE="$LOG_DIR/healthwatch.silence" # когда последний раз писали в обход сайта
SITE_URL="${SITE_URL:-https://esai.kg/}"
mkdir -p "$LOG_DIR"

say() { echo "$(date '+%F %T') $*"; }

exec 9>"$LOG_DIR/healthwatch.lock"
flock -n 9 || { say "прошлая проверка ещё идёт — эту пропускаю"; exit 0; }

if [ -n "$(find .maintenance -mmin -120 2>/dev/null)" ]; then
  exit 0
fi

# --- 1. контейнеры. У каждого вызова docker свой срок: зависший docker не должен
# остановить и саму проверку. Не ответил — состояние неизвестно, ничего не трогаем.
down=""
known=1
if services="$(timeout 40 docker compose config --services 2>/dev/null)" && [ -n "$services" ] \
   && running="$(timeout 40 docker compose ps --services --filter status=running 2>/dev/null)"; then
  down="$(comm -23 <(echo "$services" | sort) <(echo "$running" | sort) | tr '\n' ' ')"
  # certbot и подобные запускаются разово и работать постоянно не должны
  for skip in ${HEALTHWATCH_IGNORE:-certbot}; do
    down="$(echo " $down " | sed "s/ $skip / /g")"
  done
  down="$(echo $down)"
else
  known=0
  say "docker не ответил о контейнерах"
fi

# --- 2. лежит вторую проверку подряд — поднимаем
if [ $known -eq 1 ]; then
  before="$(cat "$STATE" 2>/dev/null || true)"
  echo "$down" > "$STATE"
  for svc in $down; do
    if echo " $before " | grep -q " $svc "; then
      say "поднимаю $svc"
      timeout 120 docker compose start "$svc" 2>&1 | tail -n 2
    fi
  done
fi

# --- 3. сайт снаружи и бэкап
# Главную отдаёт сайт, вход и оплату — сервер (core): спрашиваем обоих.
# Один сорвавшийся запрос — ещё не поломка: переспрашиваем через десять секунд.
ask() {
  local got
  got="$(curl -s -o /dev/null -m 20 -w '%{http_code}' "$1" || true)"
  case "$got" in 000|5*|"") sleep "${HEALTHWATCH_RETRY:-10}"; got="$(curl -s -o /dev/null -m 20 -w '%{http_code}' "$1" || true)";; esac
  echo "${got:-0}"
}
code="$(ask "$SITE_URL")"
api="$(ask "${SITE_URL%/}/api/plans/packages/")"
newest="$(ls -1t backups/esai_db_*.sql.gz 2>/dev/null | head -n 1)"
age="null"
if [ -n "$newest" ]; then
  age=$(( ( $(date +%s) - $(stat -c %Y "$newest") ) / 3600 ))
fi
down_json="[$(for s in $down; do printf '"%s",' "$s"; done | sed 's/,$//')]"
[ $known -eq 1 ] || down_json="null"
host="{\"down\":${down_json},\"site_code\":\"${code:-0}\",\"api_code\":\"${api:-0}\",\"backup_age_h\":${age}}"

out="$(timeout 90 docker compose exec -T core python manage.py health_check --notify --host "$host" 2>&1)"
rc=$?
if [ $rc -eq 0 ]; then
  echo "$out" | grep -v '^ok quiet$' | while read -r line; do say "$line"; done
  exit 0
fi

# --- 4. сам сайт не отвечает: пишем через любой живой питон-контейнер, не чаще раза в час
say "core не ответил (rc=$rc): $(echo "$out" | tail -n 1 | cut -c1-200)"
if [ -z "$(find "$SILENCE" -mmin -60 2>/dev/null)" ]; then
  free="$(df -BG --output=avail / | tail -n 1 | tr -dc '0-9')"
  text="Сайт не отвечает на проверку. Лежат: ${down:-нет}. Главная: ${code:-0}, сервер: ${api:-0}. Свободно ${free} ГБ."
  for svc in celery celery_media celery_vstudio celery_beat; do
    if timeout 60 docker compose exec -T "$svc" python manage.py health_check --say "$text" 2>/dev/null | grep -E '"push": [1-9]|"telegram": true' > /dev/null; then
      touch "$SILENCE"
      say "сообщение ушло через $svc"
      break
    fi
  done
fi
