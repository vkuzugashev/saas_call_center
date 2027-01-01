# -*- coding: utf-8 -*-
"""Проверка трёх фиксов CRM (host, живая БД): mirror/console POST 302 Location,
секретный value в crm.html, отсутствие вкладки/маршрута Webhook."""
import os, sys, pymysql, jinja2, flask

os.environ.setdefault('DB_DRIVER', 'mysql')
os.environ.setdefault('DB_HOST', '127.0.0.1')
os.environ.setdefault('DB_PORT', '3306')
os.environ.setdefault('DB_USER', 'scc')
os.environ.setdefault('DB_PWD', 'zmaWu419oJrESjqFGUc2dDsi')
os.environ.setdefault('DB_NAME', 'call_center')
os.environ.setdefault('PLATFORM_ADMIN_EMAILS', 'admin')
os.environ.setdefault('PLATFORM_ADMIN_ALL_TENANTS', '1')
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'services', 'app'))

from flask import session as flask_session
from app import app

PLATFORM_USER = '1'
TENANT_ADMIN = '10073'
TID = 'acme-test'
OUT = r'C:\workspace\saas_call_center\var\vrf3_out.txt'

fails = []
logf = open(OUT, 'w', encoding='utf-8')


def log(m):
    print(m, flush=True)
    logf.write(m + '\n')
    logf.flush()


def db(sql, params=None):
    c = pymysql.connect(host=os.environ['DB_HOST'], port=int(os.environ['DB_PORT']),
                        user=os.environ['DB_USER'], password=os.environ['DB_PWD'],
                        database=os.environ['DB_NAME'], charset='utf8mb4')
    cur = c.cursor()
    cur.execute(sql, params or None)
    rows = cur.fetchall()
    c.close()
    return rows


def view(path, method='GET', data=None, user_id=PLATFORM_USER, qs=None, follow=False):
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_id'] = user_id
        s['_user_id'] = user_id
    return client.open(path, method=method, data=data or {}, query_string=qs, follow_redirects=follow)


def check(label, cond, detail=''):
    if cond:
        log('OK   ' + label)
    else:
        log('FAIL ' + label + (' :: ' + str(detail) if detail else ''))
        fails.append(label)


def main():
    r = view('/tenant/' + TID + '/crm', 'POST',
             data={'crm_type': 'bitrix24', 'domain': 'mirror.bitrix24.ru', 'user_id': '9',
                   'webhook_code': 'mcode', 'compose_url': '1'}, user_id=PLATFORM_USER)
    check('mirror POST /tenant/<tid>/crm -> 302', r.status_code in (302, 303), r.status_code)
    loc = r.headers.get('Location', '')
    check('mirror POST Location endswith /tenant/acme-test/crm', loc.rstrip('/').endswith('/tenant/acme-test/crm'), loc)

    r2 = view('/settings/crm', 'POST',
              data={'tid': TID, 'crm_type': 'bitrix24', 'domain': 'console.bitrix24.ru', 'user_id': '3',
                    'webhook_code': 'ccode', 'compose_url': '1'}, user_id=TENANT_ADMIN, qs='tid=' + TID)
    check('console POST /settings/crm?tid= -> 302', r2.status_code in (302, 303), r2.status_code)
    loc2 = r2.headers.get('Location', '')
    check('console POST Location endswith /settings/crm?tid=acme-test',
          loc2.rstrip('/').endswith('/settings/crm?tid=acme-test'), loc2)

    r2b = view('/settings/crm', 'POST',
               data={'crm_type': 'bitrix24', 'domain': 't-only.bitrix24.ru', 'user_id': '4',
                     'webhook_code': 'tcode', 'compose_url': '1'}, user_id=TENANT_ADMIN)
    loc2b = r2b.headers.get('Location', '')
    check('tenant POST /settings/crm -> 302 Location endswith /settings/crm',
          loc2b.rstrip('/').endswith('/settings/crm'), loc2b)

    r3 = view('/tenant/' + TID + '/crm', 'GET', user_id=PLATFORM_USER)
    html = r3.get_data(as_text=True)
    check('mirror GET /tenant/<tid>/crm -> 200', r3.status_code == 200, r3.status_code)
    check('mirror GET: webhook_code value в разметке (секрет виден после toggle)',
          'value="mcode"' in html or 'value="ccode"' in html or 'value="tcode"' in html, html[:300])
    check('mirror GET: JS toggle .crm-toggle на месте',
          'crm-toggle' in html and 'previousElementSibling' in html)
    check('mirror GET: кнопка «к настройкам» ведёт на /tenant/<tid> (панель)',
          ('/tenant/' + TID + '"') in html and 'href="/tenant/' + TID + '"' in html, html[:600])

    # консольная страница: кнопка «к настройкам» остаётся консольной /settings?tid=
    r3c = view('/settings/crm', 'GET', user_id=TENANT_ADMIN, qs='tid=' + TID)
    html3c = r3c.get_data(as_text=True)
    import re
    m_console = re.search(r'href="([^"]*)"[^>]*>[^<]*к настройкам', html3c)
    check('console GET: кнопка «к настройкам» ведёт на /settings (не панель)',
          bool(m_console) and m_console.group(1).startswith('/settings') and '/tenant/' not in m_console.group(1),
          html3c[:400])

    # форма crm.html: action должен совпадать с текущим контекстом (не зеркало на консоли)
    rcon = view('/settings/crm', 'GET', user_id=PLATFORM_USER, qs='tid=' + TID)
    html_con = rcon.get_data(as_text=True)
    mfa_con = re.search(r'<form[^>]*action="([^"]*)"', html_con)
    check('console GET: форма crm.html action=/settings/crm (не зеркало /tenant/)',
          bool(mfa_con) and mfa_con.group(1).startswith('/settings/crm') and '/tenant/' not in mfa_con.group(1),
          mfa_con.group(1) if mfa_con else html_con[:200])
    rmir = view('/tenant/' + TID + '/crm', 'GET', user_id=PLATFORM_USER)
    html_mir = rmir.get_data(as_text=True)
    mfa_mir = re.search(r'<form[^>]*action="([^"]*)"', html_mir)
    check('mirror GET: форма crm.html action=/tenant/<tid>/crm (не консоль)',
          bool(mfa_mir) and mfa_mir.group(1) == '/tenant/' + TID + '/crm',
          mfa_mir.group(1) if mfa_mir else html_mir[:200])
    # platform admin БЕЗ scope: /settings/crm без ?tid= -> 200 со страницей
    # «каталог CRM» (тот же контент, что /crm; не редирект на /tenants, не цикл)
    rno = view('/settings/crm', 'GET', user_id=PLATFORM_USER)
    html_no = rno.get_data(as_text=True)
    check('platform-admin GET /settings/crm без tid -> 200 (каталог CRM, не редирект на /tenants)',
          rno.status_code == 200 and 'каталог CRM' in html_no,
          'status=%s body[:200]=%s' % (rno.status_code, html_no[:200]))
    # на странице без scope (/stats) nav «CRM-каталог» -> /settings/crm (голый, как просил юзер),
    # НЕ /tenants и НЕ /crm
    rstats = view('/stats', 'GET', user_id=PLATFORM_USER)
    html_stats = rstats.get_data(as_text=True)
    nav_stats = html_stats[html_stats.find('CRM-каталог') - 180:html_stats.find('CRM-каталог') + 40] if 'CRM-каталог' in html_stats else 'NO-NAV'
    check('no-scope page nav «CRM-каталог» -> /settings/crm (голый; не /tenants, не /crm)',
          'href="/settings/crm"' in nav_stats and '/tenants' not in nav_stats and 'href="/crm"' not in nav_stats,
          nav_stats)
    # nav «Статистика» -> канон /stats (не /tenants/stats)
    mstat = re.search(r'href="([^"]*)"[^>]*>\s*Статистика', html_stats)
    check('nav «Статистика» -> /stats (не /tenants/stats)',
          bool(mstat) and mstat.group(1) == '/stats',
          mstat.group(1) if mstat else 'NO-NAV-STATS')
    # nav «CRM-каталог» у platform_admin: ссылка ВСЕГДА голый консольный /settings/crm
    # (без ?tid=, без зеркала /tenant/<tid>/crm, без /crm) — и на консоли, и на панели
    rnav = view('/settings/crm', 'GET', user_id=PLATFORM_USER, qs='tid=' + TID)
    html_nav = rnav.get_data(as_text=True)
    nav_con = html_nav[html_nav.find('CRM-каталог') - 180:html_nav.find('CRM-каталог') + 40] if 'CRM-каталог' in html_nav else 'NO-NAV'
    check('platform-admin nav «CRM-каталог» на консоли -> ровно /settings/crm (без ?tid=, не /crm, не /tenant/)',
          'href="/settings/crm"' in nav_con and 'href="/crm"' not in nav_con and '/tenant/' not in nav_con,
          nav_con)
    # nav на странице панели /tenant/<tid>/crm -> тоже ровно /settings/crm (НЕ зеркало)
    rnav2 = view('/tenant/' + TID + '/crm', 'GET', user_id=PLATFORM_USER)
    html_nav2 = rnav2.get_data(as_text=True)
    nav_mir = html_nav2[html_nav2.find('CRM-каталог') - 180:html_nav2.find('CRM-каталог') + 40] if 'CRM-каталог' in html_nav2 else 'NO-NAV'
    check('platform-admin nav «CRM-каталог» на панели -> ровно /settings/crm (НЕ /tenant/<tid>/crm)',
          'href="/settings/crm"' in nav_mir and '/tenant/' not in nav_mir and 'href="/crm"' not in nav_mir,
          nav_mir)
    # админ компании: пункт «CRM» в «Конфигурации» -> /settings/crm (без регресса)
    rnav3 = view('/settings/crm', 'GET', user_id=TENANT_ADMIN)
    html_nav3 = rnav3.get_data(as_text=True)
    check('tenant-admin nav «CRM» -> /settings/crm', '/settings/crm' in html_nav3 and 'CRM' in html_nav3, html_nav3[:200])

    r4 = view('/tenant/' + TID, 'GET', user_id=PLATFORM_USER)
    html4 = r4.get_data(as_text=True)
    check('tenant page GET -> 200', r4.status_code == 200, r4.status_code)
    check('tenant page: вкладки «Webhook» нет',
          'admin_tenant_webhook' not in html4 and '>Webhook<' not in html4)
    check('tenant page: вкладка CRM есть (ссылка /tenant/<tid>/crm)',
          ('/tenant/' + TID + '/crm') in html4, html4[:400])
    eps = [e for e in app.url_map.iter_rules() if e.endpoint == 'admin_tenant_webhook']
    check('маршрут admin_tenant_webhook удалён', len(eps) == 0, [str(e) for e in eps])

    tpl = os.path.join(ROOT, 'services', 'app', 'templates', 'settings', 'crm.html')
    crm_html = open(tpl, encoding='utf-8').read()
    check('crm.html: value у секретного input',
          'value="{{ cfg.get(v.name) or \'\' }}"' in crm_html)

    db("DELETE FROM tenant_crm WHERE tenant_id=%s", (TID,))
    db("DELETE FROM tenant_webhook WHERE tenant_id=%s AND url LIKE %s", (TID, 'mirror%'))
    db("DELETE FROM tenant_webhook WHERE tenant_id=%s AND url LIKE %s", (TID, 'console%'))
    db("DELETE FROM tenant_webhook WHERE tenant_id=%s AND url LIKE %s", (TID, 't-only%'))

    log('\nRESULT: ' + ('ALL OK' if not fails else 'FAIL ' + str(fails)))
    return 1 if fails else 0


try:
    sys.exit(main())
except Exception:
    import traceback
    log('TOP-LEVEL EXC:\n' + traceback.format_exc())
    sys.exit(2)
