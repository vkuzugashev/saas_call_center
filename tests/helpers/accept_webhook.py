"""Приёмка ТЗ п.9.4: экран webhook и права на него.

Часть scripts/acceptance.sh (пункт 19), запускается и отдельно:
    python scripts/accept_webhook.py

Проверка идёт HTTP-кругом: сохранили формой, прочитали страницей. Страница
настроек читает tenant_webhook из БД, поэтому отобразившийся URL доказывает,
что строка реально записана, а не осталась в памяти процесса.
"""
import os
import re
import secrets
import sys
import time

import requests

SIGNUP = os.getenv('SIGNUP_URL', 'http://localhost:8890')
CONSOLE = os.getenv('CONSOLE_URL', 'http://localhost:5000')
PASSWORD = os.getenv('ACCEPT_PASSWORD', 'Secret123!')
JWT_RE = r'eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+'

results = []


def check(name, ok, detail=''):
    results.append((name, bool(ok)))
    print(('  ok   ' if ok else '  FAIL ') + name + (f'  [{detail}]' if detail else ''))


rid = secrets.token_hex(3)
email = f'wh{rid}@example.test'
r = requests.post(SIGNUP + '/register', data={
    'fio': 'Тест Webhook', 'email': email, 'company': f'HK {rid}',
    'password': PASSWORD, 'did': ''}, timeout=120)
check('компания для webhook-теста зарегистрирована', r.status_code == 200, r.status_code)

s = requests.Session()
s.post(CONSOLE + '/login', data={'username': email, 'password': PASSWORD},
       timeout=60)

URL = 'http://172.17.0.1:9999/hook'
r = s.post(CONSOLE + '/settings/webhook',
           data={'url': URL, 'ev_start': 'on', 'ev_missed': 'on'}, timeout=60)
check('сохранение webhook -> redirect (форма принята)', r.status_code == 200, r.status_code)

r = s.get(CONSOLE + '/settings', timeout=60)
check('URL вернулся со страницы настроек (значит записан в БД)', URL in r.text)
check('галочки восстановлены: начало отмечена',
      re.search(r'id="ev_start"[^>]*checked', r.text) is not None)
check('галочки восстановлены: конец снят',
      re.search(r'id="ev_end"[^>]*checked', r.text) is None)
check('галочки восстановлены: пропущенный отмечен',
      re.search(r'id="ev_missed"[^>]*checked', r.text) is not None)

# Неверная схема отклоняется, а не сохраняется молча.
r = s.post(CONSOLE + '/settings/webhook', data={'url': 'ftp://bad/host'},
           timeout=60, allow_redirects=True)
r2 = s.get(CONSOLE + '/settings', timeout=60)
check('URL не http(s) отклонён и не перезаписал настройку',
      URL in r2.text and 'ftp://bad/host' not in r2.text)

# Выключение: пустой URL (ТЗ п.9.4 — ни одного POST).
r = s.post(CONSOLE + '/settings/webhook', data={'url': '', 'ev_start': 'on'},
           timeout=60)
r2 = s.get(CONSOLE + '/settings', timeout=60)
check('пустой URL сохранён (webhook выключен)', URL not in r2.text)

# Анонимус не должен ни вращать токен, ни менять webhook.
for path in ('/settings/api_token', '/settings/webhook'):
    rr = requests.post(CONSOLE + path, data={'url': 'http://evil'}, timeout=60,
                       allow_redirects=False)
    check(f'аноним на POST {path} не меняет настройки',
          rr.status_code in (302, 401), rr.status_code)

bad = [n for n, ok in results if not ok]
print(f'ИТОГО: {len(results)}, провалов: {len(bad)}')
sys.exit(1 if bad else 0)
