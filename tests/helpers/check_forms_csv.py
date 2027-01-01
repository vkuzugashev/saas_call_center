# -*- coding: utf-8 -*-
"""Проверка форм тенанта: CSV-кнопки на вкладке «Пользователи» панели,
кнопка «К компании» внизу консольной формы «Контакты» (вместо верхней
ссылки «к панели компании»). Служебный."""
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

OUT = r'C:\workspace\saas_call_center\var\chk_forms_out.txt'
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


def get(path, user_id='1'):
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_id'] = user_id
        s['_user_id'] = user_id
    return client.get(path)


def main():
    import pymysql
    c = pymysql.connect(host=os.environ['DB_HOST'], port=int(os.environ['DB_PORT']),
                        user=os.environ['DB_USER'], password=os.environ['DB_PWD'],
                        database=os.environ['DB_NAME'], charset='utf8mb4')
    cur = c.cursor()
    cur.execute("SELECT id FROM tenants LIMIT 1")
    row = cur.fetchone()
    c.close()
    if not row:
        log('SKIP: нет компаний'); return
    tid = row[0]
    log('tenant=%s' % tid)

    # 1. вкладка «Пользователи» панели: CSV-кнопки
    r = get('/tenant/%s/users' % tid)
    h = r.get_data(as_text=True)
    check('panel users GET -> 200', r.status_code == 200, r.status_code)
    check('panel users: кнопка «Загрузить CSV» -> /tenant/<tid>/users/upload_csv',
          'href="/tenant/%s/users/upload_csv"' % tid in h, [l for l in h.splitlines() if 'CSV' in l][:3])
    check('panel users: кнопка «Выгрузить CSV» -> /tenant/<tid>/users/export_csv',
          'href="/tenant/%s/users/export_csv"' % tid in h, '')

    # маршруты живые
    r_up = get('/tenant/%s/users/upload_csv' % tid)
    check('GET /tenant/<tid>/users/upload_csv -> 200 (форма загрузки)',
          r_up.status_code == 200, r_up.status_code)
    r_ex = get('/tenant/%s/users/export_csv' % tid)
    check('GET /tenant/<tid>/users/export_csv -> 200 CSV',
          r_ex.status_code == 200 and 'csv' in (r_ex.headers.get('Content-Type') or ''), 
          (r_ex.status_code, r_ex.headers.get('Content-Type')))

    # 2. консольная форма «Контакты» в зеркале панели: верхняя ссылка убрана,
    #    внизу «К компании»
    r2 = get('/tenant/%s/contacts' % tid)
    h2 = r2.get_data(as_text=True)
    check('mirror contacts GET -> 200', r2.status_code == 200, r2.status_code)
    check('mirror contacts: верхней ссылки «к панели компании (контакты)» НЕТ',
          'к панели компании (контакты)' not in h2, '')
    check('mirror contacts: внизу кнопка «К компании» -> /tenant/<tid>',
          'href="/tenant/%s"' % tid in h2 and 'к компании' in h2,
          [l for l in h2.splitlines() if 'к компании' in l][:2])

    # 3. регресс: обычный тенант-админ в консоли кнопки «К компании» не видит
    c = pymysql.connect(host=os.environ['DB_HOST'], port=int(os.environ['DB_PORT']),
                        user=os.environ['DB_USER'], password=os.environ['DB_PWD'],
                        database=os.environ['DB_NAME'], charset='utf8mb4')
    cur = c.cursor()
    cur.execute("SELECT id, tenant_id FROM users WHERE tenant_id IS NOT NULL AND is_admin=1 LIMIT 1")
    row = cur.fetchone()
    c.close()
    if row:
        r3 = get('/contacts', user_id=str(row[0]))
        h3 = r3.get_data(as_text=True)
        check('tenant console contacts: кнопки «К компании» НЕТ',
              r3.status_code == 200 and 'к компании' not in h3, (r3.status_code,))

    log('\nRESULT: ' + ('ALL OK' if not fails else 'FAIL ' + str(fails)))


main()

