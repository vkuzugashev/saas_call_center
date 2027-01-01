import os, sys, traceback
os.environ.setdefault('DB_DRIVER', 'mysql')
os.environ.setdefault('DB_HOST', '127.0.0.1')
os.environ.setdefault('DB_PORT', '3306')
os.environ.setdefault('DB_USER', 'scc')
os.environ.setdefault('DB_PWD', 'zmaWu419oJrESjqFGUc2dDsi')
os.environ.setdefault('DB_NAME', 'call_center')
os.environ.setdefault('PLATFORM_ADMIN_ALL_TENANTS', '1')
os.environ.setdefault('PLATFORM_ADMIN_EMAILS', 'admin')
sys.path.insert(0, r'C:\workspace\saas_call_center\services\app')
out = []
try:
    from app import app
    with app.test_request_context():
        out.append('url_for admin_tenant_crm -> ' + app.url_for('admin_tenant_crm', tid='acme-test'))
    c = app.test_client()
    with c.session_transaction() as s:
        s['_user_id'] = '1'
        s['user_id'] = 1
    r = c.get('/tenant/acme-test', follow_redirects=True)
    h = r.get_data(as_text=True)
    out.append('GET /tenant/acme-test -> ' + str(r.status_code))
    out.append('CRM tab href /tenant/acme-test/crm in tenant page -> ' + str('/tenant/acme-test/crm' in h))
    out.append('title Acme Test -> ' + str('Acme Test' in h))
    out.append('badge absent when no tenant_crm row -> ' + str('crm_type' not in h))
    from app import get_db
    from sqlalchemy import text
    with get_db() as ses:
        ses.execute(text("INSERT INTO tenant_crm (tenant_id, crm_type, cfg) VALUES (:t, :c, '{}') ON DUPLICATE KEY UPDATE crm_type=:c"), {'t': 'acme-test', 'c': 'bitrix24'})
        ses.commit()
    r2 = c.get('/tenant/acme-test', follow_redirects=True)
    h2 = r2.get_data(as_text=True)
    out.append('badge bitrix24 in tenant page after row -> ' + str('bitrix24' in h2))
    r3 = c.get('/tenant/acme-test/crm', follow_redirects=True)
    out.append('GET /tenant/acme-test/crm (mirror) -> ' + str(r3.status_code))
    out.append('mirror page has CRM form marker -> ' + str('CRM — интеграция' in r3.get_data(as_text=True)))
    with get_db() as ses:
        ses.execute(text("DELETE FROM tenant_crm WHERE tenant_id=:t"), {'t': 'acme-test'})
        ses.commit()
    out.append('cleanup tenant_crm acme-test -> row gone')
except Exception:
    out.append('ERROR: ' + traceback.format_exc())
with open(r'C:\workspace\saas_call_center\var\chk_tenant_crm_tab_out.txt', 'w', encoding='utf-8') as f:
    f.write('\n'.join(out))