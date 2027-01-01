"""Синтетический прогон недели 3: события AMI -> живой RabbitMQ.

Реальный SIP-звонок требует зарегистрированного UA (мягкого телефона), это блок 5.
Здесь проверяется ровно то, что чинилось: связка app_call -> Redis -> calls ->
app_db -> MariaDB на боевом брокере и боевой БД, включая propagation tenant_id
и путь записи по Linkedid.

Формат сообщения совпадает с app_ami.publish_event: {'event': ..., 'params': ...}
в fanout-обмен events.
"""
import json
import os
import sys

import pika

host = os.environ.get('RABBIT_HOST', 'rabbitmq')
exchange = os.environ.get('RABBIT_EVENTS_EXCHANGE', 'events')

# Как если бы звонок на DID 74951234567 упал в очередь acme-test-queue:
# канал вызывающего 1733990000.1 (он же Linkedid), канал оператора 1733990000.2.
REC = '/var/spool/asterisk/recordings/acme-test/1733990000.1.wav'

events = [
    ('VarSet', {'Uniqueid': '1733990000.1', 'Linkedid': '1733990000.1',
                'Channel': 'PJSIP/74951234567-00000001',
                'Variable': 'MIXMONITOR_FILENAME_SOX', 'Value': REC,
                'tenant_id': 'acme-test'}),
    ('DialBegin', {'Uniqueid': '1733990000.2', 'Linkedid': '1733990000.1',
                   'Channel': 'PJSIP/acme-test-2001-00000002',
                   'CallerIDNum': '74951234567',
                   'DialString': 'PJSIP/acme-test-2001',
                   'ChannelStateDesc': 'RINGING',
                   'Context': 'tenant-internal', 'tenant_id': 'acme-test'}),
    ('DialEnd', {'Uniqueid': '1733990000.2', 'Linkedid': '1733990000.1',
                 'DialStatus': 'ANSWER', 'tenant_id': 'acme-test'}),
    ('Hangup', {'Uniqueid': '1733990000.2', 'Linkedid': '1733990000.1',
                'Cause': '16', 'tenant_id': 'acme-test'}),
    # Второй Hangup той же цепочки (нога вызывающего) — проверка дедупа.
    ('Hangup', {'Uniqueid': '1733990000.1', 'Linkedid': '1733990000.1',
                'Cause': '16', 'tenant_id': 'acme-test'}),
]

with pika.BlockingConnection(pika.ConnectionParameters(host)) as conn:
    ch = conn.channel()
    for name, params in events:
        ch.basic_publish(exchange=exchange, routing_key='',
                         body=json.dumps({'event': name, 'params': params}))
        print('published', name)
print('done')
