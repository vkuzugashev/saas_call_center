#!/usr/bin/env bash
# Самоподписанный сертификат для локального WebRTC (ТЗ п.6.2).
#
# Почему это отдельный скрипт, а не часть образа. Браузер отказывается
# поднимать WSS на самоподписанный сертификат БЕЗ внятной ошибки в логе SIP:
# отказ происходит на handshake, и debugging уходит в проверку JsSIP, хотя
# сломан TLS. Поэтому включение TLS — явное действие разработчика, а не
# состояние по умолчанию: в проде сертификат обязан быть от Let's Encrypt.
#
#   make certs
# после этого раскомментировать tlsenable в conf/http.conf и cert_file в
# [transport-wss] (скрипт печатает готовые строки).
set -euo pipefail

DST="$(cd "$(dirname "$0")/.." && pwd)/services/asterisk/certs"
HOST="${DEV_HOST:-asterisk.local}"
DAYS="${DEV_CERT_DAYS:-825}"

mkdir -p "$DST"

if [ -f "$DST/server.crt" ] && openssl x509 -checkend 86400 -noout -in "$DST/server.crt" >/dev/null 2>&1; then
  echo "сертификат для $HOST уже есть и действителен: $DST/server.crt"
  exit 0
fi

openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout "$DST/server.key" -out "$DST/server.crt" \
  -days "$DAYS" -subj "/CN=$HOST" \
  -addext "subjectAltName=DNS:$HOST,DNS:localhost" >/dev/null 2>&1

chmod 644 "$DST/server.crt"
chmod 600 "$DST/server.key"

cat <<EOF
создан самоподписанный сертификат: $DST (CN=$HOST)

1) в services/asterisk/conf/http.conf раскомментировать:
     tlsenable=yes
     tlsbindaddr=0.0.0.0:8089
     tlscertfile=/etc/asterisk/keys/server.crt
     tlsprivatekey=/etc/asterisk/keys/server.key

2) в services/asterisk/conf/pjsip.conf, секция [transport-wss]:
     cert_file=/etc/asterisk/keys/server.crt
     priv_key_file=/etc/asterisk/keys/server.key

3) в services/compose.yaml, volumes сервиса asterisk:
     - ./asterisk/certs:/etc/asterisk/keys

4) браузер: один раз открыть https://$HOST:8089 и принять исключение,
   иначе WSS не подключится. Для продакшена — Let's Encrypt, не этот файл.
EOF
