"""Инвалидация кэша карт tenant-ов в app_ami.

app_ami кэширует tenant_did_map / tenant_extensions / tenant_context_map с TTL,
чтобы не ходить в БД на каждое AMI-событие. Без этого сообщения новый номер,
добавленный в консоли, начинал бы определяться в журнале только через TTL:
звонок уже прошёл, а tenant_id у него — None, и app_db отправил его в
calls_dlq. Пауза между действием клиента и появлением события — ровно тот
класс ошибки, который ТЗ п.12 называет «изоляция сломана молча».

Публикация не обязана быть надёжной: при недоступном Redis карта обновится по
TTL, поэтому ошибку ловим и пишем в лог, но не откатываем сохранённые данные.
"""

import json
import logging
import os
import time

import redis

logger = logging.getLogger('notify')

REDIS_HOST = os.getenv('REDIS_HOST', 'redis')
REDIS_PORT = int(os.getenv('REDIS_PORT', '6379'))
MAP_DIRTY_CHANNEL = os.getenv('TENANT_MAP_DIRTY_CHANNEL',
                              'scc:tenant_map_dirty')


def maps_changed(reason):
    try:
        redis.Redis(host=REDIS_HOST, port=REDIS_PORT,
                    socket_connect_timeout=2).publish(
            MAP_DIRTY_CHANNEL,
            json.dumps({'by': 'app_client', 'reason': reason,
                        'ts': time.time()}))
        return True
    except Exception as exc:
        logger.warning(f'не удалось опубликовать {MAP_DIRTY_CHANNEL}: {exc}')
        return False
