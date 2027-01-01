"""Приёмка ТЗ п.9.1 (авто-лид): событие DialBegin неизвестного номера ->
INSERT tenant_contacts (contact_type='lead', source='auto') у СВОЕГО tenant-а.

Без реальной телефонии: событие публикуется прямо в fanout 'events'
(app_new_call подписан), как это делает app_ami. Второй звонок с известного
номера -> новой строки лида нет (контакт уже есть).
"""
import json, re, secrets, time

import pika
import pymysql
import requests

SIGNUP = 'http://localhost:8890'
RABBIT = 'amqp://guest:guest@localhost:5672/'

rid = secrets.token_hex(3)
email = f'al-{rid}@example.test'
r = requests.post(SIGNUP + '/register',
                  data={'fio': 'Тест Лид', 'email': email,
                        'company': f'CO Lead {rid}', 'password': 'Secret123!',
                        'did': ''}, timeout=120)
print('signup', r.status_code)
conn = pymysql.connect(host='localhost', port=3306, user='root',
                       password='zRSP57gJxOZoVkHTbNL4m3Cy',
                       database='call_center', autocommit=True)
cur = conn.cursor()
cur.execute("SELECT id FROM tenants ORDER BY id DESC LIMIT 1")
tid = cur.fetchone()[0]
print('tenant', tid)

UNKNOWN = '79990009999'
KNOWN = '79990008888'

# известный контакт заранее (source manual)
import pymysql
conn = pymysql.connect(host='localhost', port=3306, user='root',
                       password='zRSP57gJxOZoVkHTbNL4m3Cy',
                       database='call_center', autocommit=True)
cur = conn.cursor()
cur.execute("INSERT IGNORE INTO tenant_contacts (tenant_id, phone, name, "
            "contact_type, source) VALUES (%s, %s, %s, 'contact', 'manual')",
            (tid, KNOWN, 'Известный'))
conn.commit()

def publish(caller):
    ev = {'event': 'DialBegin',
          'params': {'Uniqueid': f'autolead.{secrets.token_hex(4)}',
                     'Linkedid': f'autolead.{secrets.token_hex(4)}',
                     'CallerIDNum': caller, 'DestChannel': f'PJSIP/{tid}-2001',
                     'DestContext': 'tenant-internal', 'tenant_id': tid,
                     'DialString': f'{tid}-2001'}}
    c = pika.BlockingConnection(pika.ConnectionParameters('localhost'))
    ch = c.channel()
    ch.exchange_declare(exchange='events', exchange_type='fanout')
    ch.basic_publish(exchange='events', routing_key='',
                     body=json.dumps(ev))
    c.close()
    print('published DialBegin caller', caller)

publish(UNKNOWN)
time.sleep(6)
publish(KNOWN)
time.sleep(6)

cur.execute("SELECT contact_type, source FROM tenant_contacts "
            "WHERE tenant_id=%s AND phone=%s", (tid, UNKNOWN))
row = cur.fetchone()
print('unknown_lead_row', row)
cur.execute("SELECT COUNT(*) FROM tenant_contacts WHERE tenant_id=%s "
            "AND phone=%s", (tid, KNOWN))
print('known_rows', cur.fetchone()[0])
conn.close()
