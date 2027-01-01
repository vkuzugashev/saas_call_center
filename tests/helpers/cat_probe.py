"""Живая проверка /call_categories/edit: сохраняет ли экран правку.

Подозрение: category загружен в сессии, закрытой на строке 69, а изменается на
101-103. После Session.close() экземпляр detach-нут, commit его не видит, и
правка уходит в никуда без единой ошибки. Проверяем фактом, а не чтением кода.
"""
import os
import sys

import requests

CONSOLE = os.getenv('CONSOLE_URL', 'http://localhost:5000')
PASSWORD = os.getenv('ACCEPT_PASSWORD', 'Secret123!')
EMAIL = sys.argv[1]

s = requests.Session()
r = s.post(CONSOLE + '/login', data={'username': EMAIL, 'password': PASSWORD},
           timeout=60)
print('login:', r.status_code)

page = s.get(CONSOLE + '/call_categories/edit/4', timeout=60)
print('форма:', page.status_code)

new_name = 'Консультация-PROBE'
r = s.post(CONSOLE + '/call_categories/edit/4',
           data={'newid': '4', 'name': new_name}, timeout=60,
           allow_redirects=True)
print('post:', r.status_code, 'в ответе есть новое имя:', new_name in r.text)
