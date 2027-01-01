# -*- coding: utf-8 -*-
"""Проверка вкладки «Журнал» компании (/tenant/<tid>/calls): фильтры по датам
и номеру + пагинация (host, живая БД). Служебный."""
import os, sys, pymysql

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
OUT = r'C:\workspace\saas_call_center\var\chk_calls_out.txt'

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


def view(path, method='GET', data=None, user_id=PLATFORM_USER, qs=None):
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_id'] = user_id
        s['_user_id'] = user_id
    return client.open(path, method=method, data=data or {}, query_string=qs)


def check(label, cond, detail=''):
    if cond:
        log('OK   ' + label)
    else:
        log('FAIL ' + label + (' :: ' + str(detail) if detail else ''))
        fails.append(label)


def main():
    # компания, существующая в tenants и с наибольшим числом звонков
    rows = db('SELECT c.tenant_id, COUNT(*) c FROM calls c JOIN tenants t '
              'ON t.id=c.tenant_id GROUP BY c.tenant_id ORDER BY c DESC LIMIT 1')
    if not rows:
        log('SKIP: таблица calls пуста'); return
    tid, total_all = rows[0]
    log('tenant=%s calls=%s' % (tid, total_all))

    r = view('/tenant/%s/calls' % tid)
    html = r.get_data(as_text=True)
    check('GET /tenant/<tid>/calls -> 200', r.status_code == 200, r.status_code)
    check('форма фильтра на странице (fromdt/todt/number)',
          'name="fromdt"' in html and 'name="todt"' in html and 'name="number"' in html, html[:200])
    check('счётчик «Всего записей»', ('Всего записей: %s' % total_all) in html, 'total_all=%s' % total_all)

    # фильтр по номеру: берём реальный caller из calls
    num = db("SELECT caller FROM calls WHERE tenant_id=%(t)s AND caller IS NOT NULL "
             "AND caller != '' LIMIT 1", {'t': tid})
    if num:
        n = num[0][0]
        r2 = view('/tenant/%s/calls' % tid, qs={'number': n})
        h2 = r2.get_data(as_text=True)
        check('фильтр по номеру -> 200 и номер в таблице',
              r2.status_code == 200 and ('>%s<' % n) in h2, (r2.status_code, h2[:200]))
        cnt = db('SELECT COUNT(*) FROM calls WHERE tenant_id=%(t)s AND (caller LIKE %(n)s OR callee LIKE %(n)s)',
                 {'t': tid, 'n': '%' + n + '%'})[0][0]
        check('фильтр по номеру: total совпадает с SQL', ('Всего записей: %s' % cnt) in h2, cnt)
    else:
        log('SKIP: нет caller для фильтра по номеру')

    # фильтр по датам: узкое окно вокруг min/max call_start
    dr = db('SELECT MIN(call_start), MAX(call_start) FROM calls WHERE tenant_id=%(t)s', {'t': tid})[0]
    if dr and dr[0]:
        dmin = dr[0].strftime('%Y-%m-%d')
        r3 = view('/tenant/%s/calls' % tid, qs={'fromdt': dmin, 'todt': dmin})
        h3 = r3.get_data(as_text=True)
        cnt3 = db('SELECT COUNT(*) FROM calls WHERE tenant_id=%(t)s AND call_start >= %(a)s '
                  'AND call_start < DATE_ADD(%(a)s, INTERVAL 1 DAY)',
                  {'t': tid, 'a': dr[0].date()})[0][0]
        check('фильтр по датам -> 200, total совпадает с SQL',
              r3.status_code == 200 and ('Всего записей: %s' % cnt3) in h3, (r3.status_code, cnt3, h3[:200]))
    else:
        log('SKIP: нет call_start')

    # пагинация: если строк > 50 — страница 2 существует и отличается
    if total_all > 50:
        r4 = view('/tenant/%s/calls' % tid, qs={'page': 2})
        h4 = r4.get_data(as_text=True)
        check('page=2 -> 200, «страница 2 из»', r4.status_code == 200 and 'страница 2 из' in h4, r4.status_code)
        first_p1 = db('SELECT id FROM calls WHERE tenant_id=%(t)s ORDER BY call_start DESC LIMIT 1', {'t': tid})
        first_p2 = db('SELECT id FROM calls WHERE tenant_id=%(t)s ORDER BY call_start DESC LIMIT 1 OFFSET 50', {'t': tid})
        check('page=2 отдаёт другие строки (offset 50)',
              first_p1 and first_p2 and ('>%s<' % first_p2[0][0]) in h4 and ('>%s<' % first_p1[0][0]) not in h4,
              (first_p1, first_p2))
    else:
        log('SKIP: строк <= 50, пагинация не видна')

    # невалидные параметры не роняют страницу
    r5 = view('/tenant/%s/calls' % tid, qs={'page': 'abc', 'fromdt': 'xx', 'number': 'z'})
    check('невалидные page/fromdt -> 200 (fallback)', r5.status_code == 200, r5.status_code)

    log('\nRESULT: ' + ('ALL OK' if not fails else 'FAIL ' + str(fails)))


main()

