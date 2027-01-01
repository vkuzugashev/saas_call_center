# -*- coding: utf-8 -*-
"""Проверка объединённой формы «Пользователи» (аккаунт + SIP-номер, один пароль).

Проверяет: POST /users/new с exten пишет users (bcrypt) И tenant_extensions
(+ps_auths зеркало); exten пуст -> только users; CSV экспорт/импорт единого
формата; таб «Пользователи». Служебный.
"""
import os, sys, io, csv, random, string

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
import pymysql

OUT = r'C:\workspace\saas_call_center\var\chk_unified_out.txt'
fails = []
logf = open(OUT, 'w', encoding='utf-8')
TID = 'zzz-test-t'
PWD = 'Un1f0rm-Pass!'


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


def db():
    return pymysql.connect(host='127.0.0.1', port=3306, user='scc',
                           password='zmaWu419oJrESjqFGUc2dDsi',
                           database='call_center', charset='utf8mb4',
                           autocommit=True)


def client_as(user_id):
    c = app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = str(user_id)
        s['_user_id'] = str(user_id)
    return c


def main():
    c = db()
    cur = c.cursor()
    cur.execute("SELECT id FROM users WHERE tenant_id=%s AND is_admin=1 ORDER BY id LIMIT 1", (TID,))
    row = cur.fetchone()
    if not row:
        log('SKIP: нет тенант-админа в %s' % TID); return
    admin_uid = row[0]
    log('tenant=%s admin_uid=%s' % (TID, admin_uid))
    rnd = ''.join(random.choices(string.ascii_lowercase + string.digits, k=6))
    uname = 'unified-%s@t.test' % rnd
    exten = '7' + ''.join(random.choices(string.digits, k=2))
    cl = client_as(admin_uid)
    _part1(cl, cur, c, rnd, uname, exten)


def _part1(cl, cur, c, rnd, uname, exten):
    # 1. POST /users/new с exten -> обе таблицы + ps_auths
    r = cl.post('/users/new', data={
        'username': uname, 'fio': 'Тест Объединённый', 'phone': '79990000000',
        'password': PWD, 'exten': exten, 'department': 'QA',
        'webrtc': '1', 'tid': TID}, follow_redirects=False)
    check('POST /users/new (с exten) -> 302', r.status_code == 302, r.status_code)
    cur.execute("SELECT id, password_hash FROM users WHERE username=%s AND tenant_id=%s", (uname, TID))
    urow = cur.fetchone()
    check('users: строка создана, пароль bcrypt', urow and (urow[1] or '').startswith(('pbkdf2', 'scrypt', 'bcrypt')), urow)
    uid = urow[0] if urow else None
    cur.execute("SELECT exten, username, password, user_id, department, webrtc_enabled "
                "FROM tenant_extensions WHERE tenant_id=%s AND exten=%s", (TID, exten))
    erow = cur.fetchone()
    check('tenant_extensions: exten создан', erow is not None, exten)
    if erow:
        check('tenant_extensions: SIP username = логин консоли', erow[1] == uname, erow[1])
        check('tenant_extensions: пароль общий (plaintext)', erow[2] == PWD, erow[2])
        check('tenant_extensions: user_id связан', erow[3] == uid, erow[3])
    cur.execute("SELECT username, password, auth_type FROM ps_auths WHERE id=%s", (f'{TID}-{exten}',))
    arow = cur.fetchone()
    check('ps_auths: зеркало создано (userpass, тот же пароль)',
          arow and arow[0] == uname and arow[1] == PWD and arow[2] == 'userpass', arow)

    # 2. POST /users/edit с exten пустым -> связка снята, номер остался
    r = cl.post('/users/edit/%s' % uid, data={
        'username': uname, 'fio': 'Тест Объединённый', 'phone': '79990000000',
        'password': '', 'exten': '', 'department': '', 'tid': TID},
        follow_redirects=False)
    check('POST /users/edit (exten пуст) -> 302', r.status_code == 302, r.status_code)
    cur.execute("SELECT COUNT(*) FROM tenant_extensions WHERE tenant_id=%s AND exten=%s", (TID, exten))
    check('номер удалён при отвязке', cur.fetchone()[0] == 0)
    cur.execute("SELECT COUNT(*) FROM ps_auths WHERE id=%s", (f'{TID}-{exten}',))
    check('ps_auths зеркало удалено', cur.fetchone()[0] == 0)
    cur.execute("SELECT COUNT(*) FROM users WHERE id=%s", (uid,))
    check('users: пользователь не удалён', cur.fetchone()[0] == 1)

    # 2b. Повторная привязка того же номера (запись была удалена — создаётся заново)
    r = cl.post('/users/edit/%s' % uid, data={
        'username': uname, 'fio': 'Тест Объединённый', 'phone': '79990000000',
        'password': PWD, 'exten': exten, 'department': 'QA', 'webrtc': '1',
        'tid': TID}, follow_redirects=False)
    check('POST /users/edit (повторная привязка) -> 302', r.status_code == 302, r.status_code)
    cur.execute("SELECT user_id, username, password FROM tenant_extensions "
                "WHERE tenant_id=%s AND exten=%s", (TID, exten))
    got = cur.fetchone()
    check('номер повторно привязан (user_id, username, пароль)',
          got and got[0] == uid and got[1] == uname and got[2] == PWD, got)
    c.commit()
    _part2(cl, cur, c, rnd, uid, exten)


def _part2(cl, cur, c, rnd, uid, exten):
    # 3. CSV экспорт: заголовок единого формата
    r = cl.get('/users/export_csv')
    txt = r.get_data(as_text=True)
    check('export_csv -> 200 CSV', r.status_code == 200 and 'csv' in (r.headers.get('Content-Type') or ''), r.status_code)
    check('export_csv: заголовок содержит «Внутренний номер»', 'Внутренний номер' in txt, txt.splitlines()[:1])
    check('export_csv: exten виден в выгрузке', exten in txt, '')

    # 4. CSV импорт единого формата: новый пользователь + номер
    uname2 = 'csvimp-%s@t.test' % rnd
    exten2 = '8' + ''.join(random.choices(string.digits, k=2))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['ID', 'ФИО', 'Отдел', 'Логин (email)', 'Внешний телефон',
                'Внутренний номер', 'Пароль', 'Админ', 'WebRTC'])
    w.writerow(['', 'Импорт Тест', 'QA', uname2, '79991112233',
                exten2, PWD, '', 'да'])
    data = {'file': (io.BytesIO(buf.getvalue().encode('utf-8')), 'users.csv', 'text/csv'), 'tid': TID}
    r = cl.post('/users/upload_csv', data=data, follow_redirects=False,
                content_type='multipart/form-data')
    check('upload_csv (единый формат) -> 302', r.status_code == 302, r.status_code)
    cur.execute("SELECT id FROM users WHERE username=%s AND tenant_id=%s", (uname2, TID))
    u2 = cur.fetchone()
    check('импорт: пользователь создан', u2 is not None, uname2)
    cur.execute("SELECT username, password, user_id FROM tenant_extensions "
                "WHERE tenant_id=%s AND exten=%s", (TID, exten2))
    e2 = cur.fetchone()
    check('импорт: номер создан, username=логин, пароль общий',
          e2 and e2[0] == uname2 and e2[1] == PWD and e2[2] == (u2[0] if u2 else None), e2)

    # 5. Таб переименован
    r = cl.get('/tenant/%s' % TID)
    h = r.get_data(as_text=True)
    check('tenant.html: таб «Пользователи»', '>Пользователи</a>' in h, '')
    check('tenant.html: таба «Сотрудники» нет', 'Сотрудники' not in h, '')

    # cleanup
    cur.execute("DELETE FROM tenant_extensions WHERE tenant_id=%s AND exten IN (%s,%s)", (TID, exten, exten2))
    cur.execute("DELETE FROM ps_endpoints WHERE id IN (%s,%s)", (f'{TID}-{exten}', f'{TID}-{exten2}'))
    cur.execute("DELETE FROM ps_auths WHERE id IN (%s,%s)", (f'{TID}-{exten}', f'{TID}-{exten2}'))
    cur.execute("DELETE FROM ps_aors WHERE id IN (%s,%s)", (f'{TID}-{exten}', f'{TID}-{exten2}'))
    cur.execute("DELETE FROM users WHERE id IN (%s,%s)", (uid, u2[0] if u2 else 0))
    c.commit()
    c.close()
    log('\nRESULT: ' + ('ALL OK' if not fails else 'FAIL ' + str(fails)))


main()

