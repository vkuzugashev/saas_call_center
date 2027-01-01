# -*- coding: utf-8 -*-
"""Общие фикстуры unit-тестов консоли (services/app).

Запуск: py -3 -m pytest tests/unit -v
Требуется поднятая MariaDB (scc-mariadb) — тесты пишут/удаляют свои данные
в тестовом tenant 'zzz-test-t' и не трогают чужие строки.
"""
import os
import sys

import pymysql
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DB_DRIVER', 'mysql')
os.environ.setdefault('DB_HOST', '127.0.0.1')
os.environ.setdefault('DB_PORT', '3306')
os.environ.setdefault('DB_USER', 'scc')
os.environ.setdefault('DB_PWD', 'zmaWu419oJrESjqFGUc2dDsi')
os.environ.setdefault('DB_NAME', 'call_center')
os.environ.setdefault('PLATFORM_ADMIN_EMAILS', 'admin')
os.environ.setdefault('PLATFORM_ADMIN_ALL_TENANTS', '1')
sys.path.insert(0, os.path.join(ROOT, 'services', 'app'))

TENANT = 'zzz-test-t'


def db():
    return pymysql.connect(host='127.0.0.1', port=3306, user='scc',
                           password='zmaWu419oJrESjqFGUc2dDsi',
                           database='call_center', charset='utf8mb4',
                           autocommit=True)


@pytest.fixture(scope='session')
def flask_app():
    from app import app
    app.config['TESTING'] = True
    return app


@pytest.fixture()
def client(flask_app):
    cl = flask_app.test_client()
    with cl.session_transaction() as s:
        s['user_id'] = '1'
        s['_user_id'] = '1'
    return cl


@pytest.fixture()
def conn():
    c = db()
    yield c
    c.close()


@pytest.fixture()
def tenant(conn):
    cur = conn.cursor()
    cur.execute("INSERT IGNORE INTO tenants (id, name, plan, status, created_at) "
                "VALUES (%s, 'ZZZ Test Tenant', 'pro', 'trial', NOW())", (TENANT,))
    return TENANT


def page_html(client, path):
    r = client.get(path)
    assert r.status_code == 200, (path, r.status_code)
    return r.get_data(as_text=True)
