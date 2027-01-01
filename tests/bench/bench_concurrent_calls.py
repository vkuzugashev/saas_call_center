# -*- coding: utf-8 -*-
"""Нагрузочный тест конвейера одновременных звонков.

Имитирует N одновременных звонков: публикует полный жизненный цикл каждого
(DialBegin -> DialEnd ANSWER -> VarSet запись -> Hangup) в fanout обмен
'events' RabbitMQ — тот же путь, что у app_ami. Дальше конвейер
(app_call -> Redis -> очередь calls -> app_db -> таблица calls) работает сам.

Замеряет по ступеням параллелизма: пропускную способность (звонков/сек),
задержку конвейера p50/p95/p99 «публикация Hangup -> строка в БД»,
потери и calls_dlq.

Запуск (нужен поднятый стек: make up):
    py -3 tests/bench/bench_concurrent_calls.py            # ступени 10,50,100,200,500
    py -3 tests/bench/bench_concurrent_calls.py 20 100     # свои ступени

RabbitMQ не проброшен на хост, поэтому публикация идёт внутри контейнера
scc-app_call (там есть pika): docker cp + docker exec.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

import pymysql

TENANT = 'bench-conc'
STAGES = [int(x) for x in sys.argv[1:]] or [10, 50, 100, 200, 500]
DB = dict(host='127.0.0.1', port=3306, user='scc',
          password='zmaWu419oJrESjqFGUc2dDsi',
          database='call_center', charset='utf8mb4', autocommit=True)

# Код паблишера, исполняется ВНУТРИ scc-app_call (pika уже установлен).
PUBLISHER = r'''
import hashlib, json, sys, time
import pika
n = int(sys.argv[1])
tag = sys.argv[2]
conn = pika.BlockingConnection(pika.ConnectionParameters(
    host=os.environ.get('RABBIT_HOST', 'rabbitmq'), port=5672))
ch = conn.channel()
# Шардированный direct exchange, как в проде (app_ami): издатель сам считает
# md5(uniqueid) % N — все события звонка в одну очередь app_call-<шард> с
# одним консумером, порядок внутри звонка гарантирован.
ch.exchange_declare(exchange='events_direct', exchange_type='direct')
sent = []
t0 = time.time()
for i in range(n):
    # uniqueid вида <epoch>.<i>: app_call выводит start из uniqueid_to_timestamp
    key = '%d.%d' % (int(time.time()), i)
    ts = time.time()
    base = {'tenant_id': 'bench-conc', 'Linkedid': key, 'Uniqueid': key}
    ev = [
        {'event': 'DialBegin', 'params': dict(base, CallerIDNum='7999%06d' % i,
            DialString='bench-2001', Context='tenant-internal',
            ChannelStateDesc='RINGING', DestChannelStateDesc='RINGING', ts=ts)},
        {'event': 'DialEnd', 'params': dict(base, DialStatus='ANSWER')},
        {'event': 'VarSet', 'params': dict(base, Variable='MIXMONITOR_FILENAME_SOX',
            Value='/var/spool/asterisk/recordings/bench-conc/%s.wav' % key)},
        {'event': 'Hangup', 'params': dict(base, Cause='16')},
    ]
    for e in ev:
        rk = 'app_call-%d' % (int(hashlib.md5(key.encode()).hexdigest(), 16) % 3)
        ch.basic_publish(exchange='events_direct', routing_key=rk,
                         body=json.dumps(e).encode())
    # ts отправки Hangup — точка отсчёта честной задержки «публикация -> БД»
    sent.append([i, time.time()])
conn.close()
print(json.dumps({'t0': t0, 'sent': sent}))
'''


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def q(sql, args=None):
    c = pymysql.connect(**DB)
    cur = c.cursor()
    cur.execute(sql, args or ())
    r = cur.fetchall()
    c.close()
    return r


def cleanup():
    q("DELETE FROM calls WHERE tenant_id=%s", (TENANT,))
    q("INSERT IGNORE INTO tenants (id, name, plan, status, created_at) "
      "VALUES ('bench-conc', 'Bench Concurrent', 'pro', 'trial', NOW())")


def _dlq_count():
    if q("SHOW TABLES LIKE 'calls_dlq'"):
        return q("SELECT COUNT(*) FROM calls_dlq")[0][0]
    return 0


def run_stage(n, tag):
    cleanup()
    dlq_before = _dlq_count()
    with tempfile.NamedTemporaryFile('w', suffix='.py', delete=False,
                                     encoding='utf-8') as f:
        f.write('import os\n' + PUBLISHER)
        pub_path = f.name
    try:
        # Имя контейнера динамическое (scc-app_call-N при scale>1).
        r = sh(['docker', 'ps', '--filter', 'name=scc-app_call',
                '--format', '{{.Names}}'], timeout=30)
        call_c = r.stdout.strip().splitlines()[0]
        sh(['docker', 'cp', pub_path, f'{call_c}:/tmp/bench_pub.py'])
        r = sh(['docker', 'exec', call_c, 'python', '/tmp/bench_pub.py',
                str(n), tag], timeout=120)
    finally:
        os.unlink(pub_path)
    if r.returncode != 0:
        print('  ПАБЛИШЕР УПАЛ:', (r.stderr or '')[-500:])
        return None
    parsed = json.loads(r.stdout.strip().splitlines()[-1])
    t0 = parsed['t0']
    sent_ts = {i: ts for i, ts in parsed['sent']}

    # Ждём, пока все N строк появятся в calls (максимум 120 c), и запоминаем
    # момент ПЕРВОГО появления каждой строки — это честная задержка конвейера
    # «публикация Hangup -> строка в БД», а не длительность самого звонка.
    deadline = time.time() + 120
    arrived = {}
    first_seen = {}
    while time.time() < deadline and len(arrived) < n:
        rows = q("SELECT caller, call_start, call_end, record_file FROM calls "
                 "WHERE tenant_id=%s", (TENANT,))
        for caller, start, end, rec in rows:
            i = int(caller[-6:])
            if i not in arrived:
                arrived[i] = (start, end, rec)
                first_seen[i] = time.time()
        if len(arrived) < n:
            time.sleep(0.2)

    # Задержка конвейера: от отправки Hangup паблишером до появления строки.
    lat = sorted(max(first_seen[i] - sent_ts.get(i, t0), 0.0)
                 for i in arrived)

    def pct(p):
        return lat[min(len(lat) - 1, int(len(lat) * p))] if lat else 0

    wall = max(time.time() - t0, 0.001)
    with_end = sum(1 for s, e, r in arrived.values() if e is not None)
    return {
        'n': n, 'arrived': len(arrived), 'lost': n - len(arrived),
        'with_end': with_end, 'rps': round(len(arrived) / wall, 1),
        'p50': round(pct(0.5), 2), 'p95': round(pct(0.95), 2),
        'p99': round(pct(0.99), 2), 'dlq': _dlq_count() - dlq_before,
    }


def main():
    print('Нагрузочный тест конвейера одновременных звонков')
    print('tenant=%s, ступени: %s' % (TENANT, STAGES))
    results = []
    for n in STAGES:
        tag = 'bench%d' % int(time.time())
        print('--- ступень: %d одновременных звонков ---' % n)
        r = run_stage(n, tag)
        if r is None:
            continue
        results.append(r)
        print('  записано: {arrived}/{n}  потерь: {lost}  с call_end: {with_end}'
              '  dlq: {dlq}'.format(**r))
        print('  скорость: {rps} звонков/сек  задержка p50={p50}s p95={p95}s '
              'p99={p99}s'.format(**r))
    print('\n=== ИТОГ ===')
    clean = [r for r in results if r['lost'] == 0 and r['dlq'] == 0]
    if clean:
        print('Конфигурация держит %d одновременных звонков без потерь '
              '(p95=%.2fs).' % (clean[-1]['n'], clean[-1]['p95']))
    else:
        print('Потери/DLQ уже на первой ступени — конвейер не справляется, '
              'смотрите логи app_call/app_db.')
    q("DELETE FROM calls WHERE tenant_id=%s", (TENANT,))


if __name__ == '__main__':
    main()
