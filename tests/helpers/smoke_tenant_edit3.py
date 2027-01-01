import sys, py_compile
from types import SimpleNamespace
sys.path.insert(0, r'C:\workspace\saas_call_center\services\app')
import app as appmod

try:
    py_compile.compile(r'C:\workspace\saas_call_center\services\app\pages\admin.py', doraise=True)
    print('py_compile admin.py OK')
except Exception as e:
    print('py_compile FAIL', repr(e))

env = appmod.app.jinja_env
for t in ('admin/admin.html', 'admin/tenant_edit.html'):
    try:
        env.get_template(t); print('PARSE OK', t)
    except Exception as e:
        print('PARSE FAIL', t, '->', repr(e))

with appmod.app.test_request_context():
    from flask import render_template, url_for
    print('url_for admin_index ->', url_for('admin_bp.admin_index'))
    print('url_for admin_tenant_edit ->', url_for('admin_bp.admin_tenant_edit', tid='acme'))
    t = SimpleNamespace(id='acme', name='Acme', plan='pro', status='active',
                        max_extensions=5, max_trunks=1, monthly_call_limit=100, created_at='2026-01-01')
    out_e = render_template('admin/tenant_edit.html', tenant=t, platform_admin=True)
    print('RENDER tenant_edit len', len(out_e))
    print('  Сохранить ->', 'Сохранить' in out_e, '| Отменить ->', 'Отменить' in out_e)
    print('  Отменить href ->/tenants (admin_index) ->', '/tenants' in out_e)
    print('  список компаний link gone ->', 'список компаний' not in out_e)
    print('  к компании gone ->', 'к компании' not in out_e)
    stub_row = SimpleNamespace(id='acme', name='Acme', plan='pro', status='active', created_at='x',
                               users_n=1, exten_n=2, contacts_n=3, did_n=0, trunks_n=1, queues_n=0,
                               calls_month=5, last_call='', reg_ok=1, reg_total=1)
    out_a = render_template('admin/admin.html', rows=[stub_row], q='', platform_admin=True)
    print('RENDER admin.html len', len(out_a))
    print('  Изменить btn ->', 'Изменить' in out_a, '| Редактировать btn gone ->', 'Редактировать' not in out_a)
    print('  Удалить btn ->', 'Удалить' in out_a)