import requests
s = requests.Session()
r = s.post('http://localhost:5000/login',
           data={'username': 'acceptance-acme-test@example.test', 'password': 'Secret123!'},
           timeout=30, allow_redirects=False)
print('login_status', r.status_code)
txt = r.text
import re
m = re.search(r'<pre class="line current">.*?</pre>', txt)
print('traceback_snippet:')
# print lines around 'Error' in the html
for line in txt.splitlines():
    if 'Error' in line or 'line ' in line and 'in' in line:
        print('  ', line.strip()[:200])
print('--- last 15 non-empty html lines ---')
lines = [l for l in txt.splitlines() if l.strip()]
for l in lines[-15:]:
    print('  ', l.strip()[:240])