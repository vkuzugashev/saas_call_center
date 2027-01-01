# -*- coding: utf-8 -*-
import io, re, sys
try:
    import pymysql
except ImportError as e:
    print('pymysql missing:', e); sys.exit(0)
try:
    from sqlalchemy import text
    from sqlalchemy.dialects.mysql import pymysql as pdial
except ImportError as e:
    print('sqlalchemy missing:', e); sys.exit(0)
env = {}
for line in io.open(r'c:\workspace\saas_call_center\services\.env', encoding='utf-8'):
    m = re.match(r'([A-Z_]+)=(.*)', line.strip())
    if m: env[m.group(1)] = m.group(2)
host = '127.0.0.1'; port = 3306
pwd = env.get('DB_PWD') or env.get('MARIADB_PASSWORD')
print('creds: user=%s db=%s host=%s pwdlen=%d' % (env.get('DB_USER'), env.get('DB_NAME'), host, len(pwd or '')))
c = pymysql.connect(host=host, port=port, user=env.get('DB_USER'), password=pwd, database=env.get('DB_NAME'), autocommit=False)
curs = c.cursor()
curs.execute('DESCRIBE queuemember_table')
cols = [r[0] for r in curs.fetchall()]
print('queuemember_table cols:', cols)
OLD = "INSERT INTO queuemember_table (queue_name, tenant_id, interface, membername, paused, penalty, reason_paused) VALUES (:q, :tid, :i, :e, 0, 0, '')"
NEW = "INSERT INTO queuemember_table (queue_name, tenant_id, interface, membername, paused, penalty, reason_paused) VALUES (:q, :tid, :i, :e, :paused, :penalty, :rp)"
print('OLD compiled:', text(OLD).compile(dialect=pdial.dialect()).string)
print('NEW compiled:', text(NEW).compile(dialect=pdial.dialect()).string)
import sqlalchemy as sa
eng = sa.create_engine('mysql+pymysql://' + env.get('DB_USER') + ':' + pwd + '@' + host + ':' + str(port) + '/' + env.get('DB_NAME'), future=True)
with eng.begin() as conn:
    try:
        conn.execute(sa.text(OLD), {'q': 'q1', 'tid': 'zzz-test-t', 'i': 'PJSIP/101', 'e': '101'})
        print('OLD execute: OK (unexpected)')
    except Exception as e:
        print('OLD execute FAILED:', type(e).__name__, str(e)[:300])
    try:
        conn.execute(sa.text(NEW), {'q': 'q1', 'tid': 'zzz-test-t', 'i': 'PJSIP/101', 'e': '101', 'paused': 0, 'penalty': 0, 'rp': ''})
        print('NEW execute: OK')
        # clean the test row we just inserted
        conn.execute(sa.text("DELETE FROM queuemember_table WHERE queue_name='q1' AND tenant_id='zzz-test-t' AND interface='PJSIP/101'"))
    except Exception as e:
        print('NEW execute FAILED:', type(e).__name__, str(e)[:300])
print('DBTEST_DONE')
