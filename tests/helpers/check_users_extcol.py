# -*- coding: utf-8 -*-
import pymysql
c = pymysql.connect(host='127.0.0.1', port=3306, user='scc',
                    password='zmaWu419oJrESjqFGUc2dDsi',
                    database='call_center', charset='utf8mb4',
                    autocommit=True)
cur = c.cursor()
cur.execute("SELECT exten, username, user_id, password IS NOT NULL, endpoint_id FROM tenant_extensions WHERE tenant_id='zzz-test-t'")
print('EXTS:', cur.fetchall())
cur.execute("SELECT id, username FROM ps_auths WHERE id LIKE 'zzz-test-t-%'")
print('AUTHS:', cur.fetchall())
c.close()

# -*- coding: utf-8 -*-
import pymysql
c = pymysql.connect(host='127.0.0.1', port=3306, user='scc',
                    password='zmaWu419oJrESjqFGUc2dDsi',
                    database='call_center', charset='utf8mb4',
                    autocommit=True)
cur = c.cursor()
# Мусор от тестовых прогонов: пользователь без номера и номер без аккаунта.
cur.execute("DELETE FROM users WHERE username='unified-av70ws@t.test'")
cur.execute("DELETE FROM tenant_extensions WHERE tenant_id='zzz-test-t' AND exten='763'")
for tbl in ('ps_endpoints', 'ps_auths', 'ps_aors'):
    cur.execute(f"DELETE FROM {tbl} WHERE id='zzz-test-t-763'")
cur.execute("SELECT id, username FROM users WHERE tenant_id='zzz-test-t' ORDER BY id")
print('USERS:', cur.fetchall())
cur.execute("SELECT exten, username, user_id FROM tenant_extensions WHERE tenant_id='zzz-test-t'")
print('EXTS:', cur.fetchall())
c.close()

# -*- coding: utf-8 -*-
import pymysql
c = pymysql.connect(host='127.0.0.1', port=3306, user='scc',
                    password='zmaWu419oJrESjqFGUc2dDsi',
                    database='call_center', charset='utf8mb4',
                    autocommit=True)
cur = c.cursor()
cur.execute("SELECT id, username, tenant_id FROM users WHERE tenant_id='zzz-test-t' ORDER BY id")
print('USERS:', cur.fetchall())
cur.execute("SELECT exten, username, fio, user_id, is_trunk FROM tenant_extensions WHERE tenant_id='zzz-test-t'")
print('EXTS:', cur.fetchall())
c.close()

# -*- coding: utf-8 -*-
import os, sys
os.environ.setdefault('DB_DRIVER', 'mysql')
os.environ.setdefault('DB_HOST', '127.0.0.1')
os.environ.setdefault('DB_PORT', '3306')
os.environ.setdefault('DB_USER', 'scc')
os.environ.setdefault('DB_PWD', 'zmaWu419oJrESjqFGUc2dDsi')
os.environ.setdefault('DB_NAME', 'call_center')
os.environ.setdefault('PLATFORM_ADMIN_EMAILS', 'admin')
os.environ.setdefault('PLATFORM_ADMIN_ALL_TENANTS', '1')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'services', 'app'))
from app import app
c = app.test_client()
with c.session_transaction() as s:
    s['user_id'] = '10003'
    s['_user_id'] = '10003'
r = c.get('/users')
h = r.get_data(as_text=True)
print('status', r.status_code)
print('col-header', 'SIP-номер' in h)
print('exten-101-shown', '>101<' in h)
r2 = c.get('/tenant/zzz-test-t/users')
h2 = r2.get_data(as_text=True)
print('panel-status', r2.status_code)
print('panel-col-header', 'SIP-номер' in h2)
print('panel-exten-101-shown', '>101<' in h2)


