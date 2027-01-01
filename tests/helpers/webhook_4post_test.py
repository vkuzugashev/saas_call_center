"""Приёмка ТЗ п.19: 4 события DialBegin у tenant-а с настроенным webhook ->
4 POST 2xx в capture-sink (http://172.17.0.1:9999/hook). Пустой URL -> 0 POST
(проверяется отдельно: tenant B с url='' — sink не получает 5-й POST).

События публикуются в fanout 'events' (как app_ami) — без реальной телефонии.
"""
import json, re, secrets, time

import pika
import pymysql
import requests

SIGNUP = 'http://localhost:8890'
SINK = 'http://172.17.0.1:9999/hook'
RABBIT = 'amqp://guest:guest@localhost:5672/'
DB = dict(host='localhost', port=3306, user='root',
          password='zRSP57gJxOZoVkHTbNL4m3Cy', database='call_center',
          autocommit=True)

rid = secrets.token_hex(3)
email = f'wh-{rid}@example.test'
r = requests.post(SIGNUP + '/register',
                  data={'fio': 'Тест Webhook', 'email': email,
                        'company': f'CO WH {rid}', 'password': 'Secret123!',
                        'did': ''}, timeout=120)
print('signup', r.status_code)
conn = pymysql.connect(**DB)
cur = conn.cursor()
cur.execute("SELECT id FROM tenants ORDER BY id DESC LIMIT 1")
tid = cur.fetchone()[0]
print('tenant', tid)
cur = conn.cursor()
cur.execute("INSERT INTO tenant_webhook (tenant_id, url, ev_start, ev_end, "
            "ev_missed, ev_lead) VALUES (%s, %s, 1, 0, 0, 0) "
            "ON DUPLICATE KEY UPDATE url=%s, ev_start=1",
            (tid, SINK, SINK))
# tenant B: пустой URL (ТЗ п.9.4) — ни одного POST
cur.execute("INSERT INTO tenant_webhook (tenant_id, url, ev_start) VALUES "
            "(%s, '', 1) ON DUPLICATE KEY UPDATE url='', ev_start=1",
            (f'{tid}-b',))
conn.commit()

def publish(tenant, caller):
    ev = {'event': 'DialBegin',
          'params': {'Uniqueid': f'wh.{secrets.token_hex(4)}',
                     'Linkedid': f'wh.{secrets.token_hex(4)}',
                     'CallerIDNum': caller, 'Tenantid': tenant,
                     'DialString': f'{tenant}-2001'}}
    c = pika.BlockingConnection(pika.ConnectionParameters('localhost'))
    ch = c.channel()
    ch.exchange_declare(exchange='events', exchange_type='fanout')
    ch.basic_publish(exchange='events', routing_key='', body=json.dumps(ev))
    c.close()

for _ in range(4):
    publish(tid, '79990007777')
    time.sleep(1)
publish(f'{tid}-b', '79990006666')  # пустой URL -> 0 POST
time.sleep(8)
print('published 4 DialBegin -> sink (5-й с пустым URL)')
conn.close()
