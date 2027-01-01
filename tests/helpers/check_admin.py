import re
import requests

s = requests.Session()
r = s.post('http://localhost:5000/login',
           data={'username': 'acc-tenant@example.test', 'password': 'Secret123!'},
           timeout=30)
print('login', r.status_code)
a = s.get('http://localhost:5000/admin', timeout=30)
print('admin', a.status_code)
print('has Площадка:', 'Площадка' in a.text)
print('tr count:', a.text.count('<tr>'))
rows = re.findall(r'admin/tenant/(co-[0-9a-f]{6})', a.text)
print('tenant rows in list:', len(rows), rows[:3])
print('nav link:', 'href="/admin"' in a.text)
b = s.get('http://localhost:5000/', timeout=30)
print('index has Площадка nav:', 'Площадка' in b.text)
