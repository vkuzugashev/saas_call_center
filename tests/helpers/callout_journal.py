import os, re, secrets, subprocess, sys, time
import requests

SIGNUP = 'http://localhost:8890'
CONSOLE = 'http://localhost:5000'
rid = secrets.token_hex(3)
email = f'co{rid}@example.test'
pwd = 'Secret123!'
r = requests.post(SIGNUP + '/register', data={'fio': 'Тест Исходящий', 'email': email, 'company': f'CO {rid}', 'password': pwd, 'did': ''}, timeout=120)
print('signup', r.status_code)
m = re.search(r'код ([a-z0-9-]+)', r.text)
tid = m.group(1) if m else f'co-{rid}'
print('tenant', tid)

s = requests.Session()
r = s.post(CONSOLE + '/login', data={'username': email, 'password': pwd}, timeout=60)
print('login', r.status_code)

prov = s.get(CONSOLE + '/trunks', timeout=60)
provider_id = (re.findall(r'<option[^>]*value="(\d+)"', prov.text) or [None])[0]
did = f'7495{secrets.randbelow(1000000):06d}'
r = s.post(CONSOLE + '/trunks/add', data={'provider_id': provider_id or '1', 'login': f'trunk{rid}', 'password': 'TrunkPass123', 'did': did}, timeout=120, allow_redirects=True)
page = s.get(CONSOLE + '/trunks', timeout=60).text
trunk_ok = r.status_code == 200 and did in page
print('trunk_ok', trunk_ok)

root_pwd = ''
env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'services', '.env')
if os.path.exists(env_path):
    with open(env_path) as f:
        for line in f:
            if line.startswith('MARIADB_ROOT_PASSWORD='):
                root_pwd = line.strip().split('=', 1)[1]
out = subprocess.run(['docker', 'exec', 'scc-mariadb', 'mariadb', '-uroot', f'-p{root_pwd}', 'call_center', '-e', f"SELECT password FROM ps_auths WHERE id='{tid}-2001'"], capture_output=True, text=True, timeout=30)
rows = [l for l in out.stdout.splitlines() if l.strip() and not l.startswith('password') and not l.startswith('---')]
sip_pwd = rows[0].strip() if rows else ''
print('sip_pwd', 'есть' if sip_pwd else 'нет')

ua = None
ua_log = 'var/ua_callout.log'
if sip_pwd:
    ua = subprocess.Popen([sys.executable, 'scripts/accept_webphone.py', '--tenant', tid, '--exten', '2001', '--password', sip_pwd, '--insecure', '--hold', '90', '--answer'], stdout=open(ua_log, 'w'), stderr=subprocess.STDOUT)
    waited = 0
    while waited < 25:
        time.sleep(1); waited += 1
        if os.path.exists(ua_log) and 'OK   REGISTER' in open(ua_log).read():
            break
    ua_ok = os.path.exists(ua_log) and 'OK   REGISTER' in open(ua_log).read() and 'FAIL' not in open(ua_log).read()
    print('ua_ok', ua_ok)
else:
    ua_ok = False

r = s.post(CONSOLE + '/callout', json={'exten': '2001', 'number': '79991234567'}, timeout=60)
print('callout', r.status_code, r.text[:160])

dialed = '79991234567'
seen = False
for _ in range(12):
    time.sleep(5)
    if dialed in s.get(CONSOLE + '/calls/log', timeout=60).text:
        seen = True
        break
print('journal_number_seen', seen)

rows2 = subprocess.run(['docker', 'exec', 'scc-mariadb', 'mariadb', '-uroot', f'-p{root_pwd}', 'call_center', '-e', "SELECT id, tenant_id, caller, callee, call_status FROM calls ORDER BY id DESC LIMIT 3"], capture_output=True, text=True, timeout=30)
print(rows2.stdout)

if ua:
    ua.terminate(); ua.wait(timeout=5)