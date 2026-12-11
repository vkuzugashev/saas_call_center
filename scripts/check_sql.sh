#!/usr/bin/env bash
# Проверка initdb/migrations на РЕАЛЬНОЙ MariaDB без сборки всего стека.
#
# Зачем: docker-entrypoint-initdb.d исполняется только на пустом томе и только
# один раз. Ошибка синтаксиса в любом из четырёх файлов роняет entrypoint, БД
# не инициализируется, и весь стек не поднимается — при этом ни compileall, ни
# check_schema.py (он читает SQL текстом) этого не видят.
#
# Образ берётся локальный (mariadb:11), чтобы не зависеть от скорости pull.
# Порт 3307 публикуется нарочно: на него опирается scripts/test_signup_db.py,
# который вызывает app_signup.provision() уже против готовой схемы.
#
# Использование: bash scripts/check_sql.sh [образ]
# На Windows в PATH часто стоит сломанный WSL-bash — тогда зовите
# "C:\Program Files\Git\bin\bash.exe" scripts/check_sql.sh
set -u

IMAGE="${1:-mariadb:11}"
NAME="scc-sqltest"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$HERE/services/mariadb"

docker rm -f "$NAME" >/dev/null 2>&1

docker run -d --name "$NAME" \
  -p 3307:3306 \
  -e MARIADB_ROOT_PASSWORD=testroot \
  -e MARIADB_DATABASE=call_center \
  -e MARIADB_USER=scc \
  -e MARIADB_PASSWORD=testscc \
  -v "$ROOT/initdb:/docker-entrypoint-initdb.d:ro" \
  "$IMAGE" >/dev/null || { echo "НЕ ЗАПУСТИЛСЯ контейнер $IMAGE"; exit 2; }

# Ждём, пока entrypoint сам не завершит работу: контейнер либо останется
# running (успех), либо выйдет с кодом (ошибка SQL). Выход по состоянию
# контейнера детерминирован, в отличие от «подождём N секунд».
i=0
while [ $i -lt 60 ]; do
  i=$((i + 1))
  state="$(docker inspect -f '{{.State.Status}}' "$NAME" 2>/dev/null)"
  if [ "$state" != "running" ]; then
    echo "контейнер завершился (state=$state) — см. docker logs $NAME"
    break
  fi
  # готовность судим по таблице из 02-saas.sql: она появляется в самом конце
  if docker exec "$NAME" mariadb -uroot -ptestroot -N -e \
       "SELECT 1 FROM information_schema.tables WHERE table_schema='call_center' AND table_name='trunk_providers'" \
       >/dev/null 2>&1; then
    echo "initdb завершён (после $i проверок)"
    sleep 2
    break
  fi
  sleep 2
done

echo "=== state: $(docker inspect -f '{{.State.Status}} exit={{.State.ExitCode}}' "$NAME" 2>/dev/null) ==="

echo "--- ошибки initdb ---"
docker logs "$NAME" 2>&1 | grep -Ei 'ERROR [0-9]+|error in your SQL|Aborting|initdb.d/' | head -30

echo "--- схема ---"
docker exec "$NAME" mariadb -uroot -ptestroot -N -e "
SELECT CONCAT('tables=', COUNT(*)) FROM information_schema.tables
 WHERE table_schema='call_center';
SELECT CONCAT('calls_partitions=', COUNT(*)) FROM information_schema.partitions
 WHERE table_schema='call_center' AND table_name='calls' AND partition_name IS NOT NULL;
SELECT CONCAT('events=', COUNT(*)) FROM information_schema.events
 WHERE event_schema='call_center';
SELECT CONCAT('procs=', COUNT(*)) FROM information_schema.routines
 WHERE routine_schema='call_center';
SELECT CONCAT('users_is_admin=', COUNT(*)) FROM information_schema.columns
 WHERE table_schema='call_center' AND table_name='users' AND column_name='is_admin';
SELECT CONCAT('extens_provider_id=', COUNT(*)) FROM information_schema.columns
 WHERE table_schema='call_center' AND table_name='tenant_extensions' AND column_name='provider_id';
SELECT CONCAT('trunk_providers_rows=', COUNT(*)) FROM call_center.trunk_providers;
" 2>&1

echo "--- таблицы ---"
docker exec "$NAME" mariadb -uroot -ptestroot -N -e "SHOW TABLES" 2>&1 | tr '\n' ' '
echo

echo "--- миграция поверх готовой схемы (идемпотентность) ---"
docker cp "$ROOT/migrations/2026-12-11-tenant-isolation.sql" "$NAME":/tmp/mig.sql 2>/dev/null
docker exec "$NAME" bash -c "mariadb -uroot -ptestroot call_center < /tmp/mig.sql" 2>&1 | head -10
docker exec "$NAME" bash -c "mariadb -uroot -ptestroot call_center < /tmp/mig.sql" 2>&1 | head -10
echo "повторный прогон миграции выполнен (пустой вывод = ок)"
