# -*- coding: utf-8 -*-
"""GET-проверка селекта «Сотрудник» в формах номера (create/edit)."""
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

client = app.test_client()
with client.session_transaction() as s:
    s['user_id'] = '1'
    s['_user_id'] = '1'

r1 = client.get('/tenant/zzz-test-t/exten/edit/101')
h1 = r1.get_data(as_text=True)
print('edit GET', r1.status_code, 'select user_id:', 'name="user_id"' in h1,
      'selected у 10003:', 'value="10003" selected' in h1)
r2 = client.get('/tenant/zzz-test-t/exten/new')
h2 = r2.get_data(as_text=True)
print('new GET', r2.status_code, 'select user_id:', 'name="user_id"' in h2,
      'опция «без аккаунта»:', 'без аккаунта' in h2)

