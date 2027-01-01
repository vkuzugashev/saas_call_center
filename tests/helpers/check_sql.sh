#!/usr/bin/env bash
# Проверка initdb/migrations на РЕАЛЬНОЙ MariaDB без сборки всего стека.
#
# Зачем: docker-entrypoint-initdb.d исполняется только на пустом томе и только
# один раз. Ошибка синтаксиса в любом из файлов роняет entrypoint, БД не
# инициализируется, и весь стек не поднимается — при этом ни compileall, ни
# check_schema.py (он читает SQL текстом) этого не видят.
#
# Образ берётся локальный (mariadb:11), чтобы не зависеть от скорости pull.
# Порт 3307 публикуется нарочно: на него опирается scripts/test_signup_db.py,
# который вызывает app_signup.provision() уже против готовой схемы.
#
# Использование: bash scripts/check_sql.sh [образ]
# На Windows в PATH часто стоит сломанный WSL-bash — тогда зовите
# "C:\Program Files\Git\bin\bash.exe" scripts/check_sql.sh
#
# ---------------------------------------------------------------------------
# Почему переписан. Прежняя версия была ЛОЖНО ЗЕЛЁНОЙ и ничего не проверяла —
# обнаружено на реальном прогоне, где схема вышла нулевой (tables=0):
#
#   1. Путь монтирования. $ROOT под Git Bash выглядит как /c/workspace/..., и
#      Docker Desktop не разбирает MSYS-путь внутри `-v src:dst:ro`: не ругается,
#      а создаёт ПУСТОЙ каталог. initdb не находит ни одного файла, entrypoint
#      пишет «MariaDB init process done» и поднимает чистую БД. В логе нет ни
#      одной строки «running /docker-entrypoint-initdb.d/...».
#   2. Проба готовности. `SELECT 1 FROM information_schema.tables WHERE ...` при
#      отсутствии строки возвращает ПУСТОЙ вывод и код 0: mysql-клиент не считает
#      пустой результат ошибкой. Значит «запрос прошёл» == «сервер ответил», и
#      initdb объявлялся завершённым на базе с нулём таблиц.
#   3. Код выхода. Скрипт нигде не выходил с ненулевым кодом — мёртвая схема
#      давала EXIT=0.
#   4. `SHOW TABLES` вызывался без имени БД -> «No database selected», и этот
#      текст печатался как штатный вывод.
#
# Теперь: путь конвертируется в формат хоста, непустота монтирования проверяется
# ДО ожидания, готовность судится по ЧИСЛУ таблиц, каждый пункт — assertion.
set -u

IMAGE="${1:-mariadb:11}"
NAME="scc-sqltest"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$HERE/services/mariadb"

src_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    echo "$1"
  fi
}

INITDB_SRC="$(src_path "$ROOT/initdb")"

docker rm -f "$NAME" >/dev/null 2>&1

docker run -d --name "$NAME" \
  -p 3307:3306 \
  -e MARIADB_ROOT_PASSWORD=testroot \
  -e MARIADB_DATABASE=call_center \
  -e MARIADB_USER=scc \
  -e MARIADB_PASSWORD=testscc \
  -v "$INITDB_SRC:/docker-entrypoint-initdb.d:ro" \
  "$IMAGE" >/dev/null || { echo "НЕ ЗАПУСТИЛСЯ контейнер $IMAGE"; exit 2; }

# Проверка ДО ожидания: каталог должен быть непустым. Иначе ниже можно ждать
# таблицы вечно и так и не понять, что Docker смонтировал пустую директорию.
sleep 3
mounted="$(docker exec "$NAME" sh -c 'ls /docker-entrypoint-initdb.d 2>/dev/null | wc -l' 2>/dev/null | tr -d '[:space:]')"
if [ "${mounted:-0}" -lt 4 ]; then
  echo "МОНТИРОВАНИЕ ПУСТОЕ: файлов в /docker-entrypoint-initdb.d: ${mounted:-0} (ожидалось >= 4)"
  echo "source = $INITDB_SRC"
  docker rm -f "$NAME" >/dev/null 2>&1
  exit 3
fi
echo "initdb-файлов смонтировано: $mounted"

# Ждём, пока initdb реально создаст таблицы. Считаем ЧИСЛО, а не «запрос прошёл».
tables=0
for i in $(seq 1 90); do
  state="$(docker inspect -f '{{.State.Status}}' "$NAME" 2>/dev/null)"
  if [ "$state" != "running" ]; then
    echo "контейнер завершился (state=$state) — см. docker logs $NAME"
    docker logs "$NAME" 2>&1 | tail -30
    exit 4
  fi
  got="$(docker exec "$NAME" mariadb -uroot -ptestroot -N -D call_center -e \
         "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='call_center'" \
         2>/dev/null | tr -d '[:space:]')"
  if [ -n "$got" ] && [ "$got" -ge 20 ] 2>/dev/null; then
    tables="$got"
    echo "initdb создал таблиц: $tables (после $i проверок)"
    break
  fi
  tables="${got:-0}"
  sleep 2
done

echo "=== state: $(docker inspect -f '{{.State.Status}} exit={{.State.ExitCode}}' "$NAME" 2>/dev/null) ==="
echo "--- строки initdb в логе (их обязано быть >= 4) ---"
docker logs "$NAME" 2>&1 | grep -E 'initdb.d/' | head -10
echo "--- ошибки SQL ---"
docker logs "$NAME" 2>&1 | grep -Ei 'ERROR [0-9]+|error in your SQL|Aborting' | head -20

# --- assertion'ы -------------------------------------------------------------
fail=0
expect() { # expect "<что>" "<SQL>" "<минимум>"
  local desc="$1" sql="$2" min="$3" got
  got="$(docker exec "$NAME" mariadb -uroot -ptestroot -N -D call_center -e "$sql" 2>/dev/null | tr -d '[:space:]')"
  got="${got:-0}"
  if [ "$got" -ge "$min" ] 2>/dev/null; then
    echo "  ok   $desc = $got (>= $min)"
  else
    echo "  FAIL $desc = $got (ожидалось >= $min)"
    fail=$((fail + 1))
  fi
}

echo "--- схема ---"
expect "таблиц"                   "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='call_center'" 20
expect "партиций calls"           "SELECT COUNT(*) FROM information_schema.partitions WHERE table_schema='call_center' AND table_name='calls' AND partition_name IS NOT NULL" 1
expect "событий (04-maintenance)" "SELECT COUNT(*) FROM information_schema.events WHERE event_schema='call_center'" 1
expect "процедур (04-maintenance)" "SELECT COUNT(*) FROM information_schema.routines WHERE routine_schema='call_center'" 1
expect "users.is_admin"           "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema='call_center' AND table_name='users' AND column_name='is_admin'" 1
expect "tenant_extensions.provider_id" "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema='call_center' AND table_name='tenant_extensions' AND column_name='provider_id'" 1
# ТЗ v3.0: Правка А (контакты) и Правка Е (API-токен)
expect "tenant_contacts.contact_type"  "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema='call_center' AND table_name='tenant_contacts' AND column_name='contact_type'" 1
expect "tenant_contacts.owner_user_id" "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema='call_center' AND table_name='tenant_contacts' AND column_name='owner_user_id'" 1
expect "tenant_contacts.source"        "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema='call_center' AND table_name='tenant_contacts' AND column_name='source'" 1
expect "tenants.api_token_hash"        "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema='call_center' AND table_name='tenants' AND column_name='api_token_hash'" 1
expect "tenant_webhook"                "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='call_center' AND table_name='tenant_webhook'" 1
expect "idx_tc_tenant_type"            "SELECT COUNT(DISTINCT index_name) FROM information_schema.statistics WHERE table_schema='call_center' AND table_name='tenant_contacts' AND index_name='idx_tc_tenant_type'" 1
expect "строк trunk_providers"         "SELECT COUNT(*) FROM trunk_providers" 1

echo "--- таблицы ---"
docker exec "$NAME" mariadb -uroot -ptestroot -N -D call_center -e "SHOW TABLES" 2>&1 | tr '\n' ' '
echo

# --- миграции поверх готовой схемы: должны проходить ДВАЖДЫ -------------------
# Двойной прогон — единственный способ увидеть идемпотентность. Прежняя версия
# объявляла «пустой вывод = ок», хотя вывод был забит ERROR 1146.
echo "--- миграции поверх готовой схемы (идемпотентность) ---"
for mig in 2026-12-11-tenant-isolation.sql 2026-12-12-tz-v3-contacts-webhook-jwt.sql; do
  docker cp "$ROOT/migrations/$mig" "$NAME":/tmp/mig.sql >/dev/null 2>&1 || {
    echo "  FAIL не удалось скопировать $mig"; fail=$((fail + 1)); continue; }
  for run in 1 2; do
    out="$(docker exec "$NAME" bash -c 'mariadb -uroot -ptestroot call_center < /tmp/mig.sql' 2>&1)"
    rc=$?
    if [ "$rc" -ne 0 ] || printf '%s' "$out" | grep -q 'ERROR'; then
      echo "  FAIL $mig прогон #$run:"
      printf '%s\n' "$out" | grep -E 'ERROR|Duplicate' | head -5 | sed 's/^/         /'
      fail=$((fail + 1))
    else
      echo "  ok   $mig прогон #$run"
    fi
  done
done

docker rm -f "$NAME" >/dev/null 2>&1
echo "проблем: $fail"
exit "$fail"

