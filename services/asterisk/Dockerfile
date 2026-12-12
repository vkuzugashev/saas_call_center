# FROM andrius/asterisk:alpine-3.2-18.20.2
FROM andrius/asterisk:22.8-cert1_debian-trixie-amd64
LABEL maintainer="KS42 team"

EXPOSE 5060/udp 
EXPOSE 5038 
EXPOSE 10000-10100/udp
EXPOSE 8088
EXPOSE 8089

VOLUME /var/lib/asterisk/sounds /var/log/asterisk /var/spool/asterisk/recordings

USER root

RUN apt-get update
# RUN apt-get install asterisk-srtp asterisk-opus
RUN apt-get -y install sox
RUN apt-get -y install tcpdump
# RUN apt-get -y install asterisk-odbc 
RUN apt-get -y install unixodbc
RUN apt-get -y install odbc-mariadb

ADD conf/manager.conf /etc/asterisk/manager.conf
ADD conf/modules.conf /etc/asterisk/modules.conf
ADD conf/rtp.conf /etc/asterisk/rtp.conf
ADD conf/extensions.conf /etc/asterisk/extensions.conf
ADD conf/pjsip.conf /etc/asterisk/pjsip.conf
ADD conf/cdr.conf /etc/asterisk/cdr.conf
ADD conf/http.conf /etc/asterisk/http.conf
ADD conf/func_odbc.conf /etc/asterisk/func_odbc.conf
ADD conf/extconfig.conf /etc/asterisk/extconfig.conf
ADD conf/sorcery.conf /etc/asterisk/sorcery.conf
ADD conf/res_odbc.conf /etc/asterisk/res_odbc.conf
ADD conf/queues.conf /etc/asterisk/queues.conf
# odbc.ini в образ НЕ копируется: в нём пароль БД, а сам файл исключён из git
# (в истории он лежал с паролем — его всё равно нужно ротировать). Кладётся на
# хосте рядом с compose и монтируется томом; `make env` создаёт его из
# .example и просит подставить пароль. Без файла Asterisk стартует, но realtime
# не работает вовсе — поэтому compose требует его через healthcheck (odbc show).
#
# Удаление ниже — не косметика. Если базовый образ когда-либо собирали поверх
# старого славного образа (в нашей среде `services-asterisk:latest` от марта
# содержит /etc/odbc.ini с User=root, Password=panama — проверено через
# `docker run --rm --entrypoint cat`), секрет переезжает в новый образ молча, а
# монтирование тома перекрывает его только если том реально примонтировался.
# Иначе res_odbc тихо уходит в старый пароль. На чистом base-образе файла нет,
# поэтому команда — no-op, и она фиксирует инвариант «в образе пароля нет».
RUN rm -f /etc/odbc.ini
ADD etc/odbcinst.ini /etc/odbcinst.ini
ADD etc/odbc.ini.example /usr/share/asterisk/odbc.ini.example


# Очереди и члены очередей БОЛЬШЕ не копируются в образ: они в БД
# (queue_table / queuemember_table). Если queues.conf снова начнёт
# поставляться с файлом, в котором есть очереди, app_queue откажется грузить
# realtime-версию с тем же именем — см. комментарий в conf/queues.conf.
#
# ADD conf/users.conf /etc/asterisk/users.conf          <- удалён, см. pjsip.conf
# ADD conf/queue_operators.conf etc/asterisk/...        <- удалён, см. queues.conf
# ADD conf/members_operators.conf etc/asterisk/...      <- удалён, см. queuemember_table

# Для WebRTC — только после получения реального сертификата (ТЗ п.12):
# браузер не подключится к самоподписанному, а debugging этого факта
# отнимает дни.
# ADD certs/server.crt /etc/asterisk/keys/server.crt
# ADD certs/server.key /etc/asterisk/keys/server.key
# RUN chmod 755 -R /etc/asterisk/keys

WORKDIR /var/lib/asterisk/static-http
# Записи отдаются по /static/recordings/... ; каталог создаётся на старте
# диалпланом (sub_record), ссылка — здесь.
RUN mkdir -p /var/spool/asterisk/recordings \
    && ln -sf /var/spool/asterisk/recordings recordings \
    && chown -R asterisk:asterisk /var/spool/asterisk/recordings

USER asterisk
WORKDIR /home/asterisk

CMD ["/usr/sbin/asterisk", "-vvvdddf", "-T", "-W", "-U", "asterisk", "-p"]
