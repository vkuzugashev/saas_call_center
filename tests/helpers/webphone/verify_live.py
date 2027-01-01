"""Сквозная проверка click-to-call с живым UA (одноразовая, не приёмка).

Отличие от scripts/accept_callout.py: компания создаётся своя (пароль известен),
перед постановкой звонка поднимается настоящий SIP-клиент поверх WSS, и первая нога
Originate имеет куда падать. Именно это и должно превратить «не проверено» в ok.
"""
import asyncio
import re
import secrets
import subprocess
import sys
import threading
import time

import requests

sys.path.insert(0, 'scripts')
from accept_webphone import SipWs, digest_auth  # noqa: E402

CONSOLE = 'http://localhost:5000'
SIGNUP = 'http://localhost:8890'
PASSWORD = 'LivePass123'
DIALED = '79991234567'
rid = secrets.token_hex(3)
email = f'live{rid}@example.test'


def sql(q):
    r = subprocess.run(['docker', 'exec', 'scc-app', 'python', '/tmp/dbq.py', q],
                       capture_output=True, text=True)
    return r.stdout.strip()


def ast(cmd):
    r = subprocess.run(['docker', 'exec', 'scc-asterisk', 'asterisk', '-rx', cmd],
                       capture_output=True, text=True)
    return r.stdout


print('--- 1. регистрация компании ---')
r = requests.post(SIGNUP + '/register', data={
    'fio': 'Тест Живой', 'email': email, 'company': f'LIVE {rid}',
    'password': PASSWORD, 'did': ''}, timeout=120)
# Код компании берётся из БД, а не из текста страницы: страница отвечает по-
# разному («код ...» есть только на успешной регистрации), и regex молча
# промахивался — скрипт уходил в заглушку co-<rid> и искал ps_auths не того
# тенанта. users.username == email, tenant_id == код.
tid = ''
for _ in range(10):
    line = sql(f"SELECT tenant_id FROM users WHERE username='{email}'")
    m = re.search(r'tenant_id=(\S+)', line)
    if m:
        tid = m.group(1)
        break
    time.sleep(3)
print('   signup:', r.status_code, 'tenant =', tid or 'НЕ ОПРЕДЕЛЁН')
if not tid:
    sys.exit(1)

print('--- 2. вход в консоль, транк ---')
s = requests.Session()
s.post(CONSOLE + '/login', data={'username': email, 'password': PASSWORD},
       timeout=60)
print('   /calls/log:', s.get(CONSOLE + '/calls/log', timeout=60).status_code)
prov = s.get(CONSOLE + '/trunks', timeout=60)
pid = (re.findall(r'<option[^>]*value="(\d+)"', prov.text) or [None])[0]
did = f'7495{secrets.randbelow(1000000):06d}'
s.post(CONSOLE + '/trunks/add', data={
    'provider_id': pid or '1', 'login': f'trunk{rid}',
    'password': 'TrunkPass123', 'did': did}, timeout=120, allow_redirects=True)
print('   транк в списке:', did in s.get(CONSOLE + '/trunks', timeout=60).text,
      '(provider_id=%s)' % pid)

print('--- 3. SIP-пароль из ps_auths ---')
line = sql(f"SELECT password FROM ps_auths WHERE id='{tid}-2001'")
sip_pwd = (re.search(r'password=(\S+)', line) or [None, ''])[1]
print('   найден' if sip_pwd else f'НЕ найден: {line}')
if not sip_pwd:
    sys.exit(1)

print('--- 4. регистрация UA поверх wss ---')
loop = asyncio.new_event_loop()


async def keep():
    ua = SipWs('wss://localhost:8089/ws', f'{tid}-2001', sip_pwd, verify=False)
    await ua.connect()
    st, info = await ua.register()
    if st == 401:
        auth = digest_auth(info['headers'], f'{tid}-2001', sip_pwd,
                           'REGISTER', f'sip:{ua.host}')
        st, info = await ua.register(auth=auth)
    print(f'   REGISTER -> {st}')
    return ua


ua = loop.run_until_complete(keep())
print('   contact у AOR:', tid in (ast('pjsip show contacts') or ''))


async def pump(seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            await asyncio.wait_for(ua.ws.recv(), timeout=1)
        except asyncio.TimeoutError:
            continue
        except Exception:
            break


threading.Thread(target=lambda: loop.run_until_complete(pump(90)),
                 daemon=True).start()
time.sleep(2)

print('--- 5. постановка звонка ---')
r = s.post(CONSOLE + '/callout', json={'exten': '2001', 'number': DIALED},
           timeout=60)
print('   /callout:', r.status_code, r.text[:160])

print('--- 6. журнал ---')
seen = False
for i in range(12):
    time.sleep(5)
    if DIALED in s.get(CONSOLE + '/calls/log', timeout=60).text:
        seen = True
        print(f'   ЕСТЬ В ЖУРНАЛЕ через ~{5 * (i + 1)} сек')
        break
if not seen:
    print('   нет строки в журнале')
print('   calls:', sql(
    f"SELECT id, from_number, to_number, status FROM calls WHERE to_number='{DIALED}'"))
print('   AMI-лог постановки:', (ast('module show like app_call_out') or '')[:80])

