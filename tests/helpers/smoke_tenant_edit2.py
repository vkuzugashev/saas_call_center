import sys
from types import SimpleNamespace
sys.path.insert(0, r'C:\workspace\saas_call_center\services\app')
import app as appmod

env = appmod.app.jinja_env
try:
    env.get_template('admin/tenant_edit.html'); print('PARSE OK admin/tenant_edit.html')
except Exception as e:
    print('PARSE FAIL', repr(e))

with appmod.app.test_request_context():
    from flask import render_template, url_for
    print('url_for admin_tenant_edit ->', url_for('admin_bp.admin_tenant_edit', tid='acme'))
    print('url_for admin_tenant ->', url_for('admin_bp.admin_tenant', tid='acme'))
    t = SimpleNamespace(id='acme', name='Acme', plan='pro', status='active',
                        max_extensions=5, max_trunks=1, monthly_call_limit=100, created_at='2026-01-01')
    out = render_template('admin/tenant_edit.html', tenant=t, platform_admin=True)
    print('RENDER len', len(out))
    for l in ['Имя компании', 'План', 'Статус', 'Номеров (max_ext)', 'Транков (max_trunk)', 'Звонков/мес']:
        print('  label', l, '->', l in out)
    print('  Сохранить btn ->', 'Сохранить' in out)
    print('  Отменить btn ->', 'Отменить' in out)
    print('  к компании link gone ->', 'к компании' not in out)
    print('  список компаний kept ->', 'список компаний' in out)
    print('  button row own line (row g-2 before btn) ->', out.count('row g-2 mb-3') >= 2)