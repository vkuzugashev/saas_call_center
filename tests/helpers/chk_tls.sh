#!/usr/bin/env bash
# Живая проверка TLS на wss-транспорте: порт, сертификат, имя.
echo "=== handshake на localhost:8089 ==="
out=$(echo Q | openssl s_client -connect localhost:8089 -servername localhost 2>&1)
echo "$out" | grep -E 'subject=|issuer=|Verify return code|^ *Protocol|^ *Cipher  ' | head -8

echo
echo "=== слушает ли контейнер 8089 ==="
docker exec scc-asterisk netstat -ltn 2>/dev/null | grep 8089 || \
  docker exec scc-asterisk ss -ltn 2>/dev/null | grep 8089 || \
  echo "нет ни netstat, ни ss в образе"

echo
echo "=== что говорит Asterisk о TLS ==="
docker exec scc-asterisk asterisk -rx "pjsip set logger on" >/dev/null 2>&1
docker exec scc-asterisk tail -n 300 /var/log/asterisk/full 2>/dev/null | \
  grep -iE 'tls|ssl|cert|websocket|8089' | tail -6
