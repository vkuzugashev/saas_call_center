import requests
s = requests.Session()
s.post('http://localhost:5000/login', data={'username': 'acceptance-acme-test@example.test', 'password': 'Secret123!'}, timeout=30, allow_redirects=False)
r2 = s.get('http://localhost:5000/admin', timeout=30)
print('admin', r2.status_code, 'tr', r2.text.count('<tr>'), 'nav_href_in_admin', r2.text.count('href="/admin"'), 'all_companies', 'Площадка — все компании' in r2.text)
r3 = s.get('http://localhost:5000/', timeout=30)
print('index', r3.status_code, 'nav_href_in_index', r3.text.count('href="/admin"'), 'ploschadka_text', 'Площадка' in r3.text)
# g.platform_admin debug: check if any 'platform_admin' string in rendered
print('admin_has_platform_admin_str', 'platform_admin' in r2.text)
print('index_has_platform_admin_str', 'platform_admin' in r3.text)