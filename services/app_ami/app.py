"""app_ami — мост Asterisk AMI -> RabbitMQ.

Две вещи добавлены сверх исходной версии (ТЗ п.3, п.4):

1. tenant_id в каждом событии. Берётся НЕ из имени канала целиком (там хвост
   "-00000003" меняется при переподключении) и НЕ только из Context.

   Почему одного Context мало. В варианте «наполняет» (ТЗ п.10) у всех компаний
   ОДИН контекст tenant-internal — иначе диалплан размножается по числу
   компаний. Значит Context -> tenant_id перестаёт быть функцией: один контекст
   дал бы одну компанию, и звонки всех остальных молча легли бы в её журнал.
   ТЗ п.12 предупреждает ровно об этом («изоляция сломана молча»), просто
   предполагал контекст на компанию.

   Порядок, тот же, что у диалплана в func_odbc.conf:
     a) вход с транка (Context=from-pstn): DID из Exten -> tenant_did_map;
     b) любой канал компании: endpoint из имени канала -> tenant_extensions;
     c) общий Context -> tenant_context_map (legacy-контексты одиночной АТС).
   Ничего не подошло -> tenant_id = None, app_db отклонит сообщение в
   calls_dlq. Подставлять 'system' нельзя: чужой звонок попал бы в чужой журнал.

2. Heartbeat в Redis. app_pm, который "следил" за сервисами, удалён;
   состояние пишет сам сервис, а консоль читает.
"""

import logging
import hashlib
import queue
import threading
import time
import os
import json
import re

import pika
import redis
import pymysql
from dotenv import load_dotenv
from asterisk.ami import AMIClient, SimpleAction

load_dotenv()

LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO')
ASTERISK_HOST = os.environ.get('ASTERISK_HOST')
ASTERISK_PORT = int(os.environ.get('ASTERISK_PORT', '5038'))
ASTERISK_USER = os.environ.get('ASTERISK_USER')
ASTERISK_PWD = os.environ.get('ASTERISK_PWD')
RABBIT_HOST = os.environ.get('RABBIT_HOST', 'localhost')
RABBIT_PORT = int(os.environ.get('RABBIT_PORT', '5672'))
RABBIT_EVENTS_EXCHANGE = os.environ.get('RABBIT_EVENTS_EXCHANGE', 'events')
# Шардированный direct exchange для app_call: издатель сам считает
# md5(uniqueid) % N и публикует в очередь app_call-<шард>. Детерминированно:
# один звонок — всегда одна очередь, порядок событий сохраняется при любых
# рестартах. APP_CALL_SHARDS должно совпадать с числом реплик app_call
# (compose APP_CALL_REPLICAS); менять N на лету нельзя.
RABBIT_EVENTS_DIRECT_EXCHANGE = os.environ.get(
    'RABBIT_EVENTS_DIRECT_EXCHANGE', 'events_direct')
APP_CALL_SHARDS = int(os.environ.get('APP_CALL_SHARDS', '3'))

DB_HOST = os.environ.get('DB_HOST', 'mariadb')
DB_PORT = int(os.environ.get('DB_PORT', '3306'))
DB_USER = os.environ.get('DB_USER', os.environ.get('DB_USERNAME', 'root'))
DB_PWD = os.environ.get('DB_PWD', '')
DB_NAME = os.environ.get('DB_NAME', 'call_center')

REDIS_HOST = os.environ.get('REDIS_HOST', 'redis')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))

SERVICE_NAME = 'app_ami'
HEALTH_KEY = f'scc:health:{SERVICE_NAME}'
HEALTH_TTL = 30
HEALTH_INTERVAL = 10
MAP_TTL = int(os.environ.get('TENANT_MAP_TTL', '60'))
# Проверка живости AMI и пауза перед переподключением. Ping, а не «сокет открыт»:
# после рестарта Asterisk сокет остаётся «наш», но мёртв, и единственное, что это
# показывает, — отсутствие ответа на Action.
AMI_PING_INTERVAL = int(os.environ.get('AMI_PING_INTERVAL', '10'))
AMI_RETRY_INTERVAL = int(os.environ.get('AMI_RETRY_INTERVAL', '3'))
MAP_DIRTY_CHANNEL = os.environ.get('TENANT_MAP_DIRTY_CHANNEL',
                                   'scc:tenant_map_dirty')

# Контекст входа с транка: единственный, где Exten — городской номер (DID).
PSTN_CONTEXTS = {'from-pstn'}

logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

# Newchannel добавлен намеренно: он приходит раньше всех и даёт Context для
# каналов, которые вообще не доходят до Dial (входящий в несуществующий
# экстеншен). Без него такие звонки остаются без tenant_id.
# Про DialBegin заблуждение, стоившее журналу всех живых записей: поля Context
# у него НЕТ — есть DestContext/DestChannel/DestExten, и resolve_tenant обязан
# смотреть оба набора.
# Reload — не для журнала звонков, а для приёмки п.12: единственный достоверный
# способ узнать, что Asterisk перезагрузил конфигурацию. CLI «core show reloads»
# в Asterisk 22 отсутствует, а в лог такие строки не пишут (logger.conf берёт
# только notice,warning,error, reload — это verbose). Событие публикуется в
# events как обычное, app_call и app_new_call его игнорируют по имени.
EVENT_WHITELIST = ['Newchannel', 'DialBegin', 'DialEnd', 'Hangup', 'VarSet',
                   'Reload']

# PJSIP/akme-2001-00000009 -> akme-2001. Хвост после последнего дефиса —
# uniqueid канала, он меняется при переподключении; имя endpoint-а — нет.
_CHANNEL_EP = re.compile(r'^PJSIP/(?P<ep>.+?)(?:-[0-9a-f]{6,8})?$')

# Три кэша, обновляются одним кадром (_load_maps): разно Timing между ними
# дал бы звонок, опознанный по устаревшей карте DID при свежей карте номеров.
_maps = {'ctx': {}, 'did': {}, 'ep': {}, 'expires_at': 0.0}
_map_lock = threading.Lock()
# single-flight: один поток грузит карты, остальные не ждут и не дублируют
# запрос к MariaDB (раньше pubsub-поток и ридер AMI могли грузить параллельно).
_refreshing = False
_counters = {'resolved': 0, 'unresolved': 0, 'refreshes': 0, 'reload': 0,
             'ami_reconnects': 0, 'published': 0, 'dropped': 0}
_state = {'ami_connected': False, 'rabbit_connected': False, 'last_event': 0.0}
# Владеет супервизор (_ami_supervisor); None означает «подключения нет», а не
# «подключение есть, но мы не знаем» — именно это различие и отсутствовало,
# пока ami_connected ставился один раз при старте и больше не менялся.
_ami_client = None

# Развязка ридера AMI и публикации в Rabbit. asterisk-ami вызывает
# event_listener В ПОТОКЕ-РИДЕРЕ сокета: любой блокирующий вызов там
# (basic_publish, pymysql, лог) останавливает чтение AMI, TCP-буфер Asterisk
# для manager-сессии заполняется, и поток событий встаёт целиком — при burst
# 200+ одновременных звонков это выглядело как «сессия жива, событий нет,
# навсегда», лечилось только рестартом. Теперь ридер лишь кладёт событие в
# ограниченную очередь, отдельный поток-издатель владеет pika-соединением
# (BlockingConnection не thread-safe: публиковать из чужого потока — deadlock).
# При переполнении очереди теряем ХВОСТ burst'а со счётчиком, а не весь поток.
EVENT_QUEUE_MAX = int(os.environ.get('AMI_EVENT_QUEUE_MAX', '10000'))
_event_queue = queue.Queue(maxsize=EVENT_QUEUE_MAX)


def channel_endpoint(channel):
    """Имя PJSIP-эндпоинта из имени канала. None, если канал не от endpoint-а."""
    if not channel:
        return None
    m = _CHANNEL_EP.match(channel)
    return m.group('ep') if m else None


# ------------------------------------------------------------------ tenant maps
def _fetch_pairs(cur, sql):
    cur.execute(sql)
    return {row[0]: row[1] for row in cur.fetchall()}


def _load_maps():
    conn = pymysql.connect(host=DB_HOST, port=DB_PORT, user=DB_USER,
                           password=DB_PWD, database=DB_NAME,
                           connect_timeout=5, read_timeout=5)
    try:
        with conn.cursor() as cur:
            ctx = _fetch_pairs(
                cur, 'SELECT context, tenant_id FROM tenant_context_map')
            did = _fetch_pairs(
                cur, 'SELECT did, tenant_id FROM tenant_did_map')
            # is_trunk=1 тоже берём: транковый канал принадлежит компании, и по
            # нему определяется входящий звонок, когда DID ещё не занесён.
            ep = _fetch_pairs(
                cur, 'SELECT endpoint_id, tenant_id FROM tenant_extensions')
        return ctx, did, ep
    finally:
        conn.close()


def _refresh(force=False):
    global _refreshing
    now = time.time()
    with _map_lock:
        if not force and _maps['expires_at'] > now:
            return
        if _refreshing:
            # Кто-то уже грузит карты — используем текущий словарь, второй
            # параллельный _load_maps (pubsub-поток + ридер) не нужен.
            return
        _refreshing = True
    try:
        ctx, did, ep = _load_maps()
    except Exception as exc:
        logger.error(f'не удалось обновить карты tenant-ов: {exc}')
        # При рестарте MariaDB не устраиваем шторм запросов на каждом событии,
        # но и пустоту не запоминаем надолго — иначе изоляция «починится»
        # только через TTL.
        with _map_lock:
            _maps['expires_at'] = now + 5
            _refreshing = False
        return
    with _map_lock:
        _maps['ctx'], _maps['did'], _maps['ep'] = ctx, did, ep
        _maps['expires_at'] = time.time() + MAP_TTL
        _refreshing = False
        _counters['refreshes'] += 1
    logger.info(f'карты tenant-ов обновлены: contexts={len(ctx)} '
                f'dids={len(did)} endpoints={len(ep)}')


def _invalidate(_msg=None):
    """app_signup/консоль публикуют после INSERT — не ждём TTL."""
    _refresh(force=True)


def resolve_tenant(params):
    """Событие AMI -> tenant_id. None, если компания не опознана.

    Порядок совпадает с диалпланом (func_odbc.conf), чтобы AMI и Asterisk не
    разошлись в том, кому принадлежит звонок.
    """
    context = params.get('Context') or params.get('DestContext')
    exten = params.get('Exten') or params.get('DestExten')
    # У DialBegin/DialEnd канала с именем Channel НЕТ вообще: Asterisk кладёт всё
    # в Dest* (DestChannel, DestContext, DestExten, DestTenantid). Прежний код
    # смотрел только на Channel/Context/Exten, поэтому каждое DialBegin уходило с
    # tenant_id=None, app_new_call отбрасывал его как «никому не адресовано», и
    # журнал не получал НИ ОДНОЙ живой записи — только засеянные initdb.
    ep = channel_endpoint(params.get('Channel') or params.get('DestChannel'))

    _refresh()
    with _map_lock:
        # a) вход с транка: DID первее всего остального
        if context in PSTN_CONTEXTS and exten:
            tenant_id = _maps['did'].get(exten)
            if tenant_id:
                _counters['resolved'] += 1
                return tenant_id
        # b) канал компании: endpoint -> tenant_extensions
        if ep:
            tenant_id = _maps['ep'].get(ep)
            if tenant_id:
                _counters['resolved'] += 1
                return tenant_id
        # c) общий контекст (legacy-контексты одиночной АТС)
        if context:
            tenant_id = _maps['ctx'].get(context)
            if tenant_id:
                _counters['resolved'] += 1
                return tenant_id

    _counters['unresolved'] += 1
    logger.warning(f'tenant не определён: Context={context!r} Exten={exten!r} '
                   f'Channel={params.get("Channel") or params.get("DestChannel")!r}')
    return None



# -------------------------------------------------------------------- rabbitmq
def setup_rabbitmq():
    global connection, channel
    connection = pika.BlockingConnection(
        pika.ConnectionParameters(RABBIT_HOST, port=RABBIT_PORT))
    channel = connection.channel()
    channel.exchange_declare(exchange=RABBIT_EVENTS_EXCHANGE, exchange_type='fanout')
    # Direct exchange для app_call: routing key = имя шард-очереди
    # app_call-<md5(uniqueid) % N>. Все события одного звонка — в одну
    # очередь с одним консумером: порядок событий звонка гарантирован.
    channel.exchange_declare(exchange=RABBIT_EVENTS_DIRECT_EXCHANGE,
                             exchange_type='direct')
    _state['rabbit_connected'] = True


def publish_event(event):
    params = dict(event.keys)
    tenant_id = resolve_tenant(params)
    if tenant_id:
        params['tenant_id'] = tenant_id
    else:
        # Поле обязано присутствовать: app_db отличает «не опознал» от «не
        # передали» именно по отсутствующему/пустому tenant_id.
        params['tenant_id'] = None
    body = json.dumps({'event': event.name, 'params': params}, default=str)
    # Fanout — всем остальным слушателям (app_new_call и т.д.); direct-
    # обменник — app_call: routing key = имя шард-очереди, вычисленное
    # детерминированно из uniqueid. Все события одного звонка — в одну
    # очередь с одним консумером: порядок внутри звонка гарантирован.
    call_id = params.get('Uniqueid') or params.get('Linkedid') or ''
    route_key = f'app_call-{int(hashlib.md5(call_id.encode()).hexdigest(), 16) % APP_CALL_SHARDS}' if call_id else ''

    try:
        channel.basic_publish(exchange=RABBIT_EVENTS_EXCHANGE,
                              routing_key='', body=body)
        channel.basic_publish(exchange=RABBIT_EVENTS_DIRECT_EXCHANGE,
                              routing_key=route_key, body=body)
        # Короткая строка: полный дамп параметров на каждый VarSet при burst
        # в тысячи событий за секунды сам по себе подпирает поток-издатель
        # (синхронная запись в docker json-file лог). Полный дамп — на DEBUG.
        logger.info(f'Sent {event.name} tenant_id={params["tenant_id"]} '
                    f'uid={call_id}')
        _counters['published'] += 1
    except pika.exceptions.AMQPError as exc:
        logger.error(f'Ошибка публикации в RabbitMQ: {exc}')
        _state['rabbit_connected'] = False
        setup_rabbitmq()
        channel.basic_publish(exchange=RABBIT_EVENTS_EXCHANGE,
                              routing_key='', body=body)
        channel.basic_publish(exchange=RABBIT_EVENTS_DIRECT_EXCHANGE,
                              routing_key=route_key, body=body)


def _publisher_loop():
    """Единственный владелец pika-соединения.

    BlockingConnection не thread-safe: раньше basic_publish дёргали из
    потока-ридера asterisk.ami (а соединение создавалось в главном потоке) —
    при burst это deadlock'илось навсегда. Теперь и соединение, и все
    публикации живут в этом потоке; обрыв Rabbit чинится здесь же.
    """
    global channel
    while True:
        try:
            setup_rabbitmq()
            break
        except Exception as exc:
            logger.error(f'RabbitMQ недоступен при старте издателя: {exc}')
            time.sleep(3)
    while True:
        try:
            event = _event_queue.get(timeout=1)
        except queue.Empty:
            continue
        try:
            publish_event(event)
        except Exception as exc:
            # RabbitMQ лежит — событие теряем, но поток-издатель жив,
            # ридер AMI не блокируется, остальные события продолжают идти.
            logger.error(f'Не удалось опубликовать {event.name}: {exc}')


def event_listener(event, **kwargs):
    _state['last_event'] = time.time()
    # Счётчик reload — единственный достоверный источник для пункта 12 приёмки.
    # Раньше там был `asterisk -rx 'core show reloads'`, которого в Asterisk 22
    # не существует: вывод пустой, before = after = 0, пункт проходил всегда.
    # Grep по логу тоже не годится: logger.conf пишет только
    # notice,warning,error, а строки «Reloading ... succeeded» идут в verbose,
    # то есть в messages.log их нет в принципе.
    if event.name == 'Reload':
        _counters['reload'] += 1
        logger.warning(f'Asterisk сделал reload (# {_counters["reload"]}) — см. ТЗ п.11.12')
    logger.debug(f'Принято событие: {event.name}, параметры: {event.keys}')
    try:
        # Только put в очередь: никаких блокирующих вызовов на потоке-ридере.
        _event_queue.put_nowait(event)
    except queue.Full:
        # Очередь переполнена (издатель не успевает за burst): теряем самый
        # старый элемент и кладём свежий — хвост burst'а важнее головы.
        try:
            _event_queue.get_nowait()
            _event_queue.put_nowait(event)
        except (queue.Empty, queue.Full):
            pass
        _counters['dropped'] += 1
        logger.warning(f'очередь событий переполнена, событие {event.name} '
                       f'вытеснило самое старое (dropped={_counters["dropped"]})')


# ------------------------------------------------------------------- heartbeat
def _heartbeat_loop():
    client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT)
    while True:
        healthy = _state['ami_connected'] and _state['rabbit_connected']
        payload = {
            'status': 'ok' if healthy else 'degraded',
            'ami_connected': _state['ami_connected'],
            'rabbit_connected': _state['rabbit_connected'],
            'last_event': _state['last_event'],
            # unresolved > 0 при живых звонках = изоляция дырявая: события
            # уходят в app_db без tenant_id и там падают в calls_dlq.
            'tenant_resolved': _counters['resolved'],
            'tenant_unresolved': _counters['unresolved'],
            'map_refreshes': _counters['refreshes'],
            # Приёмка п.12 читает именно это число до и после операций клиента.
            'reloads': _counters['reload'],
            # Сколько раз AMI отваливался и был поднят заново. Без этой цифры
            # «соединение чинится молча» неотличимо от «никогда не падало», а
            # именно так и выглядела поломка: ami_connected=true, событий нет.
            'ami_reconnects': _counters['ami_reconnects'],
            # Наблюдаемость издателя: растущая очередь/дропы = издатель не
            # успевает за burst'ом, деградация видна в консоли сразу, а не
            # постфактум по пустому журналу.
            'events_published': _counters['published'],
            'events_dropped': _counters['dropped'],
            'events_queued': _event_queue.qsize(),
            'ts': time.time(),
        }
        try:
            client.set(HEALTH_KEY, json.dumps(payload), ex=HEALTH_TTL)
        except Exception as exc:
            logger.error(f'Не удалось записать heartbeat: {exc}')
        time.sleep(HEALTH_INTERVAL)


def _map_invalidation_loop():
    """Подписка на «карты изменились» — регистрация компании не ждёт TTL.

    Отдельный поток, потому что BlockingConnection pub/sub читает блокирующе;
    обрыв Redis не должен ронять AMI-мост — переподключаемся сами.
    """
    while True:
        try:
            client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT)
            pubsub = client.pubsub()
            pubsub.subscribe(MAP_DIRTY_CHANNEL)
            logger.info(f'подписка на {MAP_DIRTY_CHANNEL}')
            for msg in pubsub.listen():
                if msg.get('type') == 'message':
                    _invalidate(msg)
        except Exception as exc:
            logger.error(f'подписка на обновление карт упала: {exc}')
            time.sleep(5)


def _ami_build():
    """Новый AMIClient с зарегистрированными слушателями.

    Именно НОВЫЙ: AutoReconnect из asterisk-ami при обрыве повторяет login() на
    том же сокете, а после рестарта Asterisk сокет мёртв навсегда. На живом
    стенде это выглядело так: ami_connected=true, событий нет, журнал пуст —
    сутки, пока сервис не перезапустят. Проверено: сессия app_ami исчезла из
    «manager show connected» и не вернулась за 30+ минут, хотя AutoReconnect
    «работал».
    """
    client = AMIClient(address=ASTERISK_HOST, port=ASTERISK_PORT,
                       timeout=180, encoding='ascii')
    client.add_event_listener(event_listener, white_list=EVENT_WHITELIST)
    return client


def _ami_login():
    try:
        client = _ami_build()
        future = client.login(username=ASTERISK_USER, secret=ASTERISK_PWD)
        if future.response.is_error():
            logger.error(f'AMI login отклонён: {future.response}')
            return None
        return client
    except Exception as exc:
        logger.error(f'AMI недоступен: {exc}')
        return None


def _ami_ping(client):
    """Не «сокет открыт», а «Asterisk отвечает на Action»."""
    try:
        future = client.send_action(SimpleAction('Ping'))
        resp = future.response
        return resp is not None and not resp.is_error()
    except Exception as exc:
        logger.debug(f'Ping не прошёл: {exc}')
        return False


def _ami_supervisor():
    """Единственный владелец правды о состоянии AMI-соединения."""
    global _ami_client
    while True:
        client = _ami_client
        if client is not None and _ami_ping(client):
            _state['ami_connected'] = True
            time.sleep(AMI_PING_INTERVAL)
            continue
        _state['ami_connected'] = False
        if client is not None:
            _counters['ami_reconnects'] += 1
            logger.warning('AMI не отвечает — поднимаем новое соединение')
            try:
                client.logoff()
            except Exception:
                pass
        _ami_client = _ami_login()
        time.sleep(AMI_RETRY_INTERVAL)


def run():
    logger.info('Starting ...')
    # Rabbit-соединение создаёт и владеет поток-издатель (_publisher_loop):
    # BlockingConnection не thread-safe, публиковать из других потоков нельзя.
    _refresh(force=True)

    global _ami_client
    _ami_client = _ami_login()
    if _ami_client is None:
        # Стартовый отказ не фатален: супервизор продолжит переподключаться, а
        # /health честно покажет degraded, пока AMI не поднимется.
        logger.warning('AMI не поднялся при старте — переподключаемся в фоне')

    threading.Thread(target=_publisher_loop, daemon=True).start()
    threading.Thread(target=_heartbeat_loop, daemon=True).start()
    threading.Thread(target=_map_invalidation_loop, daemon=True).start()
    threading.Thread(target=_ami_supervisor, daemon=True).start()

    logger.info('Started.')

    try:
        while True:
            time.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        _state['ami_connected'] = False
        if _ami_client is not None:
            _ami_client.logoff()
        connection.close()
        logger.info('Stopped')



if __name__ == '__main__':
    run()

