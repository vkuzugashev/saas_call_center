# -*- coding: utf-8 -*-
"""Unit-тесты единого экрана «Пользователи» (/tenant/<tid>/users).

Проверяют: единый CSV-заголовок, колонку «Внутренний номер» в списках,
отвязку exten (_unlink_extension) с полной очисткой номера.
"""
import csv
import io

from conftest import TENANT, page_html

CSV_HEADER = ['ID', 'ФИО', 'Отдел', 'Логин (email)', 'Внешний телефон',
              'Внутренний номер', 'Пароль', 'Админ', 'WebRTC']


def test_csv_header_unified(client, tenant):
    r = client.get('/users/export_csv')
    assert r.status_code == 200
    rows = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    assert rows[0] == CSV_HEADER


def test_tenant_users_page_has_exten_column(client, tenant):
    h = page_html(client, '/tenant/%s/users' % TENANT)
    assert 'внутренний номер' in h.lower()
    assert 'внешний телефон' in h.lower()


def test_unlink_extension_removes_number(client, conn, tenant):
    """Отвязка exten удаляет строку tenant_extensions (и ps_* зеркало)."""
    cur = conn.cursor()
    cur.execute("DELETE FROM users WHERE tenant_id=%s AND "
                "username='unit-unlink@t.test'", (TENANT,))
    cur.execute("DELETE FROM tenant_extensions WHERE tenant_id=%s AND "
                "exten='19999'", (TENANT,))
    cur.execute("INSERT INTO users (username, fio, phone, tenant_id, is_admin, "
                "password_hash) VALUES ('unit-unlink@t.test', 'Юнит Отвязка', "
                "'', %s, 0, 'x')", (TENANT,))
    uid = cur.lastrowid
    cur.execute("INSERT INTO tenant_extensions (tenant_id, exten, user_id, "
                "username, password, callerid, endpoint_id) VALUES "
                "('%s', '19999', %d, '19999', 'secret-x', '19999', '%s-19999')"
                % (TENANT, uid, TENANT))
    try:
        from pages.users import _unlink_extension, get_session
        with get_session() as session:
            _unlink_extension(session, TENANT, uid)
            session.commit()  # как в маршруте: get_db сам не коммитит
        cur.execute("SELECT COUNT(*) FROM tenant_extensions "
                    "WHERE tenant_id=%s AND exten='19999'", (TENANT,))
        assert cur.fetchone()[0] == 0, 'exten-строка должна быть удалена'
    finally:
        cur.execute("DELETE FROM tenant_extensions WHERE tenant_id=%s "
                    "AND exten='19999'", (TENANT,))
        cur.execute("DELETE FROM users WHERE id=%s", (uid,))
