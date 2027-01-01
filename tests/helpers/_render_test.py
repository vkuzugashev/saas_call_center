import sys, os
sys.path.insert(0, r'c:\workspace\saas_call_center\services\app')
os.environ.setdefault('APP_FLASK_DEBUG','false')
from flask import render_template
from types import SimpleNamespace
import app as appmod
app = appmod.app
chk = lambda b: 'OK' if b else 'FAIL'
tenant = SimpleNamespace(name='Acme', id='acme-test')
edit = dict(name='q1', strategy='ringall', maxlen=10, timeout=None, retry=None, wrapuptime=None, weight=None, context=None, musicclass=None, announce=None, autofill=None, ringinuse=None, joinempty=None, leavewhenempty=None)
members = [(1,'PJSIP/2001','2001',0,0),(2,'PJSIP/2002','2002',0,None)]
free_extens = [('2003',),('2004',)]
rows = [('q1','ringall',10),('q2','leastrecent',None)]
with app.test_request_context():
    out_list = render_template('admin/tenant_queue.html', tenant=tenant, rows=rows, platform_admin=True, members=[], free_extens=[])
    out_edit = render_template('admin/tenant_queue.html', tenant=tenant, rows=rows, edit=edit, platform_admin=True, members=members, free_extens=free_extens, new=False)
    out_new  = render_template('admin/tenant_queue.html', tenant=tenant, rows=rows, edit=edit, platform_admin=True, new=True, members=[], free_extens=[])
print('list-view: row-edit-link /queue/edit/ =', chk('/queue/edit/' in out_list), '| list-delete /queue/delete/ =', chk('/queue/delete/' in out_list), '| member-add absent =', chk('/member/add' not in out_list))
print('edit-view: meta-form /queue/edit/ =', chk('/queue/edit/' in out_edit), '| bug1 list-delete /queue/delete/ ABSENT =', chk('/queue/delete/' not in out_edit), '| members /member/ present =', chk('/member/' in out_edit), '| add-form /member/add present =', chk('/member/add' in out_edit))
print('new-view:  meta-form /queue/new =', chk('/queue/new' in out_new), '| list-delete /queue/delete/ ABSENT =', chk('/queue/delete/' not in out_new), '| members /member/ ABSENT =', chk('/member/' not in out_new))
print('RENDER_TEST_DONE')
