import pymysql

c = pymysql.connect(host='localhost', port=3306, user='root',
                    password='zRSP57gJxOZoVkHTbNL4m3Cy', database='call_center')
cur = c.cursor()
cur.execute("SELECT id, name, plan, status FROM tenants WHERE name LIKE 'Acme%' OR id='acme-test'")
print('acme tenants:', [r for r in cur.fetchall()])
cur.execute("SELECT id, username, tenant_id FROM users WHERE username LIKE 'acc%' OR username LIKE '%acme%'")
print('acc users:', [r for r in cur.fetchall()])
cur.execute("SELECT COUNT(*) FROM tenants")
print('tenants total:', cur.fetchone()[0])
