# -*- coding: utf-8 -*-
"""150k СЃС‚СЂРѕРє calls (CSV СЃ РіРѕС‚РѕРІС‹Рј call_start) -> LOAD DATA LOCAL INFILE.
РџСЂРёС‘РјРєР° Рї.16: DELETE + LOAD -> check_calls_150k.py <200 РјСЃ."""
from datetime import datetime, timedelta

BASE = datetime(2026, 12, 22, 15, 0, 0)
N = 150000
with open(r'c:\workspace\saas_call_center\tests\helpers\data\bench_150k_calls.csv', 'w',
          encoding='utf-8') as f:
    f.write('tenant_id,caller,callee,call_status,call_start\n')
    for i in range(N):
        f.write(f"bench-150k,7999{100000 + (i % 900000):06d},"
                f"7999{200000 + (i % 900000):06d},ANSWER,"
                f"{(BASE - timedelta(seconds=i)).strftime('%Y-%m-%d %H:%M:%S')}\n")
print('csv written', N)

import pymysql
CONN = pymysql.connect(host='localhost', port=3306, user='root',
                       password='zRSP57gJxOZoVkHTbNL4m3Cy',
                       database='call_center', autocommit=True, local_infile=True)
cur = CONN.cursor()
cur.execute("DELETE FROM calls WHERE tenant_id='bench-150k'")
cur.execute("INSERT IGNORE INTO tenants (id, name, plan, status, created_at) "
            "VALUES ('bench-150k', 'CO Bench 150k', 'pro', 'trial', NOW())")
cur.execute(r"LOAD DATA LOCAL INFILE 'c:/workspace/saas_call_center/tests/helpers/data/bench_150k_calls.csv' "
            "INTO TABLE calls FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '' "
            "LINES TERMINATED BY '\n' IGNORE 1 LINES "
            "(tenant_id, caller, callee, call_status, call_start)")
cur.execute("SELECT COUNT(*) FROM calls WHERE tenant_id='bench-150k'")
print('bench_rows', cur.fetchone()[0])
CONN.close()



