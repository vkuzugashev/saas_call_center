import time

import pymysql

CONN = pymysql.connect(host='localhost', port=3306, user='root',
                       password='zRSP57gJxOZoVkHTbNL4m3Cy',
                       database='call_center', autocommit=True)
cur = CONN.cursor()
t0 = time.perf_counter()
cur.execute("SELECT id, caller, callee, call_status FROM calls "
            "WHERE tenant_id='bench-150k' ORDER BY call_start DESC LIMIT 50")
rows = cur.fetchall()
ms = (time.perf_counter() - t0) * 1000
print(f'calls_150k_ms {ms:.1f} rows {len(rows)}')
CONN.close()
