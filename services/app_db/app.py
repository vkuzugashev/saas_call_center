"""app_db — потребитель очереди `calls`: пишет звонок в партиционированную
таблицу calls.

Правило изоляции (ТЗ п.3): сообщение БЕЗ tenant_id отклоняется, а не пишется
молча в 'system'. Тело отклонённого сообщения сохраняется в calls_dlq —
иначе потерянный звонок неотличим от звонка, которого не было.
"""

import logging
import os
import json
import sys
import threading
import time
from datetime import datetime

import pika
import redis
from dotenv import load_dotenv

from models.model import (db, table_calls, table_calls_dlq, table_users,
                          table_contacts)

load_dotenv()

LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO')
RABBIT_HOST = os.environ.get('RABBIT_HOST', 'rabbitmq')
RABBIT_PORT = int(os.environ.get('RABBIT_PORT', '5672'))
RABBIT_CALLS_QUEUE = os.environ.get('RABBIT_CALLS_QUEUE', 'calls')

REDIS_HOST = os.environ.get('REDIS_HOST', 'redis')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))

SERVICE_NAME = 'app_db'
HEALTH_KEY = f'scc:health:{SERVICE_NAME}'
HEALTH_TTL = 30
HEALTH_INTERVAL = 10
INSERT_ATTEMPTS = 3

logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

_counters = {'stored': 0, 'rejected': 0, 'last_ok': 0.0, 'db_down': False}


def _iso(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        logger.warning(f'Не разобрал дату: {value!r}')
        return None


# ------------------------------------------------------------------ отклонение
def save_to_dlq(reason, body):
    try:
        with db.begin() as conn:
            conn.execute(table_calls_dlq.insert().values(
                reason=reason[:255],
                body=body.decode('utf-8', 'replace') if isinstance(body, bytes) else str(body),
                created_at=datetime.now()))
        logger.error(f'Сообщение помещено в calls_dlq ({reason})')
    except Exception as exc:
        # Если и DLQ недоступна — БД лежит, смысла в этом сообщении нет,
        # оно всё равно не запишется. Логируем и отпускаем.
        logger.error(f'Не удалось записать в calls_dlq: {exc}')


# --------------------------------------------------------------------- звонок
def store_to_db(call):
    """True — записано. False — DB отвалился после INSERT_ATTEMPTS попыток."""
    values = dict(
        tenant_id=call['tenant_id'],
        caller=call.get('caller'),
        callee=call.get('callee'),
        caller_id=call.get('caller_id'),
        callee_id=call.get('callee_id'),
        contact_id=call.get('contact_id'),
        call_start=_iso(call.get('start')),
        call_end=_iso(call.get('end')),
        call_status=call.get('call_status'),
        record_file=call.get('record_file'),
        transcription_status=0,
    )
    for attempt in range(1, INSERT_ATTEMPTS + 1):
        try:
            with db.begin() as conn:
                conn.execute(table_calls.insert().values(**values))
            _counters['db_down'] = False
            logger.info(f"Call stored, tenant={call['tenant_id']}, "
                        f"caller={values['caller']}, callee={values['callee']}")
            return True
        except Exception as exc:
            _counters['db_down'] = True
            logger.error(f'Call fail store to db (attempt {attempt}): {exc}')
            if attempt < INSERT_ATTEMPTS:
                time.sleep(attempt)
    return False


def store_contact_to_db(call):
    """Контакт заводится в границах tenant-а (ТЗ п.9) и возвращает его id.

    Дедупликация по (tenant_id, phone), а не по phone: один и тот же номер
    может звонить в пятьдесят компаний и это пять разных контактов.

    Возвращает id контакта (существующего или только что созданного), чтобы
    звонок был с ним связан: без contact_id журнал не знает, ЧЕЙ это звонок, и
    экран «История клиента» собирается отдельным запросом по номеру.

    Правка А: незнакомый номер, позвонивший сам, — это ЛИД, а не «контакт».
    Отличать его от загруженного CSV нужно хотя бы для приёмки п.14.
    """
    phone = call.get('caller')
    tenant_id = call['tenant_id']
    if not phone:
        return None
    try:
        with db.begin() as conn:
            # Поиск оператора тоже обязан быть внутри tenant-а: без tenant_id в
            # условии оператор компании «А» молча подавлял создание контакта для
            # компании «Б», если у них совпадал номер.
            operator = conn.execute(
                table_users.select().where(
                    table_users.c.phone == phone,
                    table_users.c.tenant_id == tenant_id)
            ).fetchone()
            if operator:
                return None

            existing = conn.execute(
                table_contacts.select().where(
                    table_contacts.c.tenant_id == tenant_id,
                    table_contacts.c.phone == phone)
            ).fetchone()
            if existing:
                return existing[0]

            result = conn.execute(table_contacts.insert().values(
                tenant_id=tenant_id,
                phone=phone,
                name='новый контакт',
                contact_type='lead',
                source='auto',
                created_at=datetime.now(),
                updated_at=datetime.now()))
            contact_id = result.inserted_primary_key[0]
            logger.info(f'Lead stored, tenant={tenant_id}, phone={phone}, '
                        f'contact_id={contact_id}')
            return contact_id
    except Exception as exc:
        logger.error(f'Contact fail store to db, {call}: {exc}')
        return None


# ---------------------------------------------------------------------- amqp
def callback(ch, method, properties, body):
    logger.info(f'Received call {body}')

    try:
        call = json.loads(body)
    except Exception as exc:
        save_to_dlq(f'unparsable json: {exc}', body)
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        _counters['rejected'] += 1
        return

    if not call.get('tenant_id'):
        # ГЛАВНОЕ ПРАВИЛО ИЗОЛЯЦИИ: без tenant_id не пишем.
        save_to_dlq('missing tenant_id', body)
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        _counters['rejected'] += 1
        logger.error(f'Отклонено: в сообщении нет tenant_id, {body}')
        return

    # Контакт заводится ДО записи звонка: contact_id — часть строки calls, а не
    # последующая правка. Потерять звонок из-за того, что не создался контакт,
    # хуже, чем потерять contact_id, поэтому store_contact_to_db не бросает.
    call['contact_id'] = store_contact_to_db(call)

    if not store_to_db(call):
        # БД недоступна — переотправка в голову очереди устроила бы горячую
        # петлю, поэтому тело сохраняется в calls_dlq и отпускается.
        save_to_dlq('db unavailable after retries', body)
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        _counters['rejected'] += 1
        return

    ch.basic_ack(delivery_tag=method.delivery_tag)
    _counters['stored'] += 1
    _counters['last_ok'] = time.time()


# ----------------------------------------------------------------- heartbeat
def _heartbeat_loop():
    client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT)
    while True:
        # 'degraded' = процесс жив, но пишет в никуда (MariaDB отвалилась на
        # последней попытке INSERT). Именно это app_pm никогда не показывал:
        # он видел только «процесс не запущен».
        status = 'degraded' if _counters['db_down'] else 'ok'
        payload = {
            'status': status,
            'stored': _counters['stored'],
            'rejected': _counters['rejected'],
            'last_ok': _counters['last_ok'],
            'ts': time.time(),
        }
        try:
            client.set(HEALTH_KEY, json.dumps(payload), ex=HEALTH_TTL)
        except Exception as exc:
            logger.error(f'Не удалось записать heartbeat: {exc}')
        time.sleep(HEALTH_INTERVAL)


def run():
    threading.Thread(target=_heartbeat_loop, daemon=True).start()

    while True:
        try:
            connection = pika.BlockingConnection(
                pika.ConnectionParameters(host=RABBIT_HOST, port=RABBIT_PORT))
            channel = connection.channel()
            channel.queue_declare(queue=RABBIT_CALLS_QUEUE)
            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=RABBIT_CALLS_QUEUE, auto_ack=False,
                                  on_message_callback=callback)
            logger.info('Waiting for messages. To exit press CTRL+C')
            channel.start_consuming()
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            logger.error(f'RabbitMQ недоступен: {exc}, повтор через 5 сек')
            time.sleep(5)


if __name__ == '__main__':
    try:
        run()
    except KeyboardInterrupt:
        print('Interrupted')
        try:
            sys.exit(0)
        except SystemExit:
            os._exit(0)

