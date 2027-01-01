#!/usr/bin/env bash
# Точное воспроизведение grep-а из acceptance.sh п.3 на живой строке.
ep=$(docker exec scc-asterisk asterisk -rx "pjsip show endpoint acme-test-2001" 2>&1)
line=$(echo "$ep" | grep -E 'direct_media' | head -1)
echo "строка: [$line]"
if echo "$ep" | grep -Eq '^[[:space:]]*direct_media[[:space:]]*:[[:space:]]*(no|false)[[:space:]]*$'; then
  echo "MATCH -> ok"
else
  echo "NOMATCH -> warn"
fi
