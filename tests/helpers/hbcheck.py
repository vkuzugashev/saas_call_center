"""Самопроверка выражения healthcheck из services/compose.yaml (x-heartbeat).

Прогоняет ровно тот python-код, который compose выполняет внутри контейнера,
на пяти состояниях ключа scc:health:<сервис>. Старая проверка («ключ есть»)
на случаях degraded и битый JSON давала healthy; новая обязана давать unhealthy.

Запуск: docker cp var/hbcheck.py scc-app_ami:/tmp/ && docker exec scc-app_ami python /tmp/hbcheck.py
"""
import json
import os

import redis

R = redis.Redis(host=os.environ.get('REDIS_HOST', 'redis'))
KEY = 'scc:health:app_ami'

# Ровно то выражение, что в compose (x-heartbeat -> test).
CHECK = ("import os,redis,json;v=redis.Redis(host=os.environ.get('REDIS_HOST','redis'))"
         ".get('scc:health:'+os.environ['SERVICE_NAME']);exit(0 if (json.loads(v) if v else {})"
         ".get('status') in ('ok','disabled') else 1)")

CASES = [
    ('ok',        json.dumps({'status': 'ok'}),                      0),
    ('disabled',  json.dumps({'status': 'disabled'}),                 0),
    ('degraded',  json.dumps({'status': 'degraded'}),                 1),
    ('down',      json.dumps({'status': 'down'}),                     1),
    ('нет ключа', None,                                              1),
    ('битый JSON', '{status: ok',                                     1),
]

fails = 0
for name, value, want in CASES:
    if value is None:
        R.delete(KEY)
    else:
        R.set(KEY, value, ex=30)
    code = os.system(f'SERVICE_NAME=app_ami python -c "{CHECK}" >/dev/null 2>&1')
    got = 1 if code != 0 else 0
    tag = 'PASS' if got == want else 'FAIL'
    if got != want:
        fails += 1
    print(f'  [{tag}] {name:10s} ожидание={"unhealthy" if want else "healthy  ":9s} '
          f'получено={"unhealthy" if got else "healthy"}')

# Не оставляем стек с подставным heartbeat: пишем то, что скажет сам сервис.
R.delete(KEY)
print('проблем:', fails)
raise SystemExit(1 if fails else 0)
