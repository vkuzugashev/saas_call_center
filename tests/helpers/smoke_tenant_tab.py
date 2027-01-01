import sys
from types import SimpleNamespace
sys.path.insert(0, r'C:\workspace\saas_call_center\services\app')
import app as appmod

env = appmod.app.jinja_env
for t in ('admin/tenant.html', 'admin/admin.html'):
    try:
        env.get_template(t); print('PARSE OK', t)
    except Exception as e:
        print('PARSE FAIL', t, '->', repr(e))

with appmod.app.test_request_context():
    from flask import render_template, url_for
    print('url_for admin_tenant_users ->', url_for('admin_bp.admin_tenant_users', tid='acme'))
    t = SimpleNamespace(id='acme', name='Acme', plan='pro', status='active',
                        max_extensions=5, max_trunks=1, monthly_call_limit=100, created_at='2026-01-01')
    out_t = render_template('admin/tenant.html', tenant=t, users=[], exten=[], contacts=[], dids=[],
                            trunks=[], queue=[], members=[], regs=[], realtime=[], calls=[], webhook=None,
                            platform_admin=True)
    print('RENDER tenant.html len', len(out_t))
    print('  Сводка tab gone ->', 'Сводка' not in out_t)
    print('  Пользователи tab ->', 'Пользователи' in out_t and '/tenant/acme/users' in out_t)
    stub_row = SimpleNamespace(id='acme', name='Acme', plan='pro', status='active', created_at='x',
                               users_n=1, exten_n=2, contacts_n=3, did_n=0, trunks_n=1, queues_n=0,
                               calls_month=5, last_call='', reg_ok=1, reg_total=1)
    out_a = render_template('admin/admin.html', rows=[stub_row], q='', platform_admin=True)
    print('RENDER admin.html len', len(out_a))
    print('  row id link -> admin_tenant_users ->', '/tenant/acme/users' in out_a)
    print('  row id link to admin_tenant gone ->', '/tenant/acme"' not in out_a and 'admin_tenant' not in out_a)