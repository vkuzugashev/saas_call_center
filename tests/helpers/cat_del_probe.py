"""Живая проверка удаления категории: flash читает category.name ПОСЛЕ delete+commit.

После коммита атрибуты гасятся, а объект удалён — refresh идёт в базу и не находит
строку. Ожидание: ObjectDeletedError, то есть экран удаления падает 500, хотя
удаление уже произошло.
"""
import os
import secrets

import requests

CONSOLE = os.getenv('CONSOLE_URL', 'http://localhost:5000')
PASSWORD = os.getenv('ACCEPT_PASSWORD', 'Secret123!')
EMAIL = 'cod0bd93@example.test'

s = requests.Session()
print('login:', s.post(CONSOLE + '/login', data={'username': EMAIL,
                                                 'password': PASSWORD},
                       timeout=60).status_code)
name = f'Удаление-{secrets.token_hex(3)}'
r = s.post(CONSOLE + '/call_categories', data={'name': name}, timeout=60,
           allow_redirects=True)
cid = None
for chunk in r.text.split('<tr'):
    if name in chunk:
        import re
        m = re.search(r'/call_categories/delete/(\d+)', chunk)
        if m:
            cid = m.group(1)
print('создана:', cid, name)

if cid:
    rr = s.get(CONSOLE + f'/call_categories/delete/{cid}', timeout=60)
    print('форма удаления:', rr.status_code)
    rd = s.post(CONSOLE + f'/call_categories/delete/{cid}', timeout=60,
                allow_redirects=True)
    print('удаление:', rd.status_code)
