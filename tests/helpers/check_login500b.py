import requests
s = requests.Session()
r = s.post('http://localhost:5000/login',
           data={'username': 'acceptance-acme-test@example.test', 'password': 'Secret123!'},
           timeout=30, allow_redirects=False)
open(r'var/login_resp.html', 'w', encoding='utf-8').write(r.text)
print('login_status', r.status_code)
# find the first "line current" block (the failing source line)
import re
idx = r.text.find('line current')
print('snippet:', r.text[idx-400:idx+400] if idx>0 else 'no line current')