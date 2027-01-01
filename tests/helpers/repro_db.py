import pymysql
c = pymysql.connect(host='localhost', port=3306, user='root', password='zRSP57gJxOZoVkHTbNL4m3Cy', database='call_center', autocommit=True, connect_timeout=10)
cur = c.cursor()
def one(sql):
    cur.execute(sql); r = cur.fetchone(); return r[0] if r else None
print('T1(acc-tenant tenant_id):', one("SELECT tenant_id FROM users WHERE username='acc-tenant@example.test'"))
print('PT(pro tenant id):', one("SELECT id FROM tenants WHERE plan='pro' ORDER BY id DESC LIMIT 1"))
print('CU(admin user id of T1):', one("SELECT id FROM users WHERE tenant_id=(SELECT tenant_id FROM users WHERE username='acc-tenant@example.test') AND is_admin=1 ORDER BY id LIMIT 1"))
print('tenant_extensions count for T1:', one("SELECT COUNT(*) FROM tenant_extensions WHERE tenant_id=(SELECT tenant_id FROM users WHERE username='acc-tenant@example.test')"))
print('max_extensions T1:', one("SELECT max_extensions FROM tenants WHERE id=(SELECT tenant_id FROM users WHERE username='acc-tenant@example.test')"))
print('tenant_webhooks rows:', one("SELECT COUNT(*) FROM tenant_webhooks"))
print('admin_audit rows:', one("SELECT COUNT(*) FROM admin_audit"))
print('calls.category_id sample:', one("SELECT COUNT(*) FROM calls WHERE category_id IS NOT NULL"))
print('call_categories problem id:', one("SELECT id FROM call_categories WHERE slug='problem'"))
c.close()
