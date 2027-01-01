import pymysql
c = pymysql.connect(host='localhost', port=3306, user='root', password='zRSP57gJxOZoVkHTbNL4m3Cy', database='call_center', autocommit=True, connect_timeout=10)
cur = c.cursor()
def q(sql):
    cur.execute(sql); r = cur.fetchone(); return r[0] if r else None
# signup via app_signup first (creates tenant 'repro53'), then:
tid = 'repro53'
print('tenant exists:', q(f"SELECT id FROM tenants WHERE id='{tid}'"))
print('user email:', q(f"SELECT username FROM users WHERE tenant_id='{tid}' LIMIT 1"))
cur.execute(f"UPDATE tenants SET max_extensions=1 WHERE id='{tid}'")
cur.execute(f"INSERT IGNORE INTO tenant_extensions (tenant_id,exten,endpoint_id,username,password,callerid,fio) VALUES ('{tid}','3000','{tid}-3000','u3000','VpN2001callerid','3000','Preseed')")
print('tenant_extensions rows for repro53:', q(f"SELECT COUNT(*) FROM tenant_extensions WHERE tenant_id='{tid}'"))
print('max_extensions repro53:', q(f"SELECT max_extensions FROM tenants WHERE id='{tid}'"))
c.close()
