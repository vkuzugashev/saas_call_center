"""Приёмка click-to-call (ТЗ п.8, «разрыв 5»): транк -> originate -> права.

Отдельный скрипт, а не часть accept_api.py: здесь нужен живой Asterisk с
поднятым AMI, и результат зависит от того, зарегистрирован ли софтфон.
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

results = []
warns = []


def check(name, ok, detail=''):
    results.append((name, bool(ok)))
    print(('  ok   ' if ok else '  FAIL ') + name + (f'  [{detail}]' if detail else ''))


def warn(name, detail=''):
    """Ни OK, ни FAIL: условие проверки не создалось на этом стенде.

    Так закрывается позитивная постановка звонка: без зарегистрированного
    софтфона Asterisk не может создать первую ногу, и это ограничение среды, а
    не наш баг. Превращать такое в ok — значит рисовать зелёное там, где ничего
    не проверяли; ровно так приёмка и молчала про 500 на трёх экранах.
    """
    warns.append(name)
    print(f'  warn {name}  [{detail}]')


rid = secrets.token_hex(3)
email = f'co{rid}@example.test'
r = requests.post(SIGNUP + '/register', data={
    'fio': 'Тест Исходящий', 'email': email, 'company': f'CO {rid}',
    'password': PASSWORD, 'did': ''}, timeout=120)
check('компания зарегистрирована', r.status_code == 200, r.status_code)
m = re.search(r'код ([a-z0-9-]+)', r.text)
tid = m.group(1) if m else f'co-{rid}'
print(f'  tenant = {tid}')

s = requests.Session()
s.post(CONSOLE + '/login', data={'username': email, 'password': PASSWORD},
       timeout=60)

# Транк заводится ЭКРАНОМ, а не INSERT-ом: ТЗ п.7 экран 3 — ровно это и есть
# проверяемое действие, и путь «в БД напрямую» обошёл бы всю его логику.
prov = s.get(CONSOLE + '/trunks', timeout=60)
# Справочник провайдеров засеян initdb (trunk_providers). Берём id из <option>,
# а не подставляем единичку «авось есть»: с несуществующим provider_id транк не
# создаётся, и дальше проверялся бы не звонок, а отсутствие транка.
provider_id = (re.findall(r'<option[^>]*value="(\d+)"', prov.text) or [None])[0]
check('справочник провайдеров непуст (ТЗ п.7 экран 3)', provider_id is not None,
      f'provider_id={provider_id}')

did = f'7495{secrets.randbelow(1000000):06d}'
r = s.post(CONSOLE + '/trunks/add', data={
    'provider_id': provider_id or '1', 'login': f'trunk{rid}',
    'password': 'TrunkPass123', 'did': did}, timeout=120, allow_redirects=True)

# Единственное доказательство, что транк реально создан: он вернулся списком на
# /trunks. Статус 200 ничего не значит — экран перенаправляет сюда и с ошибкой
# в flash, поэтому раньше 500 на POST маскировался под «страница открылась».
page = s.get(CONSOLE + '/trunks', timeout=60).text
trunk_ok = r.status_code == 200 and did in page
check('транк добавлен экраном консоли и виден в списке', trunk_ok,
      f'POST {r.status_code}, DID в списке: {did in page}')

# --- софтфон для позитивного пути -----------------------------------------
# Первая нога Originate — канал сотрудника: без контакта в ps_contacts она не
# создаётся (звонок не ставится, журнал пуст). Приёмка обязана сама держать
# зарегистрированный UA (RFC 7118 wss), а не надеяться на пункт 3: контакт
# живёт ~300 с, а порядок пунктов приёмки не гарантирован. UA ещё и отвечает
# на INVITE (200+SDP) — без ответа ноги Asterisk не переходит ко второй ноге
# (транк + набранный номер), и callee в журнале остаётся endpoint, а не номер.
ua = None
ua_ok = False
ua_log = '/tmp/acc_wss_callout.log'
sip_pwd = os.getenv('ACCEPT_SIP_PWD')
if not sip_pwd:
    # пароль endpoint-а <tenant>-2001 из ps_auths (держит mariadb, не .env)
    try:
        root_pwd = ''
        env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                'services', '.env')
        with open(env_path) as f:
            for line in f:
                if line.startswith('MARIADB_ROOT_PASSWORD='):
                    root_pwd = line.strip().split('=', 1)[1]
        import subprocess
        out = subprocess.run(
            ['docker', 'exec', 'scc-mariadb', 'mariadb', '-uroot',
             f'-p{root_pwd}', 'call_center', '-e',
             f"SELECT password FROM ps_auths WHERE id='{tid}-2001'"],
            capture_output=True, text=True, timeout=30)
        rows = [l for l in out.stdout.splitlines() if l.strip() and not
                l.startswith('password') and not l.startswith('---')]
        sip_pwd = rows[0].strip() if rows else ''
    except Exception as exc:
        sip_pwd = ''
        print(f'     ps_auths не прочитан: {exc}')
if sip_pwd:
    ua = subprocess.Popen(
        [sys.executable, 'scripts/accept_webphone.py', '--tenant', tid,
         '--exten', '2001', '--password', sip_pwd, '--insecure', '--hold', '90',
         '--answer'],
        stdout=open(ua_log, 'w'), stderr=subprocess.STDOUT)
    waited = 0
    while waited < 25:
        time.sleep(1)
        waited += 1
        if os.path.exists(ua_log) and ('OK   REGISTER' in open(ua_log).read()):
            break
    ua_ok = os.path.exists(ua_log) and 'OK   REGISTER' in open(ua_log).read() \
        and 'FAIL' not in open(ua_log).read()
    if ua_ok:
        print('     софтфон зарегистрирован (wss, контакт связан)')
    else:
        print('     софтфон НЕ зарегистрирован — см. ' + ua_log)
else:
    print('     пароль ps_auths не получен — софтфон не запущен')

# --- сам звонок -------------------------------------------------------------
# Позитивный путь требует зарегистрированного софтфона: первая нога Originate —
# канал сотрудника, и без контакта в ps_contacts Asterisk не создаёт её.
# Поэтому 502/503 с текстом про канал — ограничение среды (warn), а 403 — наш
# баг: права проверены неверно либо транк не завёлся.
r = s.post(CONSOLE + '/callout', json={'exten': '2001', 'number': '79991234567'},
           timeout=60)
body = r.json() if r.headers.get('content-type', '').startswith('application/json') else {}
if not trunk_ok:
    # Без транка проверка звонка бессмысленна, но и молча зелёной быть не может:
    # причина уже зафиксирована FAIL-ом выше.
    warn('click-to-call: постановка не проверена', 'транк не создан')
elif r.status_code == 202:
    check('AMI Originate принят — действие корректно сформировано (ТЗ п.8)',
          True, f'202 {body}')
elif r.status_code in (502, 503):
    check('AMI Originate принят — действие корректно сформировано (ТЗ п.8)',
          False, f'{r.status_code} {body}')
else:
    check('AMI Originate принят — действие корректно сформировано (ТЗ п.8)',
          False, f'{r.status_code} {body}')
print(f'     ответ: {r.status_code} {body}')

# 202 при Async=true означает «Asterisk принял КОМАНДУ», а не «звонок пошёл»:
# первая нога поднимается уже в фоне. Признак звонка — строка в журнале с
# НАБРАННЫМ номером (callee ноги на транк), а не endpoint первой ноги: журнал
# исходящего обязан показывать, куда звонили (ТЗ п.8 экран журнала).
dialed = '79991234567'
seen = False
for _ in range(12):
    time.sleep(5)
    if dialed in s.get(CONSOLE + '/calls/log', timeout=60).text:
        seen = True
        break
if not trunk_ok:
    pass
elif seen:
    check('исходящий звонок появился в журнале (ТЗ п.8)', True)
elif ua_ok if 'ua_ok' in dir() else False:
    check('исходящий звонок появился в журнале (ТЗ п.8)', False,
          'UA зарегистрирован и отвечал на INVITE, номера в журнале нет — '
          'наш баг: callee не заполняется номером ноги на транк')
else:
    warn('исходящий звонок в журнале не появился',
         'софтфон не поднялся: первая нога Originate не создаётся')

if ua:
    ua.terminate()
    ua.wait(timeout=5)

# --- негативные случаи ------------------------------------------------------
r = s.post(CONSOLE + '/callout', json={'exten': '9999', 'number': '79991234567'},
           timeout=60)
check('несуществующий номер сотрудника -> 403', r.status_code == 403, r.status_code)

r = s.post(CONSOLE + '/callout', json={'exten': '2001', 'number': 'abc'},
           timeout=60)
check('немусорный номер отклонён', r.status_code in (400, 403), r.status_code)

r = s.post(CONSOLE + '/callout', json={'exten': '2001', 'number': '1'},
           timeout=60)
check('слишком короткий номер отклонён', r.status_code in (400, 403), r.status_code)

# Без сессии ручка закрыта (не 405 и не 200).
r = requests.post(CONSOLE + '/callout', json={'exten': '2001', 'number': '79991234567'},
                  timeout=60, allow_redirects=False)
check('аноним на /callout не ставит звонок', r.status_code in (302, 401, 403),
      r.status_code)

# app_call_out наружу недоступен в принципе: порт не публикуется. Проверка
# именно в отказе соединения — «любой ответ считается годным» был бы вечной
# зелёной строкой, а такие проверки и довели стенд до 500 на двух экранах.
try:
    rr = requests.post('http://localhost:5079/originate',
                       json={'tenant_id': tid, 'exten': '2001',
                             'number': '79991234567'}, timeout=10)
    reachable = True
    detail = f'HTTP {rr.status_code}'
except requests.RequestException:
    reachable = False
    detail = 'соединение отвергнуто'
check('порт app_call_out наружу не опубликован (ТЗ п.8)', not reachable, detail)


bad = [n for n, ok in results if not ok]
print(f'ИТОГО: проверок {len(results)}, провалов {len(bad)}, '
      f'не проверено {len(warns)}')
for b in bad:
    print('  PROBLEM:', b)
for w in warns:
    print('  НЕ ПРОВЕРЕНО:', w)
# Код возврата решают только провалы. warn на нём сказываться не должен, иначе
# «нет софтфона на стенде» выглядело бы как сломанная приёмка.
sys.exit(1 if bad else 0)

