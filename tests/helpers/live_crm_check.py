# -*- coding: utf-8 -*-
import os

os.environ.setdefault('DB_HOST', '127.0.0.1')
os.environ.setdefault('DB_PORT', '3306')
os.environ.setdefault('DB_USER', 'scc')
os.environ.setdefault('DB_PWD', 'zmaWu419oJrESjqFGUc2dDsi')
os.environ.setdefault('DB_NAME', 'call_center')
os.environ.setdefault('PLATFORM_ADMIN_EMAILS', 'admin')
os.environ.setdefault('PLATFORM_ADMIN_ALL_TENANTS', '1')
import sys

sys.path.insert(0, r'C:\workspace\saas_call_center\services\app')
import urllib.request, urllib.parse, http.cookiejar

cj = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

def live(path, method='GET', data=None, base='http://127.0.0.1:5000'):
    url = base + path
    req = urllib.request.Request(url, data=data, method=method)
    try:
        r = opener.open(req, timeout=10)
        return r.status, r.read().decode('utf-8', 'replace'), r.headers.get('Location')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace'), e.headers.get('Location')

ok = False
for user, pw in [('admin', 'admin'), ('admin', 'Secret123!'), ('acceptance-acme-test@example.test', 'Secret123!'),
                 ('admin', 'password'), ('admin', '123456')]:
    data = urllib.parse.urlencode({'username': user, 'password': pw}).encode()
    code, body, loc = live('/login', 'POST', data=data)
    print('LOGIN %-35s %-12s -> %s LOC=%s' % (user, pw, code, loc))
    if code == 302 and loc and '/login' not in (loc or ''):
        ok = True
        break
    if code == 200 and 'login' not in (loc or ''):
        ok = True
        break

if ok:
    for path in ['/settings/crm?tid=acme-test', '/tenant/acme-test/crm']:
        code, body, loc = live(path)
        nav = body[body.find('CRM-каталог') - 160:body.find('CRM-каталог') + 40] if 'CRM-каталог' in body else 'NO-CRM-каталог-NAV'
        form = ''
        m = __import__('re').search(r'<form[^>]*action="([^"]*)"', body)
        form = m.group(1) if m else 'NO-FORM'
        print('LIVE %-32s -> %s | nav slice: %s | form action: %s' % (path, code, nav, form))
else:
    print('NO LOGIN OK — проверяю только публичный 302 на /settings/crm')
    code, body, loc = live('/settings/crm?tid=acme-test')
    print('LIVE /settings/crm?tid=acme-test (анонимно) -> %s LOC=%s' % (code, loc))