import sys, py_compile
from types import SimpleNamespace
sys.path.insert(0, r'C:\workspace\saas_call_center\services\app')
import app as appmod

print('--- py_compile admin.py')
try:
    py_compile.compile(r'C:\workspace\saas_call_center\services\app\pages\admin.py', doraise=True)
    print('py_compile admin.py OK')
except Exception as e:
    print('py_compile FAIL', repr(e))

env = appmod.app.jinja_env
for t in ('admin/admin.html', 'admin/tenant.html', 'admin/tenant_edit.html', 'base.html'):
    try:
        env.get_template(t); print('PARSE OK', t)
    except Exception as e:
        print('PARSE FAIL', t, '->', repr(e))

with appmod.app.test_request_context():
    from flask import render_template, url_for
    print('url_for admin_tenant_edit ->', url_for('admin_bp.admin_tenant_edit', tid='acme'))
    print('url_for admin_tenant_delete ->', url_for('admin_bp.admin_tenant_delete', tid='acme'))
    stub_tenant = SimpleNamespace(id='acme', name='Acme', plan='pro', status='active',
                                  max_extensions=5, max_trunks=1, monthly_call_limit=100, created_at='2026-01-01')
    try:
        out = render_template('admin/tenant_edit.html', tenant=stub_tenant, platform_admin=True)
        print('RENDER tenant_edit.html len', len(out), '| Сохранить ->', 'Сохранить' in out, '| name value ->', 'value="Acme"' in out, '| plan selected pro ->', 'selected' in out)
    except Exception as e:
        print('RENDER tenant_edit FAIL', repr(e))
    try:
        out2 = render_template('admin/admin.html', rows=[], q='', platform_admin=True)
        print('RENDER admin.html len', len(out2), '| header действия ->', 'действия' in out2, '| Редактировать header btn absent(row empty) ok')
    except Exception as e:
        print('RENDER admin.html FAIL', repr(e))
    try:
        out3 = render_template('admin/tenant.html', tenant=stub_tenant, users=[], exten=[], contacts=[], dids=[], trunks=[], queue=[], members=[], regs=[], realtime=[], calls=[], webhook=None, platform_admin=True)
        print('RENDER tenant.html len', len(out3), '| Действия block gone ->', 'Действия' not in out3, '| Удалить компанию gone ->', 'Удалить компанию' not in out3, '| Номера (консоль компании) gone ->', 'Номера (консоль компании)' not in out3)
    except Exception as e:
        print('RENDER tenant.html FAIL', repr(e))