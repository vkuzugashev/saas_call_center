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

from models.model import db, table_users, table_contacts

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

AMQP_URL = os.environ.get('AMQP_URL') or f'amqp://guest:guest@{RABBIT_HOST}/'

logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

# websocket -> tenant_id
clients = {}
lock = asyncio.Lock()
_counters = {'broadcast': 0, 'rejected_ws': 0, 'last_event': 0.0}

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
        return None

    _cache_store(key, contact, now)
    return contact


def get_default_client_info(msisdn):
    return {'msisdn': msisdn, 'client_id': 'Неизвестный номер', 'contracts': ()}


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
        if event['event'] != 'DialBegin':
            return

        params = event['params']
        tenant_id = params.get('tenant_id')
        if not tenant_id:
            logger.warning('DialBegin без tenant_id — никому не рассылаем')
            return

        _counters['last_event'] = time.time()
        caller = params['CallerIDNum']
        contact = get_contact_info(tenant_id, caller)
        if contact is None:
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
            'last_event': _counters['last_event'],
            'ts': time.time(),
        }
        try:
            client.set(HEALTH_KEY, json.dumps(payload), ex=HEALTH_TTL)
        except Exception as exc:
            logger.error(f'Не удалось записать heartbeat: {exc}')
        await asyncio.sleep(HEALTH_INTERVAL)


async def main():
    await asyncio.gather(producer(), consummer(), heartbeat())


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info('Interrupted')
        try:
            sys.exit(0)
        except SystemExit:
            os._exit(0)


