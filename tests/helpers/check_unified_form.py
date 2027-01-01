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
r = c.get('/users/new?exten=555&fio=Prefill&department=QA')
h = r.get_data(as_text=True)
print('status', r.status_code)
print('prefill-exten', 'value="555"' in h)
print('prefill-fio', 'value="Prefill"' in h)
print('prefill-dept', 'value="QA"' in h)
r2 = c.get('/users/edit/10003')
h2 = r2.get_data(as_text=True)
print('edit-status', r2.status_code, 'exten-readonly', 'readonly' in h2 and '101' in h2)


