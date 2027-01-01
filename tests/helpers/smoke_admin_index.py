import sys, py_compile
from types import SimpleNamespace
sys.path.insert(0, r'C:\workspace\saas_call_center\services\app')
import app as appmod
from pages import admin as admin_mod

try:
    py_compile.compile(r'C:\workspace\saas_call_center\services\app\pages\admin.py', doraise=True)
    print('py_compile admin.py OK')
except Exception as e:
    print('py_compile FAIL', repr(e))

print('--- _row_val')
print('  ns.id ->', repr(admin_mod._row_val(SimpleNamespace(id='acme', name='Acme'), 'id')))
print('  dict id ->', repr(admin_mod._row_val({'id': 'acme', 'name': 'Acme'}, 'id')))
print('  ns missing ->', repr(admin_mod._row_val(SimpleNamespace(), 'id')))
print('  dict missing ->', repr(admin_mod._row_val({}, 'id')))

rows = [SimpleNamespace(id='acme', name='Acme Test', plan='pro', status='active', created_at='x',
                         users_n=1, exten_n=2, contacts_n=3, did_n=0, trunks_n=1, queues_n=0,
                         calls_month=5, last_call='', reg_ok=1, reg_total=1)]
q = 'test'
filt = [r for r in rows if q.lower() in admin_mod._row_val(r, 'id').lower() or q.lower() in admin_mod._row_val(r, 'name').lower()]
print('  filter q=test ->', len(filt))
q2 = 'acme'
filt2 = [r for r in rows if q2.lower() in admin_mod._row_val(r, 'id').lower() or q2.lower() in admin_mod._row_val(r, 'name').lower()]
print('  filter q=acme ->', len(filt2))

env = appmod.app.jinja_env
try:
    env.get_template('admin/admin.html'); print('PARSE OK admin/admin.html')
except Exception as e:
    print('PARSE FAIL', repr(e))
with appmod.app.test_request_context():
    from flask import render_template
    out = render_template('admin/admin.html', rows=rows, q='', platform_admin=True)
    print('RENDER admin.html len', len(out), '| Изменить ->', 'Изменить' in out, '| Редактировать gone ->', 'Редактировать' not in out)