import requests, time, json

CONSOLE = 'http://localhost:5000'
s = requests.Session()
r = s.post(CONSOLE + '/login', data={'username': 'admin', 'password': 'Ybs6k2B1gEVNOdeKXlUZTAopMm0xjfw5487HJrnCFhPWSGLR'}, timeout=30)
print('login', r.status_code)
r = s.post(CONSOLE + '/callout', json={'exten': '2001', 'number': '79991234567'}, timeout=60)
print('callout', r.status_code, r.text[:300])
time.sleep(14)
log = s.get(CONSOLE + '/calls/log', timeout=60).text
print('number_in_log', '79991234567' in log)
print('endpoint_in_log', ('live-c732df-2001' in log) or ('acme-test-2001' in log))
print('rows_in_log', log.count('live-c732df'))
