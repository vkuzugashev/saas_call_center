#!/bin/bash
# Самопроверка новой проверки: на версии health.py из HEAD (до фикса) она обязана
# покраснеть и назвать ровно app_call_out. Проверка, которая не умеет краснеть, —
# это ещё одна ложная зелёность.
cd "$(dirname "$0")/.." || exit 1

git show HEAD:services/app/pages/health.py > var/health_head.py || exit 1

declared=$(sed -n '/^HEARTBEAT_SERVICES = \[/,/^\]/p' var/health_head.py \
           | grep -oE "'[a-z_]+'" | tr -d "'" | sort -u)
writing=$(docker exec scc-redis redis-cli --raw keys 'scc:health:*' \
          | sed 's|.*/||; s|scc:health:||' | tr -d '\r' | grep -vE '^[[:space:]]*$' | sort -u)
missing=$(comm -13 <(printf '%s\n' "$declared") <(printf '%s\n' "$writing"))

echo "объявлено в HEAD: $(printf '%s\n' "$declared" | grep -c .)"
echo "пишут в Redis:    $(printf '%s\n' "$writing" | grep -c .)"
if [ -z "$missing" ]; then
  echo "САМОПРОВЕРКА ПРОВАЛЕНА: на HEAD-версии проверка зелёная, краснеть не умеет"
else
  echo "САМОПРОВЕРКА ПРОЙДЕНА: на HEAD-версии красная, называет: $(echo $missing)"
fi

