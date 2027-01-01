"""Запрос к БД изнутри контейнера: окружение и pymysql уже на месте.

Наружный `docker exec mariadb -e "select ..."` на Windows ломается на трёх
уровнях цитирования (cmd -> PowerShell -> sh) и молча отдаёт одно слово вместо
всего SQL. Здесь такой слой один.
"""
import os
import sys

import pymysql

conn = pymysql.connect(host=os.environ.get('DB_HOST', 'mariadb'),
                       port=int(os.environ.get('DB_PORT', '3306')),
                       user=os.environ.get('DB_USER') or os.environ.get('DB_USERNAME', 'root'),
                       password=os.environ.get('DB_PWD', ''),
                       database=os.environ.get('DB_NAME', 'call_center'),
                       cursorclass=pymysql.cursors.DictCursor)
sql = sys.argv[1]
with conn.cursor() as cur:
    cur.execute(sql)
    rows = cur.fetchall() if cur.description else []
    # Без commit pymysql откатывает всё при закрытии соединения: UPDATE из
    # такого скрипта отрабатывает «успешно» и молча исчезает. Проверено на
    # возврате имени категории — «строк: 0» при реально изменённой таблице.
    conn.commit()
for r in rows:
    print(' | '.join(f'{k}={v}' for k, v in r.items()))
print(f'строк: {len(rows)}')
