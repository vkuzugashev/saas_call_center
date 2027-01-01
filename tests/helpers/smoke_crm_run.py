"""Функциональный smoke CRM-фичи (запуск ВНУТРИ scc-app, /app). Пишет лог сам в
/tmp/smoke_crm_result.txt (не зависит от stdout/redirect). Проверки: admin_crm
GET/POST add+delete; settings_crm GET + POST bitrix24(compose->webhook.url) +
POST amoCRM(cfg перезаписан, url не тронут) + off(строка удалена) + изоляция
tenant; зеркало /tenant/<tid>/crm endpoint+GET200+POST302; негативы.
"""
import json
import os
import sys
import traceback

os.environ.setdefault('DB_DRIVER', 'mysql')
os.environ.setdefault('DB_HOST', 'mariadb')
os.environ.setdefault('DB_PORT', '3306')
os.environ.setdefault('DB_USER', 'scc')
os.environ.setdefault('DB_PWD', 'zmaWu419oJrESjqFGUc2dDsi')
os.environ.setdefault('DB_NAME', 'call_center')

sys.path.insert(0, '/app')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'services', 'app'))

from flask import session as flask_session  # noqa: E402
from app import app  # noqa: E402
from models.model import get_db  # noqa: E402

PLATFORM_USER = '1'
TENANT_ADMIN = '10073'
OTHER_ADMIN = '10071'
TID = 'acme-test'
OTHER = 'smoke-q'
OUT = os.environ.get('SMOKE_OUT', r'C:\workspace\saas_call_center\var\smoke_crm_result.txt')

NONADMIN = '10003'

fails = []
logf = open(OUT, 'w', encoding='utf-8')


def log(msg):
    print(msg, flush=True)
    logf.write(msg + '\n')
    logf.flush()


def db(sql, params=None):
    import pymysql
    c = pymysql.connect(host=os.environ['DB_HOST'], port=int(os.environ['DB_PORT']),
                        user=os.environ['DB_USER'], password=os.environ['DB_PWD'],
                        database=os.environ['DB_NAME'], charset='utf8mb4')
    cur = c.cursor()
    cur.execute(sql, params or None)
    rows = cur.fetchall()
    c.close()
    return rows


def call_view(view, path, method='GET', data=None, user_id=PLATFORM_USER, query_string=None):
    try:
        with app.test_request_context(path, method=method, data=data or {},
                                      query_string=query_string):
            flask_session['user_id'] = user_id
            flask_session['_user_id'] = user_id
            from flask_login import current_user
            log('call_view ' + view.__name__ + ' user=' + user_id
                + ' auth=' + str(getattr(current_user, 'is_authenticated', False))
                + ' username=' + str(getattr(current_user, 'username', None))
                + ' tid=' + str(getattr(current_user, 'tenant_id', None))
                + ' is_admin=' + str(getattr(current_user, 'is_admin', None)))
            resp = view()
        if hasattr(resp, 'status_code'):
            loc = getattr(resp, 'location', '')
            return 'RESP', f'{resp.status_code} {loc}'
        return 'OK', resp
    except Exception as e:
        return 'EXC', repr(e)


def check(label, cond, detail=''):
    if cond:
        log('OK   ' + label)
    else:
        log('FAIL ' + label + (' :: ' + str(detail) if detail else ''))
        fails.append(label)


def main():
    global NONADMIN
    rows = db("SELECT id FROM users WHERE is_admin=0 LIMIT 1")
    if rows:
        NONADMIN = str(rows[0][0])
    # A. platform_admin GET /admin/crm
    code, out = call_view(app.view_functions['admin_bp.admin_crm'], '/admin/crm', 'GET')
    check('admin_crm GET render', code == 'OK' and 'каталог CRM' in out, out[:120])

    # B. POST add + delete
    code, out = call_view(app.view_functions['admin_bp.admin_crm'], '/admin/crm', 'POST',
                          {'action': 'add', 'crm_type': 'smoketest', 'label': 'SmokeTest',
                           'variables': '[{"name":"x","label":"X","type":"text","secret":0}]'})
    check('admin_crm POST add -> redirect', code in ('OK', 'RESP'), out)
    rows = db("SELECT id, crm_type, label FROM crm_defs WHERE crm_type='smoketest'")
    check('admin_crm add -> crm_defs row', len(rows) == 1 and rows[0][1] == 'smoketest', rows)
    new_id = rows[0][0] if rows else None
    if new_id:
        call_view(app.view_functions['admin_bp.admin_crm'], '/admin/crm', 'POST',
                  {'action': 'delete', 'id': str(new_id)})
        rows2 = db("SELECT crm_type FROM crm_defs WHERE crm_type='smoketest'")
        check('admin_crm delete -> crm_defs row gone', len(rows2) == 0, rows2)
        aud = db("SELECT action FROM admin_audit WHERE action LIKE 'crm:def:%%' ORDER BY id DESC LIMIT 5")
        check('admin_crm audit crm:def:*', len(aud) >= 2, [a[0] for a in aud])

    # C. tenant_admin GET /settings/crm
    code, out = call_view(app.view_functions['settings_bp.settings_crm'], '/settings/crm', 'GET',
                          user_id=TENANT_ADMIN, query_string='tid=' + TID)
    check('settings_crm GET render tenant', code == 'OK' and 'Bitrix24' in out and 'amoCRM' in out, out[:120])

    # D. POST bitrix24 + compose -> tenant_crm + webhook.url собран
    call_view(app.view_functions['settings_bp.settings_crm'], '/settings/crm', 'POST',
              {'tid': TID, 'crm_type': 'bitrix24', 'domain': 'b24-acme.bitrix24.ru',
               'user_id': '7', 'webhook_code': 'secretcode', 'compose_url': '1'},
              user_id=TENANT_ADMIN)
    r = db("SELECT crm_type, cfg FROM tenant_crm WHERE tenant_id=%s", (TID,))
    check('settings_crm POST bitrix24 -> tenant_crm row', len(r) == 1 and r[0][0] == 'bitrix24', r)
    cfg = json.loads(r[0][1]) if isinstance(r[0][1], str) else (r[0][1] or {})
    check('settings_crm cfg whitelist (domain/user_id/webhook_code)',
          cfg == {'domain': 'b24-acme.bitrix24.ru', 'user_id': '7', 'webhook_code': 'secretcode'}, cfg)
    w = db("SELECT url FROM tenant_webhook WHERE tenant_id=%s", (TID,))
    check('settings_crm compose -> tenant_webhook.url собран',
          len(w) == 1 and w[0][0] == 'https://b24-acme.bitrix24.ru/rest/7/secretcode/', w)

    # E. POST amoCRM -> cfg перезаписан, webhook.url не тронут
    call_view(app.view_functions['settings_bp.settings_crm'], '/settings/crm', 'POST',
              {'tid': TID, 'crm_type': 'amoCRM', 'subdomain': 'acme', 'client_id': 'cid1',
               'client_secret': 'cs1', 'redirect_uri': 'https://x'}, user_id=TENANT_ADMIN)
    r = db("SELECT crm_type, cfg FROM tenant_crm WHERE tenant_id=%s", (TID,))
    check('settings_crm POST amoCRM -> crm_type перезаписан', len(r) == 1 and r[0][0] == 'amoCRM', r)
    cfg = json.loads(r[0][1]) if isinstance(r[0][1], str) else (r[0][1] or {})
    check('settings_crm cfg amoCRM (subdomain/client_id/client_secret/redirect_uri)',
          cfg == {'subdomain': 'acme', 'client_id': 'cid1', 'client_secret': 'cs1', 'redirect_uri': 'https://x'}, cfg)
    w2 = db("SELECT url FROM tenant_webhook WHERE tenant_id=%s", (TID,))
    check('settings_crm amoCRM -> webhook.url не тронут',
          len(w2) == 1 and w2[0][0] == 'https://b24-acme.bitrix24.ru/rest/7/secretcode/', w2)
# F. POST off -> строка tenant_crm удалена
    call_view(app.view_functions['settings_bp.settings_crm'], '/settings/crm', 'POST',
              {'tid': TID, 'crm_type': ''}, user_id=TENANT_ADMIN)
    r = db("SELECT COUNT(*) FROM tenant_crm WHERE tenant_id=%s", (TID,))
    check('settings_crm POST off -> tenant_crm row deleted', r[0][0] == 0, r)

    # G. изоляция tenant (smoke-q)
    code, out = call_view(app.view_functions['settings_bp.settings_crm'], '/settings/crm', 'GET',
                          user_id=OTHER_ADMIN, query_string='tid=' + OTHER)
    check('settings_crm GET smoke-q (каталог виден)', code == 'OK' and 'Bitrix24' in out)
    call_view(app.view_functions['settings_bp.settings_crm'], '/settings/crm', 'POST',
              {'tid': OTHER, 'crm_type': 'bitrix24', 'domain': 'q.bitrix24.ru',
               'user_id': '2', 'webhook_code': 'qcode', 'compose_url': '1'}, user_id=OTHER_ADMIN)
    r_other = db("SELECT tenant_id, crm_type FROM tenant_crm WHERE tenant_id=%s", (OTHER,))
    r_acme = db("SELECT COUNT(*) FROM tenant_crm WHERE tenant_id=%s", (TID,))
    check('settings_crm изоляция: строка только у smoke-q, acme-test пуст',
          len(r_other) == 1 and r_other[0][1] == 'bitrix24' and r_acme[0][0] == 0, (r_other, r_acme))

    # H. зеркало /tenant/<tid>/crm
    eps = [e for e in app.url_map.iter_rules() if e.endpoint == 'admin_tenant_crm']
    check('mirror endpoint admin_tenant_crm зарегистрирован', len(eps) == 1, [str(e) for e in eps])
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_id'] = PLATFORM_USER
        s['_user_id'] = PLATFORM_USER
    r = client.get('/tenant/' + TID + '/crm', follow_redirects=False)
    check('mirror GET /tenant/<tid>/crm -> 200 (platform admin)', r.status_code == 200, r.status_code)
    r2 = client.post('/tenant/' + TID + '/crm',
                     data={'crm_type': 'bitrix24', 'domain': 'mirror.bitrix24.ru', 'user_id': '9',
                           'webhook_code': 'mcode', 'compose_url': '1'}, follow_redirects=False)
    check('mirror POST /tenant/<tid>/crm -> 302', r2.status_code in (302, 303), r2.status_code)
    rm = db("SELECT crm_type, cfg FROM tenant_crm WHERE tenant_id=%s", (TID,))
    check('mirror POST -> tenant_crm upsert (scope из path tid)', len(rm) == 1 and rm[0][0] == 'bitrix24', rm)

    # негативы
    code, out = call_view(app.view_functions['admin_bp.admin_crm'], '/admin/crm', 'GET',
                          user_id=TENANT_ADMIN)
    check('admin_crm GET tenant-admin -> не рендер каталога (platform_admin_required)',
          'каталог CRM' not in str(out), out[:80])
    code, out = call_view(app.view_functions['settings_bp.settings_crm'], '/settings/crm', 'GET',
                          user_id=NONADMIN)
    check('settings_crm GET не-админ -> не рендер', 'CRM — интеграция' not in str(out))

    # почистить тестовые строки
    db("DELETE FROM tenant_crm WHERE tenant_id=%s", (OTHER,))
    db("DELETE FROM tenant_crm WHERE tenant_id=%s", (TID,))
    db("DELETE FROM tenant_webhook WHERE tenant_id=%s AND url LIKE 'mirror%%'", (TID,))
    db("DELETE FROM tenant_webhook WHERE tenant_id=%s AND url LIKE 'b24-acme%%'", (TID,))
    db("DELETE FROM crm_defs WHERE crm_type=%s", ('smoketest',))

    log('\nRESULT: ' + ('ALL OK' if not fails else 'FAIL ' + str(fails)))
    return 1 if fails else 0


try:
    sys.exit(main())
except Exception:
    log('TOP-LEVEL EXC:\n' + traceback.format_exc())
    sys.exit(2)

