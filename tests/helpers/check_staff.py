# -*- coding: utf-8 -*-
"""Проверка связки «Сотрудники» (users + tenant_extensions, вариант A).

Проверяет: миграция user_id применена; /tenant/<tid>/staff -> 200 и merge
виден; POST edit_exten пишет user_id; бэкфилл связал пары по ФИО; таб
«Пользователи»+«Номера» заменён на «Сотрудники». Служебный.
"""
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

OUT = r'C:\workspace\saas_call_center\var\chk_staff_out2.txt'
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


def post(path, data, user_id='1'):
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_id'] = user_id
        s['_user_id'] = user_id
    return client.post(path, data=data)


def main():
    import pymysql
    c = pymysql.connect(host=os.environ['DB_HOST'], port=int(os.environ['DB_PORT']),
                        user=os.environ['DB_USER'], password=os.environ['DB_PWD'],
                        database=os.environ['DB_NAME'], charset='utf8mb4')
    cur = c.cursor()
    cur.execute("SELECT id FROM tenants LIMIT 1")
    row = cur.fetchone()
    if not row:
        log('SKIP: нет компаний'); return
    tid = row[0]
    log('tenant=%s' % tid)

    # 1. миграция: колонка user_id есть
    cur.execute("SHOW COLUMNS FROM tenant_extensions LIKE 'user_id'")
    check('миграция: tenant_extensions.user_id существует', cur.fetchone() is not None)

    # 2. /tenant/<tid>/staff -> 200
    r = get('/tenant/%s/staff' % tid)
    h = r.get_data(as_text=True)
    check('GET /tenant/<tid>/staff -> 200', r.status_code == 200, r.status_code)
    check('staff: заголовок «сотрудники»', 'сотрудники' in h.lower(), '')

    # 3. merge виден: связываем тестовую пару через POST edit_exten
    cur.execute("SELECT id, fio FROM users WHERE tenant_id=%s AND fio IS NOT NULL "
                "AND fio != '' ORDER BY id LIMIT 1", (tid,))
    urow = cur.fetchone()
    cur.execute("SELECT exten FROM tenant_extensions WHERE tenant_id=%s "
                "AND user_id IS NULL ORDER BY exten LIMIT 1", (tid,))
    erow = cur.fetchone()
    if urow and erow:
        uid, ufio = urow
        exten = erow[0]
        cur.execute("SELECT fio FROM tenant_extensions WHERE tenant_id=%s AND exten=%s",
                    (tid, exten))
        old_fio = (cur.fetchone() or [''])[0]
        rv = post('/tenant/%s/exten/edit/%s' % (tid, exten),
                  {'fio': old_fio or ufio, 'department': 'test', 'username': '',
                   'password': '', 'user_id': str(uid)})
        cur.execute("SELECT user_id FROM tenant_extensions WHERE tenant_id=%s AND exten=%s",
                    (tid, exten))
        got = cur.fetchone()
        check('POST edit_exten пишет user_id', got and got[0] == uid, got)
        c.commit()
        # снимаем связку, чтобы не менять данные навсегда
        cur.execute("UPDATE tenant_extensions SET user_id=NULL WHERE tenant_id=%s AND exten=%s",
                    (tid, exten))
        c.commit()
    else:
        log('SKIP: нет пары user/exten для проверки POST')

    # 4. бэкфилл: есть связанные строки (после запуска backfill_staff_link.py)
    cur.execute("SELECT COUNT(*) FROM tenant_extensions WHERE user_id IS NOT NULL")
    n_linked = cur.fetchone()[0]
    log('связанных номеров: %d' % n_linked)
    check('бэкфилл: есть связанные пары (user_id IS NOT NULL)', n_linked > 0, n_linked)

    # 5. таб заменён
    r2 = get('/tenant/%s' % tid)
    h2 = r2.get_data(as_text=True)
    check('tenant.html: таб «Сотрудники» есть', 'Сотрудники' in h2, '')
    check('tenant.html: табы «Пользователи» и «Номера» убраны',
          '>Пользователи</a>' not in h2 and '>Номера</a>' not in h2, '')

    # 6. старые маршруты живы
    r3 = get('/tenant/%s/users' % tid)
    r4 = get('/tenant/%s/exten' % tid)
    check('старый /users жив -> 200', r3.status_code == 200, r3.status_code)
    check('старый /exten жив -> 200', r4.status_code == 200, r4.status_code)

    c.close()
    log('\nRESULT: ' + ('ALL OK' if not fails else 'FAIL ' + str(fails)))


main()

