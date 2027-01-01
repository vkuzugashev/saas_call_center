import pymysql

CONN = pymysql.connect(host='localhost', port=3306, user='root',
                       password='zRSP57gJxOZoVkHTbNL4m3Cy',
                       database='call_center', autocommit=True)
cur = CONN.cursor()

# 1. категория problem (ТЗ п.8: premium транскрибация — только problem)
cur.execute("INSERT IGNORE INTO call_categories (id, name, slug) "
            "VALUES (9001, 'Проблема', 'problem')")
cur.execute("SELECT COUNT(*) FROM call_categories WHERE slug='problem'")
print('problem_rows', cur.fetchone()[0])

# 2. pro-tenant для приёмки п.7 (воркер фильтрует plan<>'free')
cur.execute("SELECT id FROM tenants WHERE plan='free' AND id NOT LIKE 'co-%' ORDER BY id DESC LIMIT 1")
row = cur.fetchone()
if row:
    pro = row[0]
else:
    # Свежий том initdb может не оставить ни одного free-тенанта (только system):
    # заводим свой, чтобы п.22/23/app_summary не считали 0 строк.
    cur.execute("INSERT INTO tenants (id, name, plan, status) VALUES ('seed-pro', 'Seed Pro', 'free', 'active')")
    pro = 'seed-pro'
cur.execute("UPDATE tenants SET plan='pro' WHERE id=%s", (pro,))
print('pro_tenant', pro)

# 3. 100 «готовых транскрибаций» (calls + call_transcriptions), summary NULL
N = 100
base = 90000
# Чистим прошлый прогон seed (PK call_id/id 90000-90099 мог остаться от
# другого pro-теноанта — INSERT IGNORE молча пропустил бы строки и п.22/23
# увидели бы 0). Чистим по диапазону id, не по tenant: id глобальные.
cur.execute("DELETE FROM call_transcriptions WHERE call_id BETWEEN 90000 AND 90099")
cur.execute("DELETE FROM calls WHERE id BETWEEN 90000 AND 90099")
text = ('Разговор о подключении транка и настройке очереди: клиент просил '
        'городской номер, обсудили тарифы, договорились о тестовом звонке, '
        'проблем со связью нет, ждём подтверждения от менеджера.')
cur.executemany(
    "INSERT IGNORE INTO calls (id, tenant_id, caller, callee, call_status, "
    "record_file, call_start) VALUES (%s, %s, %s, %s, 'ANSWER', "
    "CONCAT('/recordings/', %s, '/90000.wav'), NOW())",
    [(base + i, pro, '79990000001', '79990000002', pro) for i in range(N)])
cur.executemany(
    "INSERT IGNORE INTO call_transcriptions (call_id, tenant_id, text, "
    "summary, summary_status, attempts, summary_requested, created_at) "
    "VALUES (%s, %s, %s, NULL, 0, 0, %s, NOW())",
    [(base + i, pro, text + ' ' + str(i), 1 if i % 3 == 0 else 0)
     for i in range(N)])
cur.execute("SELECT COUNT(*) FROM call_transcriptions WHERE tenant_id=%s "
            "AND summary IS NULL", (pro,))
print('pending_transcriptions', cur.fetchone()[0])
cur.execute("SELECT COUNT(*) FROM calls WHERE tenant_id=%s", (pro,))
print('calls_for_tenant', cur.fetchone()[0])
CONN.close()
