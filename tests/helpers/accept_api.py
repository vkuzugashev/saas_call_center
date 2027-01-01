"""Приёмка ТЗ п.20: JWT-API, выпуск и ротация токена, экраны консоли.

Часть scripts/acceptance.sh (пункты 13-18), но запускается и отдельно:
    python scripts/accept_api.py
Нужен поднятый стек и доступные 5000/8890.

Основано на живом прогоне: до фикса Contact.created_at весь этот набор падал в
500, и ни одна прежняя проверка его не касалась — приёмка ходила в SQL и в CLI
Asterisk, но не в ручки, которыми пользуется клиент.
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


def signup(company, email, fio, password):
    r = requests.post(SIGNUP + '/register', data={
        'fio': fio, 'email': email, 'company': company,
        'password': password, 'did': ''}, timeout=120)
    m = re.search(JWT_RE, r.text)
    return r, (m.group(0) if m else None)


# Slug компании — не длиннее 12 символов (make_slug), поэтому метка времени в
# названии НЕ отличает один прогон от другого: «Api One 1797396542» и
# «Api One 1797396601» дают один и тот же api-one-1797, и второй запуск
# регистрации возвращал 409. Случайный суффикс в пределах первых 12 символов
# делает прогон повторяемым.
rid = secrets.token_hex(3)
email = f'admin{rid}@example.test'
r1, token = signup(f'API {rid}A', email, 'Тест Один', PASSWORD)
check('регистрация дала 200', r1.status_code == 200, r1.status_code)
check('токен выдан на странице регистрации (ТЗ п.6.1)', token, f'HTTP {r1.status_code}')
if not token:
    print(r1.text[:1500])
    sys.exit(1)

H = {'Authorization': f'Bearer {token}'}

# --- 401 ДО SQL -------------------------------------------------------------
r = requests.get(CONSOLE + '/api/v1/contacts', timeout=30)
check('без заголовка -> 401 (не 500 и не пустой tenant)', r.status_code == 401, r.status_code)

r = requests.get(CONSOLE + '/api/v1/contacts',
                 headers={'Authorization': 'Bearer garbage'}, timeout=30)
check('мусорный токен -> 401', r.status_code == 401, r.status_code)

# --- POST /api/v1/contacts: 10 000, дедуп, скорость -------------------------
n = 10000
batch = [{'phone': f'+7999{1000000 + i}', 'name': f'Контакт {i}',
          'email': f'c{i}@cl.test', 'tags': 'api', 'contact_type': 'lead'}
         for i in range(n)]
t0 = time.time()
r = requests.post(CONSOLE + '/api/v1/contacts', json=batch, headers=H, timeout=180)
dur = time.time() - t0
body = r.json() if r.headers.get('content-type', '').startswith('application/json') else {}
check('POST 10 000 -> 200', r.status_code == 200, r.status_code)
check(f'укладывается в 30 сек (ТЗ п.20): {dur:.1f} сек', dur < 30, f'{dur:.1f}s')
check('ровно 10 000 новых', body.get('inserted') == n, body)

r = requests.post(CONSOLE + '/api/v1/contacts', json=batch, headers=H, timeout=180)
again = r.json()
check('повтор -> 0 новых (UPSERT, не 2 строки на дубль)',
      again.get('inserted') == 0, again)

# --- GET /api/v1/contacts: CSV с contact_type -------------------------------
r = requests.get(CONSOLE + '/api/v1/contacts', headers={**H, 'Accept': 'text/csv'},
                 timeout=120)
lines = r.text.strip().splitlines()
check('GET contacts CSV -> 200', r.status_code == 200, r.status_code)
check('CSV начинается с заголовка и содержит contact_type',
      bool(lines) and 'contact_type' in lines[0], lines[0] if lines else '')
check('CSV вернул все 10 000 строк', len(lines) - 1 == n, len(lines) - 1)

r = requests.get(CONSOLE + '/api/v1/contacts',
                 headers={**H, 'Accept': 'application/json'}, timeout=120)
j = r.json()
check('JSON-вариант отдаёт count=10000', j.get('count') == n, j.get('count'))
check('в JSON есть created_at (колонка не потерялась)',
      bool(j.get('contacts') and j['contacts'][0].get('created_at')),
      list(j['contacts'][0].keys()) if j.get('contacts') else '')

# --- Изоляция: чужой tenant -> 0 строк --------------------------------------
r2, token2 = signup(f'API {rid}B', f'admin2{rid}@example.test',
                    'Тест Два', PASSWORD)
check('вторая компания зарегистрирована', token2, f'HTTP {r2.status_code}')
if token2:
    r = requests.get(CONSOLE + '/api/v1/contacts',
                     headers={'Authorization': f'Bearer {token2}',
                              'Accept': 'text/csv'}, timeout=60)
    their = len(r.text.strip().splitlines()) - 1
    check('токен второй компании -> 0 строк чужой базы (ТЗ п.20)', their == 0, their)

# --- GET /api/v1/calls: колонки ТЗ п.9.3 ------------------------------------
r = requests.get(CONSOLE + '/api/v1/calls', headers={**H, 'Accept': 'text/csv'},
                 timeout=60)
hdr = r.text.strip().splitlines()[0] if r.text.strip() else ''
want = ['call_start', 'caller', 'callee', 'contact_name', 'contact_type',
        'duration', 'status', 'category', 'summary']
check('GET calls CSV отдаёт колонки п.9.3', all(w in hdr for w in want), hdr)

# --- Ротация через консоль: старый токен -> 401 -----------------------------
s = requests.Session()
r = s.post(CONSOLE + '/login', data={'username': email, 'password': PASSWORD},
           timeout=60, allow_redirects=True)
check('вход в консоль под админом компании', '/login' not in r.url, r.url)

# /trunks, /inbound и /webphone годами отвечали 500: в них `with get_db()`
# (генератор) использовался как контекст-менеджер. Приёмка туда не заходила,
# поэтому список страниц — часть проверки, а не «открыть глазами».
for path in ('/settings', '/calls/log', '/contacts', '/report',
             '/trunks', '/inbound', '/webphone', '/users', '/call_categories'):
    rr = s.get(CONSOLE + path, timeout=60)
    check(f'экран консоли {path} отвечает 200', rr.status_code == 200, rr.status_code)

# Элементы управления ищутся на ОТВЕТЕ сервера, а не в файле шаблона: файл может
# лежать в репозитории, а страница — падать или рендериться без него.
log_page = s.get(CONSOLE + '/calls/log', timeout=60).text
check('в журнале есть фильтр «Только пропущенные» (ТЗ п.9.2)',
      'name="missed"' in log_page)
check('в журнале есть кнопка выгрузки CSV (ТЗ п.9.3)',
      'export_csv' in log_page and 'CSV' in log_page)
check('в журнале имя контакта — ссылка на фильтр по контакту (Правка Б)',
      'contact_id=' in log_page or 'нет в справочнике' in log_page)

c_page = s.get(CONSOLE + '/contacts', timeout=60).text
check('на экране контактов есть тип (ТЗ п.9.1)', 'contact_type' in c_page)
# В ответе сервера url_for уже превратился в путь, поэтому ищем либо ссылку,
# либо подпись кнопки — искать имя функции-эндпоинта бессмысленно.
check('на экране контактов есть выгрузка CSV (ТЗ п.9.3)',
      '/contacts/download' in c_page or 'Выгрузить контакты' in c_page)

set_page = s.get(CONSOLE + '/settings', timeout=60).text
check('в настройках есть кнопка перевыпуска токена (ТЗ п.6.1)',
      'Сгенерировать новый' in set_page)
check('в настройках есть поле Webhook URL (ТЗ п.9.4)', 'Webhook URL' in set_page)

r = s.post(CONSOLE + '/settings/api_token', timeout=60)
m = re.search(JWT_RE, r.text)
new_token = m.group(0) if m else None
check('кнопка «Сгенерировать новый» показала токен (ТЗ п.6.1)', new_token, r.status_code)
if new_token:
    rr = requests.get(CONSOLE + '/api/v1/contacts',
                      headers={'Authorization': f'Bearer {new_token}'}, timeout=60)
    check('новый токен принят API', rr.status_code == 200, rr.status_code)

r = requests.get(CONSOLE + '/api/v1/contacts', headers=H, timeout=60)
check('старый токен после ротации -> 401 (ТЗ п.20)', r.status_code == 401, r.status_code)

r = s.get(CONSOLE + '/settings', timeout=60)
check('перезагрузка настроек не выдаёт токен повторно',
      not re.search(JWT_RE, r.text), 'токен виден второй раз')

# Правка категории молча терялась: with-блок закрывался после поиска, объект
# становился detach-нутым, commit не писал ничего, а экран показывал «успешно
# отредактировано» и новое имя из памяти процесса. 500 при этом нет ни одного.
# Имена намеренно НЕ связаны как подстрока (cat_old + '-edit' сделало бы проверку
# «старого имени больше нет» непроходимой по построению), и читается отдельный
# GET: ответ редиректа содержит flash с новым именем, и «имя видно» ничего не
# доказывало бы.
token = secrets.token_hex(3)
cat_old = f'Приёмка-{token}'
cat_new = f'Правка-{token}'
r = s.post(CONSOLE + '/call_categories', data={'name': cat_old}, timeout=60,
           allow_redirects=True)
check('категория создана экраном', cat_old in r.text, r.status_code)
cid = None
# Имя и ссылка правки лежат в РАЗНЫХ <td> одной <tr>, поэтому искать «в той же
# строке текста» бессмысленно — разбиваем ответ на строки таблицы.
for chunk in r.text.split('<tr'):
    if cat_old in chunk:
        m = re.search(r'/call_categories/edit/(\d+)', chunk)
        if m:
            cid = m.group(1)
            break
check('у созданной категории есть ссылка на правку', cid is not None, cid)
if cid:
    s.post(CONSOLE + f'/call_categories/edit/{cid}',
           data={'newid': cid, 'name': cat_new}, timeout=60,
           allow_redirects=True)
    listed = s.get(CONSOLE + '/call_categories', timeout=60).text
    check('правка категории реально записана в БД (не только в flash)',
          cat_new in listed and cat_old not in listed,
          f'новое видно: {cat_new in listed}, старое осталось: {cat_old in listed}')

    # Мусор за собой убираем: приёмку запускают многократно, а справочник
    # категорий общий для площадки — разрастаться он не должен.
    s.post(CONSOLE + f'/call_categories/delete/{cid}', timeout=60,
           allow_redirects=True)
    after = s.get(CONSOLE + '/call_categories', timeout=60).text
    check('тестовая категория удалена (за собой)',
          cat_new not in after and cat_old not in after,
          f'остатки: {cat_new in after or cat_old in after}')

bad = [name for name, ok in results if not ok]
print(f'ИТОГО проверок: {len(results)}, провалов: {len(bad)}')
for b in bad:
    print('  PROBLEM:', b)
sys.exit(1 if bad else 0)


