"""app_new_call — всплывающая карточка входящего звонка в браузере оператора.

Исходная версия крутила событие DialBegin на ВСЕ подключённые WebSocket-ы
(`clients = set()`), то есть оператор компании «А» получал ФИО и договоры
клиента компании «Б». Здесь:

  * каждый сокет аутентифицируется HMAC-токеном, который выдала веб-консоль
    знающая tenant_id сессии;
  * broadcast идёт только сокетам того же tenant-а;
  * поиск контакта — только внутри tenant-а;
  * кэш контактов ограничен по размеру и живёт TTL (lru_cache без TTL
    держал результаты навсегда и протекал между номерами).
"""

import sys
import os
import logging
import json
import asyncio
import base64
import hashlib
import hmac
import time

import aiormq
import redis
from websockets import serve
from websockets.exceptions import ConnectionClosed
from sqlalchemy import select
from dotenv import load_dotenv

import urllib.request
import urllib.error

from models.model import db, table_users, table_contacts, table_webhook

load_dotenv()


LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO')
RABBIT_HOST = os.environ.get('RABBIT_HOST', 'rabbitmq')
WEBSOCKET_HOST = os.environ.get('APP_NEW_CALL_WEBSOCKET_HOST', '0.0.0.0')
WEBSOCKET_PORT = int(os.environ.get('APP_NEW_CALL_WEBSOCKET_PORT', '5078'))
RABBIT_EVENTS_EXCHANGE = os.environ.get('RABBIT_EVENTS_EXCHANGE', 'events')
RABBIT_APP_NEW_CALL_EVENTS_QUEUE = os.environ.get(
    'RABBIT_APP_NEW_CALL_EVENTS_QUEUE', 'app_new_call')

# Общий секрет с веб-консолью. Токен подписывается им, поэтому произвольный
# tenant_id в URL подделать нельзя.
WS_AUTH_SECRET = os.environ.get('WS_AUTH_SECRET', '')
WS_TOKEN_TTL = int(os.environ.get('WS_TOKEN_TTL', '43200'))

REDIS_HOST = os.environ.get('REDIS_HOST', 'redis')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))

SERVICE_NAME = 'app_new_call'
HEALTH_KEY = f'scc:health:{SERVICE_NAME}'
HEALTH_TTL = 30
HEALTH_INTERVAL = 10

CONTACT_CACHE_TTL = 60
CONTACT_CACHE_MAX = 5000

# --- исходящий webhook (Правка Г, ТЗ п.9.4) ---------------------------------
WEBHOOK_TIMEOUT = float(os.environ.get('WEBHOOK_TIMEOUT', '5'))
WEBHOOK_ATTEMPTS = int(os.environ.get('WEBHOOK_ATTEMPTS', '3'))
WEBHOOK_BACKOFF = float(os.environ.get('WEBHOOK_BACKOFF', '2'))
# Настройка читается на каждый звонок быть не должна (та же таблица, что и у
# консоли), но и вечно висеть не может: клиент поменял URL — ждать час нельзя.
WEBHOOK_CACHE_TTL = int(os.environ.get('WEBHOOK_CACHE_TTL', '30'))
WEBHOOK_QUEUE_MAX = int(os.environ.get('WEBHOOK_QUEUE_MAX', '1000'))
# Событие -> колонка-флаг в tenant_webhook.
WEBHOOK_FLAGS = {'call_start': 'ev_start', 'call_end': 'ev_end',
                 'missed': 'ev_missed', 'new_lead': 'ev_lead'}

AMQP_URL = os.environ.get('AMQP_URL') or f'amqp://guest:guest@{RABBIT_HOST}/'

logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

# websocket -> tenant_id
clients = {}
lock = asyncio.Lock()
_counters = {'broadcast': 0, 'rejected_ws': 0, 'last_event': 0.0,
             'webhook_sent': 0, 'webhook_failed': 0, 'webhook_dropped': 0}

# Живой ли AMQP-канал. Без этого heartbeat нечем отличить работу от простоя:
# ниже он писал 'status': 'ok' безусловно, то есть сервис выглядел здоровым и
# когда RabbitMQ лежал, и когда WS_AUTH_SECRET пуст (тогда он отклоняет вообще
# все подключения). Ровно тот же класс дефекта, что и в app_call.
_state = {'amqp_connected': False}
_channel = None


# ---------------------------------------------------------------------- токен
def sign_token(tenant_id, ttl=WS_TOKEN_TTL):
    """Вызывается из веб-консоли: tenant выдаётся сессией, а не пользователем."""
    expires = int(time.time()) + ttl
    sig = hmac.new(WS_AUTH_SECRET.encode(), f'{tenant_id}.{expires}'.encode(),
                   hashlib.sha256).hexdigest()[:32]
    return base64.urlsafe_b64encode(f'{tenant_id}.{expires}.{sig}'.encode()).decode()


def verify_token(token):
    if not token or not WS_AUTH_SECRET:
        return None
    try:
        raw = base64.urlsafe_b64decode(token.encode()).decode()
        tenant_id, expires, sig = raw.rsplit('.', 2)
    except Exception:
        return None
    expected = hmac.new(WS_AUTH_SECRET.encode(),
                        f'{tenant_id}.{expires}'.encode(),
                        hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        if int(expires) < time.time():
            return None
    except ValueError:
        return None
    return tenant_id


def request_path(ws):
    """websockets менял API: в новых версиях путь в ws.request.path."""
    request = getattr(ws, 'request', None)
    path = getattr(request, 'path', None) if request is not None else None
    return path or getattr(ws, 'path', '/') or '/'


# -------------------------------------------------------------- кэш контактов
_contact_cache = {}


def _cache_store(key, value, now):
    """Заносит запись, вытесняя устаревшие, а не весь кэш целиком.

    Прежний `_contact_cache.clear()` при переполнении выбрасывал ВСЕ записи:
    на пике (номера из автодозвона, больше CONTACT_CACHE_MAX за TTL) кэш
    схлопывался в ноль и следующий же звонок шёл в БД. Эффект — пила: серия
    попаданий, обвал, снова серия. Вытеснение по порядку вставки (dict её
    держит) убирает и обвал, и нечестность относительно TTL.
    """
    if len(_contact_cache) >= CONTACT_CACHE_MAX:
        expired = [k for k, (_, exp) in _contact_cache.items() if exp <= now]
        for k in expired:
            _contact_cache.pop(k, None)
        while len(_contact_cache) >= CONTACT_CACHE_MAX:
            _contact_cache.pop(next(iter(_contact_cache)), None)
    _contact_cache[key] = (value, now + CONTACT_CACHE_TTL)


def get_contact_info(tenant_id, msisdn):
    """Контакт ищется СТРОГО внутри tenant-а.

    Прежний @lru_cache(maxsize=None) не имел ни TTL, ни предела: записи
    жили до перезапуска процесса, а ключ был только по номеру — то есть
    результат, полученный для одного tenant-а, уезжал другому.
    """
    key = (tenant_id, msisdn)
    now = time.time()
    cached = _contact_cache.get(key)
    if cached and cached[1] > now:
        return cached[0]

    contact = None
    try:
        with db.connect() as conn:
            row = conn.execute(
                select(table_users.c.fio)
                .where(table_users.c.tenant_id == tenant_id,
                       table_users.c.phone == msisdn)
            ).fetchone()
            if row:
                contact = {'msisdn': msisdn, 'client_id': row[0],
                           'is_operator': True, 'contracts': ()}
            else:
                row = conn.execute(
                    select(table_contacts.c.id, table_contacts.c.name,
                           table_contacts.c.tags)
                    .where(table_contacts.c.tenant_id == tenant_id,
                           table_contacts.c.phone == msisdn)
                ).fetchone()
                if row:
                    contact = {'msisdn': msisdn, 'contact_id': row[0],
                               'client_id': row[1], 'contracts': row[2] or ()}
            if contact is None:
                logger.debug(f'Не найден клиент {msisdn} у tenant {tenant_id}')
    except Exception as exc:
        logger.error(f'Ошибка при запросе информации о клиенте: {exc}')
        # False, а не None: None означает «номера нет в справочнике» и по ТЗ
        # заводит лида. Возвращать его при сбое БД значило бы слать клиенту
        # new_lead на каждый звонок, пока БД недоступна.
        return False

    _cache_store(key, contact, now)
    return contact


def get_default_client_info(msisdn):
    return {'msisdn': msisdn, 'client_id': 'Неизвестный номер', 'contracts': ()}


# ------------------------------------------------------------------- webhook
# Настройка читается с TTL, а не на каждое событие: таблица та же, что дергает
# консоль, и на пике автодозвона это был бы запрос к БД на каждый звонок.
_webhook_cache = {}
_webhook_queue = None


def _load_webhook_config(tenant_id):
    """Синхронно. Вызывать только через asyncio.to_thread — иначе запрос встанет
    в единственном event loop и задержит broadcast всем операторам."""
    now = time.time()
    cached = _webhook_cache.get(tenant_id)
    if cached and cached[1] > now:
        return cached[0]
    cfg = None
    try:
        with db.connect() as conn:
            row = conn.execute(
                select(table_webhook.c.url, table_webhook.c.ev_start,
                       table_webhook.c.ev_end, table_webhook.c.ev_missed,
                       table_webhook.c.ev_lead)
                .where(table_webhook.c.tenant_id == tenant_id)
            ).fetchone()
    except Exception as exc:
        # Ошибку не кэшируем: иначе временный сбой БД выключил бы webhook
        # на весь TTL молча.
        logger.error(f'Не удалось прочитать настройку webhook {tenant_id}: {exc}')
        return None
    if row:
        cfg = {'url': row[0] or '', 'ev_start': row[1], 'ev_end': row[2],
               'ev_missed': row[3], 'ev_lead': row[4]}
    if len(_webhook_cache) >= 1000:
        _webhook_cache.pop(next(iter(_webhook_cache)), None)
    _webhook_cache[tenant_id] = (cfg, now + WEBHOOK_CACHE_TTL)
    return cfg


def _post(url, payload):
    req = urllib.request.Request(
        url, data=json.dumps(payload, default=str).encode('utf-8'),
        headers={'Content-Type': 'application/json',
                 'User-Agent': 'scc-app_new_call/1.0'},
        method='POST')
    with urllib.request.urlopen(req, timeout=WEBHOOK_TIMEOUT) as resp:
        return resp.status


async def _deliver(item):
    tenant_id, event, payload = item
    cfg = await asyncio.to_thread(_load_webhook_config, tenant_id)
    if not cfg or not cfg['url']:
        # ТЗ п.9.4: URL пустой -> НИ ОДНОГО POST, а не запрос в пустоту и не
        # 404 в логах. Проверка до обращения к сети, поэтому счётчик sent
        # остаётся честным.
        return
    if not cfg.get(WEBHOOK_FLAGS[event]):
        return
    url = cfg['url']
    body = dict(payload, event=event, tenant_id=tenant_id)
    for attempt in range(1, WEBHOOK_ATTEMPTS + 1):
        try:
            status = await asyncio.to_thread(_post, url, body)
            if 200 <= status < 300:
                _counters['webhook_sent'] += 1
                logger.info(f'webhook {event} tenant={tenant_id} -> {status}')
                return
            logger.warning(f'webhook {event} tenant={tenant_id} вернул {status}')
        except Exception as exc:
            logger.warning(f'webhook {event} tenant={tenant_id}, '
                           f'попытка {attempt}/{WEBHOOK_ATTEMPTS}: {exc}')
        if attempt < WEBHOOK_ATTEMPTS:
            await asyncio.sleep(WEBHOOK_BACKOFF ** attempt)
    _counters['webhook_failed'] += 1
    logger.error(f'webhook {event} tenant={tenant_id} не доставлен '
                 f'после {WEBHOOK_ATTEMPTS} попыток')


async def webhook_worker():
    while True:
        item = await _webhook_queue.get()
        try:
            await _deliver(item)
        except Exception as exc:
            logger.exception(f'webhook worker: {exc}')
        finally:
            _webhook_queue.task_done()


def queue_webhook(tenant_id, event, payload):
    """Ставит событие в очередь. Не блокирует и не бросает наружу: звонок не
    должен зависеть от того, жив ли CRM-эндпоинт клиента."""
    if _webhook_queue is None or event not in WEBHOOK_FLAGS:
        return
    try:
        _webhook_queue.put_nowait((tenant_id, event, payload))
    except asyncio.QueueFull:
        _counters['webhook_dropped'] += 1
        logger.error(f'очередь webhook переполнена — {event} '
                     f'tenant={tenant_id} отброшен')


# ------------------------------------------------------------------- rabbitmq
async def _ack(message):
    """Подтверждает сообщение независимо от результата обработки.

    Было `no_ack=True`: RabbitMQ считает доставленным всё, что ушло в сокет,
    поэтому падение процесса между доставкой и обработкой теряло карточку без
    следа. Но и nack здесь хуже ack: карточка входящего звонка неактуальна через
    секунды, повторная доставка после ребинда подняла бы фантом уже завершившегося
    звонка, а битое сообщение зациклило бы канал. Поэтому всегда ack, а потеря
    видна по логу и счётчикам heartbeat, а не лечится переотправкой.
    """
    if _channel is None:
        return
    try:
        await _channel.basic_ack(message.delivery_tag)
    except Exception as exc:
        logger.error(f'Не удалось подтвердить сообщение: {exc}')


async def handle_incoming_message(message):
    try:
        logger.info(f'Received {message.body}')
        event = json.loads(message.body)
        kind = event.get('event')
        params = event.get('params') or {}
        tenant_id = params.get('tenant_id')
        if not tenant_id:
            # Без компании событие некому адресовать: ни broadcast, ни webhook.
            logger.warning(f'{kind} без tenant_id — никому не рассылаем')
            return

        _counters['last_event'] = time.time()

        if kind == 'DialBegin':
            caller = params.get('CallerIDNum')
            contact = get_contact_info(tenant_id, caller)
            # False = БД не ответила (не путать с None = номера нет).
            lookup_failed = contact is False
            is_new = contact is None
            if is_new and not lookup_failed:
                # ТЗ п.9.1: неизвестный номер сам становится лидом — INSERT
                # автоматически, не «жми добавить». source='auto' — разметка
                # типа (лид→контакт→контрагент) меняется клиентом в консоли.
                try:
                    with db.connect() as conn:
                        conn.execute(table_contacts.insert().values(
                            tenant_id=tenant_id, phone=caller, name=caller,
                            contact_type='lead', source='auto'))
                        conn.commit()
                except Exception as exc:
                    logger.error(f'авто-лид не сохранён tenant={tenant_id} '
                                 f'caller={caller}: {exc}')
            if contact is None or contact is False:
                contact = get_default_client_info(caller)
            contact['tenant_id'] = tenant_id

            text = json.dumps(contact, default=str)
            async with lock:
                targets = [ws for ws, tid in clients.items() if tid == tenant_id]
            for ws in targets:
                try:
                    await ws.send(text)
                except ConnectionClosed:
                    pass
            if targets:
                _counters['broadcast'] += 1
            logger.info(f'broadcast tenant={tenant_id} клиентам={len(targets)}')

            queue_webhook(tenant_id, 'call_start', {
                'caller': caller,
                'callee': (params.get('DialString') or '').replace('PJSIP/', ''),
                'channel': params.get('Channel'),
                'uniqueid': params.get('Uniqueid'),
                'linkedid': params.get('Linkedid'),
                'contact_type': 'lead' if is_new else 'contact',
            })
            if is_new and not lookup_failed:
                queue_webhook(tenant_id, 'new_lead', {'caller': caller})

        elif kind == 'CallEnd':
            # Итог звонка собирает app_call и кладёт в обмен events: только там
            # есть вся цепочка (start, запись, статус ответа).
            status = params.get('call_status')
            payload = {
                'caller': params.get('caller'),
                'callee': params.get('callee'),
                'start': params.get('start'),
                'end': params.get('end'),
                'status': status,
                'record_file': params.get('record_file'),
                'uniqueid': params.get('uniqueid'),
                'direction': params.get('direction'),
            }
            queue_webhook(tenant_id, 'call_end', payload)
            if status == 'missed':
                queue_webhook(tenant_id, 'missed', payload)
    except KeyError as exc:
        logger.error(f"KeyError occurred: {exc}. Event data: {message.body}")
    except json.JSONDecodeError as exc:
        logger.error(f'JSON decoding error: {exc}. Message body: {message.body}')
    except Exception as exc:
        logger.exception(f'Unhandled exception: {exc}')
    finally:
        await _ack(message)


async def consummer():
    global _channel
    logger.debug('Start consuming')
    connection = None
    while True:
        try:
            if connection is None or connection.is_closed:
                connection = await aiormq.connect(AMQP_URL)
                channel = await connection.channel()
                await channel.exchange_declare(exchange=RABBIT_EVENTS_EXCHANGE,
                                               exchange_type='fanout')
                declare_ok = await channel.queue_declare(
                    queue=RABBIT_APP_NEW_CALL_EVENTS_QUEUE)
                await channel.queue_bind(exchange=RABBIT_EVENTS_EXCHANGE,
                                         queue=declare_ok.queue)
                await channel.basic_consume(declare_ok.queue,
                                            handle_incoming_message,
                                            no_ack=False)
                # _channel присваивается только после успешной подписки: ack из
                # мёртвого канала всё равно упал бы, а врать о подключении — нет.
                _channel = channel
                _state['amqp_connected'] = True
                logger.info('Ожидание сообщений.')
            else:
                await asyncio.sleep(10)
        except Exception as exc:
            logger.error(f'Ошибка AMQP-потребителя: {AMQP_URL}, {exc}')
            await asyncio.sleep(10)
            connection = None
            _channel = None
            _state['amqp_connected'] = False


# ----------------------------------------------------------------- websocket
async def websocket_handler(websocket):
    from urllib.parse import urlparse, parse_qs

    token = parse_qs(urlparse(request_path(websocket)).query).get('token', [''])[0]
    tenant_id = verify_token(token)
    if not tenant_id:
        # Молча повесить сокет на сервер и слать всё подряд — ровно та дыра,
        # ради которой вводился tenant_id.
        _counters['rejected_ws'] += 1
        logger.warning(f'WS отклонён без валидного токена: '
                       f'{getattr(websocket, "remote_address", None)}')
        await websocket.close(code=4001, reason='unauthorized')
        return

    clients[websocket] = tenant_id
    logger.info(f'Подключен websocket {websocket.remote_address} '
                f'tenant={tenant_id}')
    try:
        async for message in websocket:
            logger.debug(f'Сообщение из websocket: {message}')
    finally:
        async with lock:
            clients.pop(websocket, None)
        logger.info(f'Удален websocket: {getattr(websocket, "remote_address", None)}')


async def producer():
    wss = None
    while True:
        try:
            if wss is None or not wss.is_serving:
                logger.info('Ожидание сообщений из websocket.')
                wss = await serve(websocket_handler, WEBSOCKET_HOST, WEBSOCKET_PORT)
        except OSError as exc:
            logger.error(f'Ошибка сетевого подключения: {exc}')
        except asyncio.InvalidStateError as exc:
            logger.error(f'Некорректное состояние WebSocket: {exc}')
        except Exception as exc:
            logger.error(f'Необработанная ошибка: {exc}')
        await asyncio.sleep(10)


# ----------------------------------------------------------------- heartbeat
async def heartbeat():
    client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT)
    while True:
        # Сокетов ноль — это не авария (ночью их и не должно быть).
        # degraded = канал AMQP лёг, либо секрет не задан и сервис отклоняет
        # вообще все подключения (молча, счётчик rejected_ws растёт).
        reasons = []
        if not _state['amqp_connected']:
            reasons.append('amqp_down')
        if not WS_AUTH_SECRET:
            reasons.append('no_ws_secret')
        payload = {
            'status': 'degraded' if reasons else 'ok',
            'degraded_reason': ','.join(reasons),
            'amqp_connected': _state['amqp_connected'],
            'clients': len(clients),
            'broadcast': _counters['broadcast'],
            'rejected_ws': _counters['rejected_ws'],
            # Приёмка п.19 смотрит на доставленные POST-ы; dropped отличает
            # «клиент не настроен» от «мы не смогли отправить».
            'webhook_sent': _counters['webhook_sent'],
            'webhook_failed': _counters['webhook_failed'],
            'webhook_dropped': _counters['webhook_dropped'],
            'last_event': _counters['last_event'],
            'ts': time.time(),
        }
        try:
            client.set(HEALTH_KEY, json.dumps(payload), ex=HEALTH_TTL)
        except Exception as exc:
            logger.error(f'Не удалось записать heartbeat: {exc}')
        await asyncio.sleep(HEALTH_INTERVAL)


async def main():
    global _webhook_queue
    _webhook_queue = asyncio.Queue(maxsize=WEBHOOK_QUEUE_MAX)
    await asyncio.gather(producer(), consummer(), heartbeat(), webhook_worker())


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info('Interrupted')
        try:
            sys.exit(0)
        except SystemExit:
            os._exit(0)


