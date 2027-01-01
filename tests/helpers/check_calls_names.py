# -*- coding: utf-8 -*-
"""Проверка: журнал звонков тенанта показывает имя контакта/пользователя
после номера. Служебный."""
import os, sys
os.environ.setdefault('DB_DRIVER', 'mysql')
os.environ.setdefault('DB_HOST', '127.0.0.1')
os.environ.setdefault('DB_PORT', '3306')
os.environ.setdefault('DB_USER', 'scc')
os.environ.setdefault('DB_PWD', 'zmaWu419oJrESjqFGUc2dDsi')
os.environ.setdefault('DB_NAME', 'call_center')
os.environ.setdefault('PLATFORM_ADMIN_EMAILS', 'admin')
os.environ.setdefault('PLATFORM_ADMIN_ALL_TENANTS', '1')
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'services', 'app'))
from app import app
import pymysql

fails = []
TID = 'zzz-test-t'


def check(label, cond, detail=''):
    print(('OK   ' if cond else 'FAIL ') + label + ('' if cond else ' :: ' + str(detail)), flush=True)
    if not cond:
        fails.append(label)


c = pymysql.connect(host='127.0.0.1', port=3306, user='scc',
                    password='zmaWu419oJrESjqFGUc2dDsi',
                    database='call_center', charset='utf8mb4',
                    autocommit=True)
cur = c.cursor()
# Чистка после возможного прошлого прогона (autocommit оставляет мусор).
cur.execute("DELETE FROM tenant_contacts WHERE tenant_id=%s AND phone='+79990001122'", (TID,))
cur.execute("DELETE FROM users WHERE tenant_id=%s AND username='calls-name-test@t.test'", (TID,))
cur.execute("DELETE FROM calls WHERE tenant_id=%s AND callee='+79990001122' AND caller='101'", (TID,))
cur.execute("DELETE FROM calls WHERE tenant_id=%s AND caller='89995556677' AND callee='101'", (TID,))
cur.execute("DELETE FROM calls WHERE tenant_id=%s AND caller='79991112233'", (TID,))
# Тестовые данные: контакт с внешним номером (в формате +7), пользователь
# с внешним телефоном (в формате 8...), внутренний exten уже есть (101->user1).
cur.execute("INSERT INTO tenant_contacts (tenant_id, name, phone, contact_type, source) "
            "VALUES (%s, 'Тест Контакт Журнала', '+79990001122', 'contact', 'manual')", (TID,))
cid = cur.lastrowid
cur.execute("INSERT INTO users (username, fio, phone, tenant_id, is_admin, password_hash) "
            "VALUES ('calls-name-test@t.test', 'Тест Пользователь Журнала', '89995556677', %s, 0, 'x')", (TID,))
uid = cur.lastrowid
cur.execute("INSERT INTO calls (tenant_id, caller, callee, call_status, call_start, call_end, record_file) "
            "VALUES (%s, '101', '+79990001122', 'ANSWERED', NOW(3), DATE_ADD(NOW(3), INTERVAL 125 SECOND), '/recordings/zzz-test-t/test.wav')", (TID,))
call1 = cur.lastrowid
cur.execute("INSERT INTO calls (tenant_id, caller, callee, call_status, call_start) "
            "VALUES (%s, '89995556677', '101', 'NO ANSWER', NOW(3))", (TID,))
call2 = cur.lastrowid
cur.execute("INSERT INTO calls (tenant_id, caller, callee, call_status, call_start) "
            "VALUES (%s, '79991112233', '79993334455', 'ANSWERED', NOW(3))", (TID,))
call3 = cur.lastrowid

cl = app.test_client()
with cl.session_transaction() as s:
    s['user_id'] = '1'
    s['_user_id'] = '1'
r = cl.get('/tenant/%s/calls' % TID)
h = r.get_data(as_text=True)
check('page 200', r.status_code == 200, r.status_code)
check('внутренний 101 -> ФИО сотрудника', '101 (Иванов Иван Иванович)' in h, '')
check('длительность answered 00:02:05', '00:02:05' in h, '')
check('длительность со записью -> ссылка /record/', '/record/%s' % call1 in h, '')
check('пропущенный без длительности', 'NO ANSWER' in h, '')
check('внешний +79990001122 -> имя контакта', '+79990001122 (Тест Контакт Журнала)' in h, '')
check('внешний 89995556677 -> ФИО пользователя', '89995556677 (Тест Пользователь Журнала)' in h, '')
check('неизвестный номер без имени', '79991112233<' in h and '(Тест' not in h.split('79991112233')[1][:30], '')

# cleanup
cur.execute("DELETE FROM calls WHERE id IN (%s,%s,%s)", (call1, call2, call3))
cur.execute("DELETE FROM tenant_contacts WHERE id=%s", (cid,))
cur.execute("DELETE FROM users WHERE id=%s", (uid,))
c.close()
print('RESULT: ' + ('ALL OK' if not fails else 'FAIL ' + str(fails)))


