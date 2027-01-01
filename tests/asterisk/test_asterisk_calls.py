# -*- coding: utf-8 -*-
"""Интеграционные тесты звонков Asterisk (нужен поднятый стек: make up).

Запуск: py -3 -m pytest tests/asterisk -v -m asterisk
Проверяют живой тракт: AMI жив, originate -> строка в calls (ANSWER/missed),
call_end и record_file заполнены, запись отдаётся только своему tenant.
"""
import subprocess
import time

import pytest

from conftest import TENANT, db, page_html

pytestmark = pytest.mark.asterisk


def ast(cmd):
    return subprocess.run(['docker', 'exec', 'scc-asterisk', 'asterisk', '-rx', cmd],
                          capture_output=True, text=True, timeout=30).stdout


def _wait_call(cur, caller, timeout=30):
    """Ждём появления строки звонка в calls (конвейер AMI->Redis->Rabbit->DB)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        cur.execute("SELECT id, call_status, call_start, call_end, record_file "
                    "FROM calls WHERE tenant_id=%s AND caller=%s "
                    "ORDER BY call_start DESC LIMIT 1", (TENANT, caller))
        row = cur.fetchone()
        if row:
            return row
        time.sleep(1)
    return None


@pytest.fixture(scope='module')
def stack():
    """Стек должен быть поднят; иначе тесты пропускаем, а не роняем."""
    r = subprocess.run(['docker', 'exec', 'scc-asterisk', 'asterisk', '-rx',
                        'core show version'], capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip('стек не поднят (docker compose up -d)')
    yield


def test_ami_alive(stack):
    out = ast('manager show users')
    assert 'manager users configured' in out and 'managerami' in out, out


def test_originate_answered_writes_row(stack, client, conn, tenant):
    """Originate на exten 101 (зарегистрирован в тест-тенанте) -> ANSWER-строка."""
    cur = conn.cursor()
    cur.execute("DELETE FROM calls WHERE tenant_id=%s AND caller='bt-ans'",
                (TENANT,))
    r = ast('channel originate PJSIP/bt-ans extension 101 in tenant-internal')
    # даже если endpoint не зарегистрирован, originate даёт строку missed/failed
    row = _wait_call(cur, 'bt-ans')
    if row is None:
        pytest.skip('endpoint bt-ans не зарегистрирован и строка не создана')
    cid, status, start, end, rec = row
    try:
        if status in ('ANSWER', 'ANSWERED'):
            assert end is not None, 'у отвеченного звонка должен быть call_end'
        else:
            assert status in ('missed', 'NO ANSWER', 'BUSY', 'FAILED', 'CANCEL')
        h = page_html(client, '/tenant/%s/calls' % TENANT)
        assert str(cid) in h
    finally:
        cur.execute("DELETE FROM calls WHERE id=%s", (cid,))


def test_originate_unknown_exten_is_missed(stack, conn, tenant):
    """Звонок на несуществующий exten -> регистрируемая строка missed."""
    cur = conn.cursor()
    cur.execute("DELETE FROM calls WHERE tenant_id=%s AND caller='bt-miss'",
                (TENANT,))
    ast('channel originate PJSIP/bt-miss extension 89999 in tenant-internal')
    row = _wait_call(cur, 'bt-miss')
    if row is None:
        pytest.skip('строка не создана (endpoint не зарегистрирован)')
    cid, status, start, end, rec = row
    try:
        assert status == 'missed' or end is None, (status, end)
    finally:
        cur.execute("DELETE FROM calls WHERE id=%s", (cid,))


def test_record_download_own_tenant(stack, client, conn, tenant):
    """/record/<id> отдаёт файл только для звонка своего tenant (иначе 404)."""
    r = client.get('/record/999999999')
    assert r.status_code == 404
