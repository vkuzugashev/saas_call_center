# -*- coding: utf-8 -*-
"""Проверка главной страницы: кнопка «Открыть» (софтфон оператора) скрыта у
platform_admin и видна пользователю тенанта. Служебный."""
import os, sys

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

from app import app

OUT = r'C:\workspace\saas_call_center\var\chk_index_out.txt'
fails = []
logf = open(OUT, 'w', encoding='utf-8')


def log(m):
    print(m, flush=True)
    logf.write(m + '\n')
    logf.flush()


def check(label, cond, detail=''):
    if cond:
        log('OK   ' + label)
    else:
        log('FAIL ' + label + (' :: ' + str(detail) if detail else ''))
        fails.append(label)


def get(user_id):
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_id'] = user_id
        s['_user_id'] = user_id
    return client.get('/')


def main():
    r = get('1')  # platform admin (username=admin)
    h = r.get_data(as_text=True)
    check('platform_admin GET / -> 200', r.status_code == 200, r.status_code)
    check('platform_admin: кнопки «Открыть» НЕТ', 'callModal' not in h and '>Открыть<' not in h, h[:300])

    # пользователь тенанта (админ компании)
    import pymysql
    c = pymysql.connect(host=os.environ['DB_HOST'], port=int(os.environ['DB_PORT']),
                        user=os.environ['DB_USER'], password=os.environ['DB_PWD'],
                        database=os.environ['DB_NAME'], charset='utf8mb4')
    cur = c.cursor()
    cur.execute("SELECT id, username, tenant_id, is_admin FROM users WHERE tenant_id IS NOT NULL AND is_admin=1 LIMIT 1")
    row = cur.fetchone()
    c.close()
    if not row:
        log('SKIP: нет тенант-админа'); return
    log('tenant user row: %r' % (row,))
    tid_user = str(row[0])
    r2 = get(tid_user)
    h2 = r2.get_data(as_text=True)
    check('tenant GET / -> 200', r2.status_code == 200, r2.status_code)
    check('tenant: кнопка «Открыть» и модалка на месте',
          'callModal' in h2 and 'Открыть' in h2, h2[:300])
    i = h2.find('container-fluid')
    log('content snippet: %r' % h2[max(i - 200, 0):i + 100])
    j = h2.find('</nav>')
    log('after nav: %r' % h2[j:j + 700])

    log('\nRESULT: ' + ('ALL OK' if not fails else 'FAIL ' + str(fails)))


main()

