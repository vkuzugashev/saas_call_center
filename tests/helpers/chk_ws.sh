#!/usr/bin/env bash
# Кто именно обслуживает SIP over WebSocket: транспорт PJSIP или HTTP-сервер.
# Если работает апгрейд на 8088 (порт http.conf) — значит HTTP-сервер, и тогда
# TLS для wss надо включать в http.conf, а не в pjsip.conf.

echo "=== ws://localhost:8088/ws (HTTP-сервер Asterisk) ==="
curl -s -i -m 5 \
  -H 'Connection: Upgrade' \
  -H 'Upgrade: websocket' \
  -H 'Sec-WebSocket-Version: 13' \
  -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' \
  'http://localhost:8088/ws' | head -10

echo
echo "=== https://localhost:8089/ws (ожидание: коннект отказывает) ==="
curl -s -i -m 5 -k 'https://localhost:8089/ws' 2>&1 | head -6
echo "curl exit=$?"

echo
echo "=== куда пишется лог ==="
docker exec scc-asterisk ls /var/log/asterisk/ 2>&1 | head
