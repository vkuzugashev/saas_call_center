import requests
s = requests.Session()
r = s.post('http://localhost:5000/login',
           data={'username': 'acceptance-acme-test@example.test', 'password': 'Secret123!'},
           timeout=30, allow_redirects=False)
print('login_status', r.status_code, 'loc', r.headers.get('Location', ''))
r2 = s.get('http://localhost:5000/admin', timeout=30)
print('admin_status', r2.status_code, 'tr_count', r2.text.count('<tr>'))
print('has_ploschadka', 'Площадка' in r2.text, 'has_all_companies', 'Площадка — все компании' in r2.text)
r3 = s.get('http://localhost:5000/', timeout=30)
print('nav_admin_href', r3.text.count('href="/admin"'))
r4 = requests.get('http://localhost:5000/', timeout=30)
print('anon_nav_admin_href', r4.text.count('href="/admin"'))