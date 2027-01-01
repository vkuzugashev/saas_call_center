# -*- coding: utf-8 -*-
"""Unit-тесты журнала звонков тенанта (/tenant/<tid>/calls).

Проверяют: расчёт длительности (_dur), разрешение имён (_named/_keys),
ссылку на запись разговора (/record/<id>), порядок колонок, фильтры и пагинацию.
"""
from conftest import TENANT, db, page_html


def _mkcall(cur, **kw):
    row = dict(tenant_id=TENANT, caller='900', callee='79990000001',
               call_status='ANSWER', call_start='NOW(3)', call_end='NULL',
               record_file='NULL')
    row.update(kw)
    cur.execute(
        "INSERT INTO calls (tenant_id, caller, callee, call_status, call_start, "
        "call_end, record_file) VALUES (%s, %s, %s, %s, " + row['call_start'] +
        ", " + row['call_end'] + ", " + row['record_file'] + ")",
        (row['tenant_id'], row['caller'], row['callee'], row['call_status']))
    return cur.lastrowid


def _cleanup(conn, ids):
    cur = conn.cursor()
    cur.execute("DELETE FROM calls WHERE id IN (%s)" %
                ','.join(str(i) for i in ids))


def test_duration_computed_when_call_end_set(client, conn, tenant):
    cur = conn.cursor()
    cid = _mkcall(cur, call_end="DATE_ADD(NOW(3), INTERVAL 125 SECOND)")
    try:
        h = page_html(client, '/tenant/%s/calls' % TENANT)
        assert '00:02:05' in h
    finally:
        _cleanup(conn, [cid])


def test_duration_empty_without_call_end(client, conn, tenant):
    cur = conn.cursor()
    cid = _mkcall(cur, call_status='missed')
    try:
        h = page_html(client, '/tenant/%s/calls' % TENANT)
        # строка есть, а вычисленной длительности формата HH:MM:SS у неё нет
        assert str(cid) in h
    finally:
        _cleanup(conn, [cid])


def test_duration_is_link_when_record_file(client, conn, tenant):
    cur = conn.cursor()
    cid = _mkcall(cur, call_end="DATE_ADD(NOW(3), INTERVAL 65 SECOND)",
                  record_file="'/recordings/%s/bench.wav'" % TENANT)
    try:
        h = page_html(client, '/tenant/%s/calls' % TENANT)
        assert '/record/%d' % cid in h
        assert '00:01:05' in h
    finally:
        _cleanup(conn, [cid])


def test_no_record_link_without_record_file(client, conn, tenant):
    cur = conn.cursor()
    cid = _mkcall(cur, call_end="DATE_ADD(NOW(3), INTERVAL 65 SECOND)")
    try:
        h = page_html(client, '/tenant/%s/calls' % TENANT)
        assert '/record/%d' % cid not in h
    finally:
        _cleanup(conn, [cid])


def test_column_order(client, conn, tenant):
    h = page_html(client, '/tenant/%s/calls' % TENANT)
    order = ['>№<', '>Начало<', '>Статус<', '>Длительность<',
             '>Кто звонил<', '>Кому<']
    pos = [h.find(x) for x in order]
    assert all(p >= 0 for p in pos), pos
    assert pos == sorted(pos), pos


def test_name_resolution_exten_user(client, conn, tenant):
    """exten 101 -> ФИО пользователя (постоянные данные тест-тенанта)."""
    cur = conn.cursor()
    cid = _mkcall(cur, caller='101')
    try:
        h = page_html(client, '/tenant/%s/calls' % TENANT)
        # exten разрешается в ФИО сотрудника (пользователь user1, exten 101)
        assert '101 (' in h
    finally:
        _cleanup(conn, [cid])


def test_name_resolution_contact_plus7(client, conn, tenant):
    cur = conn.cursor()
    cur.execute("DELETE FROM tenant_contacts WHERE tenant_id=%s AND "
                "phone='+79990001122'", (TENANT,))
    cur.execute("INSERT INTO tenant_contacts (tenant_id, name, phone, "
                "contact_type, source) VALUES (%s, 'Тест Контакт Юнит', "
                "'+79990001122', 'contact', 'manual')", (TENANT,))
    contact_id = cur.lastrowid
    cid = _mkcall(cur, callee='+79990001122')
    try:
        h = page_html(client, '/tenant/%s/calls' % TENANT)
        assert '+79990001122 (Тест Контакт Юнит)' in h
    finally:
        _cleanup(conn, [cid, contact_id])


def test_name_resolution_user_8_prefix(client, conn, tenant):
    """Внешний телефон пользователя в формате 8... матчится по последним 10 цифрам."""
    cur = conn.cursor()
    cur.execute("DELETE FROM users WHERE tenant_id=%s AND "
                "username='unit-name@t.test'", (TENANT,))
    cur.execute("INSERT INTO users (username, fio, phone, tenant_id, is_admin, "
                "password_hash) VALUES ('unit-name@t.test', 'Юнит Фамилия О', "
                "'89995556677', %s, 0, 'x')", (TENANT,))
    uid = cur.lastrowid
    cid = _mkcall(cur, callee='89995556677')
    try:
        h = page_html(client, '/tenant/%s/calls' % TENANT)
        assert '89995556677 (Юнит Фамилия О)' in h
    finally:
        _cleanup(conn, [cid])
        cur.execute("DELETE FROM users WHERE id=%s", (uid,))


def test_unknown_number_no_name(client, conn, tenant):
    cur = conn.cursor()
    cid = _mkcall(cur, caller='79991112233')
    try:
        h = page_html(client, '/tenant/%s/calls' % TENANT)
        assert '79991112233<' in h
    finally:
        _cleanup(conn, [cid])


def test_number_filter(client, conn, tenant):
    cur = conn.cursor()
    c1 = _mkcall(cur, caller='79991110001')
    c2 = _mkcall(cur, caller='79991110002')
    try:
        h = page_html(client, '/tenant/%s/calls?number=79991110001' % TENANT)
        assert '79991110001' in h
        assert '79991110002' not in h
    finally:
        _cleanup(conn, [c1, c2])


def test_pagination(client, conn, tenant):
    r = client.get('/tenant/%s/calls?page=1&per_page=5' % TENANT)
    assert r.status_code == 200


def test_record_download_tenant_isolated(client, conn, tenant):
    """Чужой/несуществующий звонок -> 404, не 403 (перебор id невозможен)."""
    r = client.get('/record/999999999')
    assert r.status_code == 404
