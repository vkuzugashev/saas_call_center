import sys
from types import SimpleNamespace
sys.path.insert(0, r'C:\workspace\saas_call_center\services\app')
import app as appmod

env = appmod.app.jinja_env
try:
    env.get_template('admin/tenant.html'); print('PARSE OK admin/tenant.html')
except Exception as e:
    print('PARSE FAIL', repr(e))

with appmod.app.test_request_context():
    from flask import render_template
    t = SimpleNamespace(id='acme', name='Acme', plan='pro', status='active',
                        max_extensions=5, max_trunks=1, monthly_call_limit=100, created_at='2026-01-01')
    out = render_template('admin/tenant.html', tenant=t, users=[], exten=[], contacts=[], dids=[],
                          trunks=[], queue=[], members=[], regs=[], realtime=[], calls=[], webhook=None,
                          platform_admin=True)
    print('RENDER len', len(out))
    print('audit link gone ->', 'аудит-лог' not in out and 'admin_audit' not in out)
    print('back link kept ->', 'список компаний' in out)