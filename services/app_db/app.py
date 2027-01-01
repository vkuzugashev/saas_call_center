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
# Сколько сообщений consumer может забрать вперёд, пока пишет текущее.
# prefetch=1 означал: ack -> fetch -> write строго последовательно, на 500
# одновременных звонках хвост очереди ждал десятки секунд (bench p95=52s).
PREFETCH = int(os.environ.get('DB_PREFETCH', '10'))

logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

_counters = {'stored': 0, 'rejected': 0, 'last_ok': 0.0, 'db_down': False}
# Уже учтённые heartbeat-ом значения (HINCRBY инкрементирует дельту).
_hb_prev = {'stored': 0, 'rejected': 0}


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
def _find_or_create_contact(conn, call):
    """Контакт в границах tenant-а (ТЗ п.9) на УЖЕ ОТКРЫТОМ соединении.

    Дедупликация по (tenant_id, phone), а не по phone: один и тот же номер
    может звонить в пятьдесят компаний и это пять разных контактов.

    Незнакомый номер, позвонивший сам, — это ЛИД, а не «контакт» (source=auto),
    отличать его от загруженного CSV нужно хотя бы для приёмки п.14.

    Бросает исключение при проблемах с БД — вызывающий код решает, терять ли
    из-за этого сам звонок (нет: звонок пишется без contact_id).
    """
    phone = call.get('caller')
    tenant_id = call['tenant_id']
    if not phone:
        return None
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


def store_call_with_contact(call):
    """Контакт + звонок в ОДНОЙ транзакции.

    Раньше это были два отдельных db.begin(): SELECT контакта, commit,
    INSERT звонка, commit — два round-trip-а и две фиксации на каждый звонок.
    На 500 одновременных звонках это основная статья задержки (bench p95=52s).

    Семантика сохранена: если контакт завести не удалось (упал только он),
    звонок всё равно пишется — второй попыткой без contact_id, как раньше
    store_contact_to_db возвращал None, а звонок сохранялся.
    """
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
    skip_contact = False
    for attempt in range(1, INSERT_ATTEMPTS + 1):
        try:
            with db.begin() as conn:
                if not skip_contact:
                    values['contact_id'] = _find_or_create_contact(conn, call)
                conn.execute(table_calls.insert().values(**values))
            _counters['db_down'] = False
            logger.debug(f"Call stored, tenant={call['tenant_id']}, "
                         f"caller={values['caller']}, callee={values['callee']}")
            return True
        except Exception as exc:
            logger.error(f'Call fail store to db (attempt {attempt}): {exc}')
            # Если упало создание контакта (гонка/дубль) — транзакция
            # откатилась целиком. Повторяем без контакта, чтобы не терять
            # звонок из-за некритичной части; если упал сам INSERT звонка
            # (БД недоступна) — обычный retry.
            if not skip_contact:
                skip_contact = True
                continue
            _counters['db_down'] = True
            if attempt < INSERT_ATTEMPTS:
                time.sleep(attempt)
    return False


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
    logger.debug(f'Received call {body}')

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
    # хуже, чем потерять contact_id, поэтому контакт и звонок пишутся в одной
    # транзакции (store_call_with_contact), а при проблеме только с контактом
    # звонок всё равно сохраняется — без contact_id.
    if not store_call_with_contact(call):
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
# Реплик app_db может быть несколько (compose deploy.replicas), и все они
# пишут ОДИН ключ scc:health:app_db — последний писатель затирал бы счётчики
# соседей. Поэтому аддитивные величины (stored/rejected) копятся в Redis-хэше
# scc:health:app_db:cnt через HINCRBY (каждая реплика — своё поле), а JSON
# heartbeat публикует СУММУ по всем живым репликам. Статус degraded — если
# хотя бы одна реплика сообщала о недоступности БД свежее STALE_SEC.
HEALTH_CNT_KEY = f'{HEALTH_KEY}:cnt'
STALE_SEC = 45


def _heartbeat_loop():
    client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT)
    replica = os.environ.get('HOSTNAME', 'app_db')
    while True:
        try:
            pipe = client.pipeline()
            # Свои поля: счётчики инкрементом, статус — с меткой времени.
            pipe.hincrby(HEALTH_CNT_KEY, f'stored:{replica}',
                         _counters['stored'] - _hb_prev['stored'])
            pipe.hincrby(HEALTH_CNT_KEY, f'rejected:{replica}',
                         _counters['rejected'] - _hb_prev['rejected'])
            _hb_prev['stored'] = _counters['stored']
            _hb_prev['rejected'] = _counters['rejected']
            pipe.hset(HEALTH_CNT_KEY, f'st:{replica}',
                      json.dumps({'down': _counters['db_down'],
                                  'ts': time.time()}))
            pipe.hset(HEALTH_CNT_KEY, f'alive:{replica}', str(time.time()))
            pipe.expire(HEALTH_CNT_KEY, HEALTH_TTL * 6)
            pipe.hgetall(HEALTH_CNT_KEY)
            _, _, _, _, _, all_fields = pipe.execute()
        except Exception as exc:
            logger.error(f'Не удалось записать heartbeat: {exc}')
            time.sleep(HEALTH_INTERVAL)
            continue

        stored = rejected = 0
        degraded = False
        replicas = 0
        now = time.time()
        for field, raw in all_fields.items():
            field = field.decode() if isinstance(field, bytes) else field
            if field.startswith(('stored:', 'rejected:')):
                n = int(raw)
                if field.startswith('stored:'):
                    stored += n
                else:
                    rejected += n
            elif field.startswith('st:'):
                try:
                    st = json.loads(raw)
                except ValueError:
                    continue
                # Поле от умершей реплики старше STALE_SEC не тревожит.
                if st.get('down') and now - st.get('ts', 0) < STALE_SEC:
                    degraded = True
            elif field.startswith('alive:'):
                if now - float(raw) < STALE_SEC:
                    replicas += 1

        payload = {
            'status': 'degraded' if degraded else 'ok',
            'stored': stored,
            'rejected': rejected,
            'replicas': replicas,
            'last_ok': _counters['last_ok'],
            'ts': now,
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
            channel.basic_qos(prefetch_count=PREFETCH)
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

