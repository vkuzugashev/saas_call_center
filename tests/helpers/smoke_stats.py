import sys
sys.path.insert(0, r'C:\workspace\saas_call_center\services\app')
import app as appmod

env = appmod.app.jinja_env
for t in ('admin/stats.html', 'base.html'):
    try:
        env.get_template(t)
        print('PARSE OK', t)
    except Exception as e:
        print('PARSE FAIL', t, '->', repr(e))

from types import SimpleNamespace

with appmod.app.test_request_context():
    from flask import render_template
    stub_user = SimpleNamespace(is_authenticated=True, username='admin')
    base_ctx = dict(db_size='1.0 GB', db_bytes=1048576, tables=[],
               calls={'d1': [], 'd7': [], 'd30': [], 'total': 0}, max_calls=1,
               rec={'total_bytes': 0, 'path': 'n/a', 'tenants': []}, hb=lambda x: str(x),
               modules={'MOD_STATISTIC': True, 'MOD_RECORD': False, 'MOD_TRANSCRIPT': False, 'MOD_NEW_CALL': False},
               tenant_scope=None)

    for pa in (True, False):
        out = render_template('admin/stats.html', current_user=stub_user, platform_admin=pa, **base_ctx)
        print('--- platform_admin =', pa, 'len', len(out))
        for needle in ('Статистика площадки', 'Настройки', 'Провайдеры', 'admin_bp.admin_settings_providers'):
            print('  contains', needle, '->', needle in out)

    # anonymous: dropdown must be hidden
    anon = SimpleNamespace(is_authenticated=False, username='гость')
    out = render_template('admin/stats.html', current_user=anon, platform_admin=True, **base_ctx)
    print('--- anonymous platform_admin=True: Настройки in out ->', 'Настройки' in out)

    # renamed menu label check (platform_admin=True output from last loop iteration)
    pa_out = render_template('admin/stats.html', current_user=stub_user, platform_admin=True, **base_ctx)
    print('--- nav label: Площадки in out ->', 'Площадки' in pa_out, '| singular Площадка in out ->', 'Площадка' in pa_out)