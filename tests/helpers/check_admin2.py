import requests
s = requests.Session()
r = s.post('http://localhost:5000/login',
           data={'username': 'acceptance-acme-test@example.test', 'password': 'Secret123!'},
           timeout=30, allow_redirects=False)
print('login', r.status_code, 'set-cookie', dict(s.cookies))
r2 = s.get('http://localhost:5000/admin', timeout=30, allow_redirects=False)
print('admin_no_follow', r2.status_code)
print('admin_body_head:', r2.text[:300].replace('\n', ' '))
r3 = s.get('http://localhost:5000/admin', timeout=30, allow_redirects=True)
print('admin_follow', r3.status_code, 'len', len(r3.text), 'tr', r3.text.count('<tr>'), 'all_companies', 'Площадка — все компании' in r3.text, 'ploschadka', 'Площадка' in r3.text)
r4 = s.get('http://localhost:5000/', timeout=30)
print('nav_admin', r4.text.count('href="/admin"'), 'g_platform in page', 'platform_admin' in r4.text)