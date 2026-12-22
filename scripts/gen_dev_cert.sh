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
# после этого скрипт печатает готовые строки для [transport-wss] и для volumes
# сервиса asterisk (порт и монтирование — обязательная часть, см. вывод).
set -euo pipefail

# Конфиг-файл, а не «-subj /CN=...». Под Git Bash на Windows MSYS переписывает
# аргументы, начинающиеся с «/», как unix-пути, и -subj доезжает до openssl как
# «C:/Program Files/Git/CN=asterisk.local» -> «req: subject name is expected to be
# in the format /type0=value0». Переменные MSYS_NO_PATHCONV / MSYS2_ARG_CONV_EXCL
# не спасают: первая заодно отключает конверсию путей (openssl тогда не видит
# «/c/workspace/...» и падает на keyout), вторая на openssl 3.2 из Git for Windows
# действует выборочно. Здесь аргументов с ведущим слэшем нет вовсе, поэтому один и
# тот же скрипт работает и на Linux, и на Windows. Проверено: до — EXIT=1 и
# server.key без server.crt, после — CN=asterisk.local и SAN с DNS:localhost.
DST="$(cd "$(dirname "$0")/.." && pwd)/services/asterisk/certs"
HOST="${DEV_HOST:-asterisk.local}"
DAYS="${DEV_CERT_DAYS:-825}"

mkdir -p "$DST"

if [ -f "$DST/server.crt" ] && openssl x509 -checkend 86400 -noout -in "$DST/server.crt" >/dev/null 2>&1; then
  echo "сертификат для $HOST уже есть и действителен: $DST/server.crt"
  exit 0
fi

cat > "$DST/openssl.cnf" <<EOF
[req]
distinguished_name = req_dn
x509_extensions    = v3_ca
prompt             = no

[req_dn]
CN = $HOST

[v3_ca]
basicConstraints = critical, CA:false
subjectAltName   = DNS:$HOST,DNS:localhost
EOF

openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout "$DST/server.key" -out "$DST/server.crt" \
  -days "$DAYS" -config "$DST/openssl.cnf" -extensions v3_ca

chmod 644 "$DST/server.crt"
chmod 600 "$DST/server.key"

cat <<EOF
создан самоподписанный сертификат: $DST (CN=$HOST, SAN: $HOST + localhost)

1) в services/compose.yaml, volumes сервиса asterisk:
     - ./asterisk/certs:/etc/asterisk/keys:ro
   Монтирование обязательно, а не ADD в образ: базовый образ объявляет
   VOLUME /etc/asterisk, и поверх него висит анонимный том, который переживает
   пересоздание контейнера (тот же механизм, из-за которого молча не применялись
   правки conf/ — см. комментарий в compose.yaml).

2) в services/asterisk/conf/http.conf:
     tlsenable=yes
     tlsbindaddr=0.0.0.0:8089
     tlscertfile=/etc/asterisk/keys/server.crt
     tlsprivatekey=/etc/asterisk/keys/server.key
   Это единственное место, где TLS для WebRTC настраивается. SIP over WebSocket
   обслуживает встроенный HTTP-сервер (res_pjsip_transport_websocket вешается на
   res_http_websocket), поэтому порт и сертификат берутся отсюда. Проверено:
   bind= и cert_file в [transport-wss] на поведение не влияют — «pjsip show
   transports» показывает их в списке, а handshake на порт читает 0 байт.

3) браузер: один раз открыть https://$HOST:8089 и принять исключение, иначе
   WSS не подключится — отказ происходит на handshake, и в логе SIP его не видно.
   Для продакшена — Let's Encrypt, не этот файл.
EOF
