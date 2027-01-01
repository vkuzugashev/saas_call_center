import pymysql
import requests

c = pymysql.connect(host='localhost', port=3306, user='root',
                    password='zRSP57gJxOZoVkHTbNL4m3Cy', database='call_center')
cur = c.cursor()
cur.execute("SELECT username, password_hash FROM users WHERE username LIKE 'acc-tenant%'")
rows = list(cur.fetchall())
print('rows', rows)

cands = ['Secret123!', 'secret123!', 'Secret123', 'Secret1234!', 'Password123!',
         'VpN2001callerid', '12345678', 'Secret!123']
for pw in cands:
    s = requests.Session()
    r = s.post('http://localhost:5000/login',
               data={'username': 'acc-tenant@example.test', 'password': pw}, timeout=30)
    if r.status_code == 302:
        print('PASSWORD OK:', pw)
        break
else:
    print('no candidate 302; last status', r.status_code)
