# -*- coding: utf-8 -*-
from sqlalchemy import text
from sqlalchemy.dialects.mysql import pymysql
old = "INSERT INTO queuemember_table (queue_name, tenant_id, interface, membername, paused, penalty, reason_paused) VALUES (:q, :tid, :i, :e, 0, 0, '')"
new = "INSERT INTO queuemember_table (queue_name, tenant_id, interface, membername, paused, penalty, reason_paused) VALUES (:q, :tid, :i, :e, :paused, :penalty, :rp)"
print('OLD compiled:', repr(text(old).compile(dialect=pymysql.dialect()).string))
print('NEW compiled:', repr(text(new).compile(dialect=pymysql.dialect()).string))
