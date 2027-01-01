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
    from flask import render_template
    t = SimpleNamespace(id='acme', name='Acme', plan='pro', status='active',
                        max_extensions=5, max_trunks=1, monthly_call_limit=100, created_at='2026-01-01')
    out = render_template('admin/tenant_edit.html', tenant=t, platform_admin=True)
    print('RENDER len', len(out))
    labels = ['Имя компании', 'План', 'Статус', 'Номеров (max_ext)', 'Транков (max_trunk)', 'Звонков/мес']
    for l in labels:
        print('  label', l, '->', l in out)
    for i in ['t_name', 't_plan', 't_status', 't_max_ext', 't_max_trunk', 't_calls']:
        print('  id', i, '->', ('id="%s"' % i) in out)
    print('  Сохранить btn ->', 'Сохранить' in out, '| name value ->', 'value="Acme"' in out)