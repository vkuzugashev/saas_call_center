"""Живая проверка цепочки app_call -> app_db / app_new_call (webhook).

Публикует в обмен events последовательность, соответствующую ВХОДЯЩЕМУ звонку
без ответа (Context=from-pstn, DialEnd=NOANSWER). Это тот самый пропущенный из
приёмки п.19: в calls должна появиться строка call_status='missed', в
tenant_contacts — лид с source='auto', calls.contact_id — заполнен, а приёмник
webhook должен получить call_start, new_lead, call_end и missed.

Запуск внутри контейнера app_call (там есть pika и доступ к rabbitmq):
  docker cp var/live_events.py scc-app_call:/tmp/ && docker exec scc-app_call python /tmp/live_events.py
"""
import json
import sys
import time

import pika

TENANT = sys.argv[1] if len(sys.argv) > 1 else 'acme-test'
CALLER = sys.argv[2] if len(sys.argv) > 2 else '+79990007777'
LINK = f'live{int(time.time())}'


def ev(name, **params):
    return {'event': name,
            'params': dict(params, tenant_id=TENANT, Linkedid=LINK)}


events = [
    # VarSet раньше DialBegin: MixMonitor включается Gosub до Dial().
    ev('VarSet', Uniqueid=f'{LINK}.1', Variable='MIXMONITOR_FILENAME_SOX',
       Value=f'/var/spool/asterisk/recordings/{TENANT}/{LINK}.wav',
       Context='from-pstn', Channel=f'PJSIP/trunk-{LINK[:6]}'),
    ev('DialBegin', Uniqueid=f'{LINK}.2', CallerIDNum=CALLER,
       DialString='PJSIP/acme-2001', Channel=f'PJSIP/acme-2001-{LINK[:6]}',
       ChannelStateDesc='RINGING', Context='from-pstn'),
    ev('DialEnd', Uniqueid=f'{LINK}.2', DialStatus='NOANSWER',
       Context='from-pstn'),
    ev('Hangup', Uniqueid=f'{LINK}.2', Context='from-pstn'),
]

conn = pika.BlockingConnection(pika.ConnectionParameters('rabbitmq'))
ch = conn.channel()
ch.exchange_declare(exchange='events', exchange_type='fanout')
for e in events:
    ch.basic_publish(exchange='events', routing_key='', body=json.dumps(e))
    print('published', e['event'])
conn.close()
print(f'LINK={LINK} TENANT={TENANT} CALLER={CALLER}')
