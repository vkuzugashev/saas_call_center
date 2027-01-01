# -*- coding: utf-8 -*-
"""Точечная проверка: POST edit_exten пишет user_id (tenant 'tenant')."""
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

c = pymysql.connect(host='127.0.0.1', port=3306, user='scc',
                    password='zmaWu419oJrESjqFGUc2dDsi',
                    database='call_center', charset='utf8mb4')
cur = c.cursor()
cur.execute("SELECT id FROM tenants WHERE id='zzz-test-t'")
row = cur.fetchone()
if not row:
    print('SKIP: нет zzz-test-t'); sys.exit(0)
tid = 'zzz-test-t'
# снимаем существующую связку, чтобы проверить POST с нуля
cur.execute("UPDATE tenant_extensions SET user_id=NULL WHERE tenant_id=%s", (tid,))
c.commit()
cur.execute("SELECT id, fio FROM users WHERE tenant_id=%s AND fio IS NOT NULL "
            "AND fio != '' ORDER BY id LIMIT 1", (tid,))
urow = cur.fetchone()
cur.execute("SELECT exten, fio FROM tenant_extensions WHERE tenant_id=%s "
            "AND user_id IS NULL ORDER BY exten LIMIT 1", (tid,))
erow = cur.fetchone()
if not (urow and erow):
    print('SKIP: нет пары'); sys.exit(0)
uid, ufio = urow
exten, old_fio = erow
print('user=%s exten=%s' % (uid, exten))

client = app.test_client()
with client.session_transaction() as s:
    s['user_id'] = '1'
    s['_user_id'] = '1'
rv = client.post('/tenant/%s/exten/edit/%s' % (tid, exten),
                 data={'fio': old_fio or ufio, 'department': 'test',
                       'username': '', 'password': '', 'user_id': str(uid)})
print('POST status:', rv.status_code)
cur.execute("SELECT user_id FROM tenant_extensions WHERE tenant_id=%s AND exten=%s",
            (tid, exten))
got = cur.fetchone()
print('user_id in DB:', got and got[0])
ok = got and got[0] == uid
# откат: снимаем связку и возвращаем department
cur.execute("UPDATE tenant_extensions SET user_id=NULL WHERE tenant_id=%s AND exten=%s",
            (tid, exten))
c.commit()
c.close()
print('RESULT:', 'OK' if ok else 'FAIL')

