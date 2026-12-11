FROM mariadb:lts

EXPOSE 3306

VOLUME /var/lib/mysql

# Схема поднимается вместе с контейнером: партиции и индексы calls должны
# появиться ДО первой регистрации компании (ТЗ п.3, п.12), а не ALTER-ом
# задним числом.
#
# Порядок чтения имён файлов важен: 01 -> realtime-таблицы Asterisk,
# 02 -> SaaS-таблицы, 03 -> calls (партиционированная), 04 -> обслуживание
# партиций (зависит и от calls, и от tenant_context_map).
ADD initdb/01-realtime-asterisk.sql /docker-entrypoint-initdb.d/01-realtime-asterisk.sql
ADD initdb/02-saas.sql               /docker-entrypoint-initdb.d/02-saas.sql
ADD initdb/03-calls.sql              /docker-entrypoint-initdb.d/03-calls.sql
ADD initdb/04-maintenance.sql        /docker-entrypoint-initdb.d/04-maintenance.sql

# Запуск MariaDB
CMD ["mariadbd"]

