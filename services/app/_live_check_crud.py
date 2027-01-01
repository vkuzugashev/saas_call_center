# -*- coding: utf-8 -*-
import re, urllib.request, urllib.parse, http.cookiejar, pymysql
from werkzeug.security import generate_password_hash

BASE = 'http://127.0.0.1:5000'
env = open(r'c:\workspace\saas_call_center\services\.env', encoding='utf-8').read()
PW = [l.split('=', 1)[1].strip() for l in env.splitlines() if l.startswith('DB_PWD=')][0]
PLATFORM = ('acceptance-acme-test@example.test', 'Secret123!')

def db():
    return pymysql.connect(host='127.0.0.1', port=3306, user='scc', password=PW, database='call_center')

def seed_gate_ta():
    dbc = db(); c = dbc.cursor()
    c.execute('SELECT id FROM users WHERE username=%s', ('gate-ta',))
    if not c.fetchone():
        h = generate_password_hash('GateCheck123!')
        c.execute("INSERT INTO users (id, username, password_hash, tenant_id, is_admin, fio, phone) VALUES (9997, 'gate-ta', %s, 'acme-test', 1, 'gate-ta', '79123456789')", (h,))
        dbc.commit()
    dbc.close()

def cleanup():
    dbc = db(); c = dbc.cursor()
    c.execute("DELETE FROM tenant_contacts WHERE phone='79123456789'")
    c.execute("DELETE FROM tenant_did_map WHERE did IN ('+74952222222', '+74951111111')")
    c.execute("DELETE FROM queue_table WHERE name LIKE 'live-q%'")
    c.execute("DELETE FROM tenant_extensions WHERE endpoint_id LIKE 'trunk-acme-test-74951111111'")
    c.execute("DELETE FROM ps_endpoints WHERE id LIKE 'trunk-acme-test-74951111111'")
    c.execute("DELETE FROM ps_auths WHERE id LIKE 'trunk-acme-test-74951111111'")
    c.execute("DELETE FROM ps_aors WHERE id LIKE 'trunk-acme-test-74951111111'")
    c.execute("DELETE FROM users WHERE username='gate-ta'")
    dbc.commit(); dbc.close()

class NoFollow(urllib.request.HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        return urllib.request.HTTPError(req.full_url, code, msg, headers, fp)
    def http_error_301(self, req, fp, code, msg, headers):
        return urllib.request.HTTPError(req.full_url, code, msg, headers, fp)
    def http_error_303(self, req, fp, code, msg, headers):
        return urllib.request.HTTPError(req.full_url, code, msg, headers, fp)
    def http_error_307(self, req, fp, code, msg, headers):
        return urllib.request.HTTPError(req.full_url, code, msg, headers, fp)
    def http_error_308(self, req, fp, code, msg, headers):
        return urllib.request.HTTPError(req.full_url, code, msg, headers, fp)

def make_opener():
    cj = http.cookiejar.CookieJar()
    return cj, urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj), NoFollow())

def login(email, password, opener):
    data = urllib.parse.urlencode({'username': email, 'password': password}).encode()
    try:
        r = opener.open(urllib.request.Request(BASE + '/login', data=data, method='POST'))
        return r.status
    except urllib.error.HTTPError as e:
        return e.code

def get(path):
    try:
        r = opener.open(BASE + path)
        return r.status, r.read().decode('utf-8', 'replace'), r.headers.get('Location') or r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace'), e.headers.get('Location') or e.geturl()
    except urllib.error.URLError as e:
        return 0, str(e), ''

def post(path, fields):
    data = urllib.parse.urlencode(fields).encode()
    try:
        r = opener.open(urllib.request.Request(BASE + path, data=data, method='POST'))
        return r.status, r.read().decode('utf-8', 'replace'), r.headers.get('Location') or r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace'), e.headers.get('Location') or e.geturl()
    except urllib.error.URLError as e:
        return 0, str(e), ''

cj, opener = make_opener()

def check(name, cond, extra=''):
    print(('PASS' if cond else 'FAIL') + ' | ' + name + (' | ' + str(extra) if extra else ''))
    return cond

ok = True
cleanup()
ok &= check('platform login', login(*PLATFORM, opener) == 302)

st, body, loc = get('/tenants')
ok &= check('platform /tenants 200 + banner', st == 200 and 'лощадка' in body, 'st=' + str(st))
st, body, loc = get('/tenant/acme-test')
ok &= check('platform /tenant/acme-test 200 + tabs, no /admin href, no impersonate', st == 200 and 'exten' in body and '/admin' not in body and 'Войти как админ' not in body, 'st=' + str(st))

st, body, loc = get('/admin')
ok &= check('legacy /admin -> 302 /tenants', st == 302 and loc.endswith('/tenants'), 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/admin/tenant/acme-test')
ok &= check('legacy /admin/tenant/<tid> -> 302 /tenant/<tid>', st == 302 and loc.endswith('/tenant/acme-test'), 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/admin/stats')
ok &= check('legacy /admin/stats -> 302 /stats', st == 302 and loc.endswith('/stats'), 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenants/stats')
ok &= check('legacy /tenants/stats -> 302 /stats', st == 302 and loc.endswith('/stats'), 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/stats')
ok &= check('platform /stats 200', st == 200, 'st=' + str(st))

# --- contacts CRUD (mirror route) ---
st, body, loc = get('/tenant/acme-test/contacts/new')
ok &= check('CRUD contacts: GET /tenant/<tid>/contacts/new 200', st == 200, 'st=' + str(st))
st, body, loc = post('/tenant/acme-test/contacts/new', {'name': 'live-check-contact', 'phone': '79123456789', 'contact_type': 'contact', 'email': '', 'tags': ''})
ok &= check('CRUD contacts: POST create -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/contacts')
ok &= check('CRUD contacts: list shows created phone', st == 200 and '79123456789' in body, 'st=' + str(st))
cid = '0'
rows = re.findall(r'<tr[^>]*>(.*?)</tr>', body, re.S)
for tr in rows:
    if '79123456789' in tr:
        mm = re.search(r'/tenant/acme-test/contacts/(\d+)/delete', tr)
        if mm:
            cid = mm.group(1)
if cid == '0':
    open(r'c:\workspace\saas_call_center\var\contacts_list_fail.html', 'w', encoding='utf-8').write(body)
st, body, loc = post('/tenant/acme-test/contacts/' + cid + '/delete', {})
ok &= check('CRUD contacts: POST delete -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/contacts')
ok &= check('CRUD contacts: list no longer shows phone', st == 200 and '79123456789' not in body, 'st=' + str(st) + ' cid=' + cid)
open(r'c:\workspace\saas_call_center\var\contacts_list_after_delete.html', 'w', encoding='utf-8').write(body)

# --- trunks: add via route, edit, delete ---
st, body, loc = post('/tenant/acme-test/trunks/add', {'provider_id': '3', 'did': '+74951111111', 'login': 'livechecktrunk', 'password': 'Secret123!'})
ok &= check('CRUD trunks: POST add -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
EP = 'trunk-acme-test-74951111111'
st, body, loc = get('/tenant/acme-test/trunks')
ok &= check('CRUD trunks: list shows created endpoint', st == 200 and EP in body, 'st=' + str(st) + ' body_flash=' + body[1200:1900].replace('\n', ' '))
if st == 200 and EP not in body:
    open(r'c:\workspace\saas_call_center\var\trunks_list_fail.html', 'w', encoding='utf-8').write(body)
st, body, loc = get('/tenant/acme-test/trunks/edit/' + EP)
ok &= check('CRUD trunks: GET edit form 200', st == 200, 'st=' + str(st))
st, body, loc = post('/tenant/acme-test/trunks/edit/' + EP, {'provider_id': '3', 'did': '+74951111111', 'login': 'livechecktrunk2', 'password': ''})
ok &= check('CRUD trunks: POST edit (login change) -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/trunks')
ok &= check('CRUD trunks: list shows updated login', st == 200 and 'livechecktrunk2' in body, 'st=' + str(st) + ' body_flash=' + body[:300].replace('\n', ' '))
st, body, loc = post('/tenant/acme-test/trunks/delete/' + EP, {})
ok &= check('CRUD trunks: POST delete -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/trunks')
ok &= check('CRUD trunks: list no longer shows endpoint', st == 200 and EP not in body, 'st=' + str(st))

# --- dids CRUD (re-add trunk to own a trunk_endpoint, then add/delete did) ---
st, body, loc = post('/tenant/acme-test/trunks/add', {'provider_id': '3', 'did': '+74951111111', 'login': 'livechecktrunk', 'password': 'Secret123!'})
EP2 = 'trunk-acme-test-74951111111'
st, body, loc = get('/tenant/acme-test/dids')
ok &= check('CRUD dids: GET list 200 + add form', st == 200 and 'name="did"' in body, 'st=' + str(st))
st, body, loc = post('/tenant/acme-test/did/add', {'did': '+74952222222', 'trunk_endpoint': EP2})
ok &= check('CRUD dids: POST add -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/dids')
ok &= check('CRUD dids: list shows created did', st == 200 and '+74952222222' in body, 'st=' + str(st))
st, body, loc = post('/tenant/acme-test/did/delete', {'did': '+74952222222'})
ok &= check('CRUD dids: POST delete -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/dids')
ok &= check('CRUD dids: list no longer shows did', st == 200 and '+74952222222' not in body, 'st=' + str(st))
post('/tenant/acme-test/trunks/delete/' + EP2, {})

# --- queue CRUD ---
st, body, loc = get('/tenant/acme-test/queue/new')
ok &= check('CRUD queue: GET /tenant/<tid>/queue/new 200', st == 200, 'st=' + str(st))
st, body, loc = post('/tenant/acme-test/queue/new', {'name': 'live-q', 'strategy': 'ringall', 'maxlen': '10'})
ok &= check('CRUD queue: POST create -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/queue')
ok &= check('CRUD queue: list shows live-q', st == 200 and 'live-q' in body, 'st=' + str(st))
st, body, loc = get('/tenant/acme-test/queue/edit/live-q')
ok &= check('CRUD queue: GET edit form 200', st == 200, 'st=' + str(st))
st, body, loc = post('/tenant/acme-test/queue/edit/live-q', {'name': 'live-q2', 'strategy': 'fewestcalls', 'maxlen': '20'})
ok &= check('CRUD queue: POST edit (rename) -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/queue')
ok &= check('CRUD queue: list shows live-q2 not live-q', st == 200 and 'live-q2' in body and 'live-q' not in body.replace('live-q2', ''), 'st=' + str(st))
st, body, loc = post('/tenant/acme-test/queue/delete/live-q2', {})
ok &= check('CRUD queue: POST delete -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/queue')
ok &= check('CRUD queue: list no longer shows queue', st == 200 and 'live-q' not in body and 'live-q2' not in body, 'st=' + str(st))

# --- tenant-admin gate on the new routes ---
cj2, opener = make_opener()
seed_gate_ta()
ok &= check('gate-ta login', login('gate-ta', 'GateCheck123!', opener) == 302)

st, body, loc = get('/tenant/acme-test/queue/new')
ok &= check('gate: own /tenant/<own>/queue/new 200 (not 403)', st == 200, 'st=' + str(st))
st, body, loc = get('/tenant/zzz-test-t/queue/new')
ok &= check('gate: чужой /tenant/<other>/queue/new -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/contacts/new')
ok &= check('gate: own /tenant/<own>/contacts/new 200', st == 200, 'st=' + str(st))
st, body, loc = get('/tenant/zzz-test-t/contacts/new')
ok &= check('gate: чужой contacts/new -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)
st, body, loc = get('/tenant/acme-test/dids')
ok &= check('gate: own /tenant/<own>/dids 200', st == 200, 'st=' + str(st))
st, body, loc = get('/tenant/zzz-test-t/dids')
ok &= check('gate: чужой /tenant/<other>/dids -> 302', st == 302, 'st=' + str(st) + ' loc=' + loc)

print('LIVE: ' + ('ALL PASS' if ok else 'SOME FAILED'))
cleanup()