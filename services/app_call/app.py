"""app_call — события AMI (через RabbitMQ) -> состояние звонка в Redis -> calls.

Ключ записи — Linkedid, а не Uniqueid.

Один звонок = цепочка каналов с общим Linkedid (id первого канала). DialBegin
приходит для ВТОРОЙ ноги (канал оператора) и несёт её Uniqueid, а VarSet с путём
записи приходит для ПЕРВОЙ ноги, на которой MixMonitor и запущен. Прежний код
клал запись по Uniqueid второй ноги, а искал по Linkedid первой: redis_get всегда
None, record_file в calls не заполнялся НИКОГДА. Приёмка п.1 это не ловила — её
фильтр `record_file IS NOT NULL` отбрасывал именно пустые значения, то есть пункт
проходил ложно-зелёно.

Запись создаётся ЛЮБЫМ событием, а не только DialBegin. Порядок событий это
требует: MixMonitor включается Gosub(sub_record) до Dial(), поэтому VarSet
приходит раньше DialBegin. Если бы varset только дополнял существующую запись,
путь к записи терялся бы на ровном месте.
"""

import logging
import pika, sys, os, redis, json, re, requests, time
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO')
RABBIT_HOST = os.environ.get('RABBIT_HOST', 'localhost')
RABBIT_PORT = int(os.environ.get('RABBIT_PORT', '5672'))
REDIS_HOST = os.environ.get('REDIS_HOST', 'localhost')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))
REDIS_KEY_EXPIRE = int(os.environ.get('REDIS_KEY_EXPIRE', '3600'))
CLIENT_INFO_URL = os.environ.get('CLIENT_INFO_URL', "")
RABBIT_EVENTS_EXCHANGE = os.environ.get('RABBIT_EVENTS_EXCHANGE', 'events')
RABBIT_APP_CALL_EVENTS_QUEUE = os.environ.get('RABBIT_APP_CALL_EVENTS_QUEUE', 'events')
RABBIT_CALLS_QUEUE = os.environ.get('RABBIT_CALLS_QUEUE', 'calls')
# Шардированный direct exchange: издатель (app_ami/bench) сам считает
# md5(uniqueid) % N и публикует в очередь app_call-<шард>. Все события одного
# звонка — в одну очередь с ОДНИМ консумером и prefetch=1: порядок событий
# звонка гарантирован детерминированно, без плагина consistent-hash.
# ВАЖНО: APP_CALL_SHARDS должно совпадать с числом реплик app_call (compose
# APP_CALL_REPLICAS); менять N на лету нельзя — звонки переедут между
# очередями и порядок внутри них сломается.
RABBIT_EVENTS_DIRECT_EXCHANGE = os.environ.get(
    'RABBIT_EVENTS_DIRECT_EXCHANGE', 'events_direct')
APP_CALL_SHARDS = int(os.environ.get('APP_CALL_SHARDS', '3'))
# Сколько событий consumer может забрать вперёд, пока обрабатывает текущее.
APP_CALL_PREFETCH = int(os.environ.get('APP_CALL_PREFETCH', '1'))
# Захваченный шард (заполняется в run() через _claim_shard, продлевается
# heartbeat-ом).
_shard = {'i': None}

# Heartbeat состояния (ТЗ п.4): сервис сам пишет своё состояние в Redis,
# консоль читает. app_pm удалён.
SERVICE_NAME = 'app_call'
HEALTH_TTL = 30
HEALTH_INTERVAL = 10


logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)


def uniqueid_to_timestamp(uniqueid):
    """Unix-время из uniqueid канала, None если формата нет.

    Исторически uniqueid = '<epoch>.<seq>', и по первым 10 цифрам восстанавливали
    время начала звонка. Полагаться на это нельзя: re.search возвращает None при
    другом формате, а `None[0]` бросает TypeError внутри callback. При auto_ack
    событие к этому моменту уже снято с очереди — звонок терялся молча.
    """
    if not uniqueid:
        return None
    m = re.search(r'\d{10}', str(uniqueid))
    return int(m.group(0)) if m else None


def call_key(params):
    """Ключ записи звонка: Linkedid, при его отсутствии Uniqueid.

    Dest*-поля обязательны, а не «на всякий случай»: DialBegin несёт только
    DestUniqueid/DestLinkedid (Uniqueid/Linkedid у него отсутствуют в принципе).
    Без этого ключ получался None, событие уходило в «Событие DialBegin без
    Uniqueid/Linkedid», запись в Redis не создавалась, а Hangup отвечал
    «записи по ключу ... нет» — и в calls не попадал НИ ОДИН живой звонок,
    сколько бы их ни было.
    """
    return (params.get('Linkedid') or params.get('Uniqueid')
            or params.get('DestLinkedid') or params.get('DestUniqueid'))


def _now():
    return datetime.now().isoformat()


def get_redis_client():
    pool = redis.ConnectionPool(host=REDIS_HOST, port=REDIS_PORT)
    return redis.Redis(connection_pool=pool)


def redis_get(key):
    r = get_redis_client()
    value = r.get(key)
    logger.debug(f'Get from redis: {key} -> {value}')
    if value is not None:
        return json.loads(value)
    return None


def redis_set(key, value):
    r = get_redis_client()
    str_call = json.dumps(value)
    r.set(key, str_call, ex=REDIS_KEY_EXPIRE)
    logger.debug(f'Stored in redis: {key} -> {str_call}')


def redis_delete(key):
    """Снять запись после публикации.

    Hangup приходит на КАЖДЫЙ канал цепочки: нога оператора завершается, затем
    нога вызывающего. Без удаления ключа один звонок публиковался бы дважды —
    то есть ошибка «record_file никогда» просто сменилась бы ошибкой «дубль
    строки в calls».
    """
    try:
        get_redis_client().delete(key)
    except Exception as exc:
        logger.error(f'Не удалось снять ключ {key}: {exc}')


def get_client_id(msisdn):
    if CLIENT_INFO_URL == "":
        return None
    try:
        response = requests.get(f'{CLIENT_INFO_URL}/{msisdn}', timeout=5)
    except Exception as exc:
        # CRM-мост недоступен: звонок должен быть записан без caller_id,
        # а не потерян. Раньше здесь не было таймаута вовсе.
        logger.error(f'CLIENT_INFO_URL недоступен: {exc}')
        return None
    if response.status_code == 200:
        client_id = json.loads(response.content).get('client_id')
        logger.info(f'Got client_id: {client_id}')
        return client_id
    return None


_EMPTY_CALL = {'uniqueid': None, 'start': None, 'end': None, 'caller': None,
               'callee': None, 'caller_id': None, 'callee_id': None,
               'call_status': None, 'tenant_id': None, 'record_file': None,
               'direction': None}

# Входящий звонок опознаётся по контексту — ровно так же, как это делает
# app_ami, определяя tenant. Иначе Directions пришлось бы выводить из имени
# канала, а оно меняется при переподключении.
PSTN_CONTEXTS = {'from-pstn'}

# Имя PJSIP-эндпоинта из имени канала (хэш-суффикс живой сессии снимается).
_CHANNEL_EP = re.compile(r'^PJSIP/(?P<ep>.+?)(?:-[0-9a-f]{6,8})?$')

def channel_endpoint(channel):
    if not channel:
        return None
    m = _CHANNEL_EP.match(channel)
    return m.group('ep') if m else None

# Внешний номер (куда звонили): 11 цифр, начинается с 7/8 (7999…, 7495…).
# Внутренние экстеншены (2001) и имена endpoint-ов не подходят: для исходящего
# журнал обязан показывать набранный номер, а не первую ногу (PJSIP/<endpoint>),
# иначе /calls/log не содержит цифр, которые набирал оператор (приёмка
# click-to-call: «номер в журнале»).
EXTERNAL_RE = re.compile(r'^[78]\d{10}$')

def direction_of(params):
    return 'inbound' if params.get('Context') in PSTN_CONTEXTS else 'outbound'


def load_call(key):
    """Текущая запись звонка; создаётся первым пришедшим событием."""
    call = redis_get(key)
    if call is None:
        call = dict(_EMPTY_CALL, uniqueid=key)
    return call


def merge_tenant(call, tenant_id):
    """tenant_id проставил app_ami. Не перетираем уже известное."""
    if tenant_id and not call.get('tenant_id'):
        call['tenant_id'] = tenant_id
    return call


def dial_begin(key, caller, callee, start, call_status, tenant_id=None,
               direction=None):
    call = load_call(key)
    if caller:
        call['caller'] = caller
    if callee:
        call['callee'] = callee
    if call.get('caller_id') is None and call.get('caller'):
        call['caller_id'] = get_client_id(call['caller'])
    if start:
        call['start'] = start
    if call_status:
        call['call_status'] = call_status
    if direction:
        call['direction'] = direction
    merge_tenant(call, tenant_id)
    logger.info(f'DialBegin, key={key}, call: {call}')
    redis_set(key, call)


def varset(key, record_file, tenant_id=None):
    call = load_call(key)
    # Храним путь относительно корня статики Asterisk, а не абсолютный путь
    # внутри контейнера: вид записи на tenant,
    # /var/spool/asterisk/recordings/<tenant_id>/<call_id>.wav
    call['record_file'] = (record_file or '').replace('/var/spool/asterisk', '')
    merge_tenant(call, tenant_id)
    logger.info(f'VarSet, key={key}, record_file: {call["record_file"]}')
    redis_set(key, call)


def dial_end(key, call_status):
    call = load_call(key)
    call['call_status'] = call_status
    logger.info(f'DialEnd, key={key}, status={call_status}')
    redis_set(key, call)


def hangup(key, end):
    call = redis_get(key)
    if call is None:
        # Нормально для второго Hangup той же цепочки (ключ снят после
        # публикации) и для канала, по которому события не заводили запись.
        # Порядок событий одного звонка гарантирован x-consistent-hash
        # обменником (routing key = uniqueid): «пустой» Hangup вперёд
        # DialBegin больше невозможен.
        logger.info(f'HangUp: записи по ключу {key} нет — дубль ноги или уже опубликовано')
        return
    if not call.get('caller'):
        # app_db всё равно отклонит строку (caller NOT NULL), а каждая
        # отклонённая строка — это 3 ретрая в app_db и затор очереди calls
        # позади хороших строк. Дубли-«ноги» без DialBegin публикуем молча.
        logger.warning(f'HangUp: у звонка {key} нет caller — не публикуем')
        redis_delete(key)
        return
    answered = call.get('call_status') == 'ANSWER'
    if answered:
        call['end'] = end
    elif call.get('direction') == 'inbound':
        # Правка В: пропущенный — регистрируемая строка журнала, а не «задача».
        # DialStatus (NOANSWER/BUSY/CANCEL) для исходящего сохранён: оператору
        # важно, ПОЧЕМУ не дозвонились. Для входящего ТЗ п.9.2 требует ровно
        # 'missed' — под этот фильтр и колонку в CSV.
        call['call_status'] = 'missed'
    # start обязан быть: call_start — колонка партиционирования и NOT NULL,
    # без неё app_db уронит строку в calls_dlq вместо записи звонка.
    if not call.get('start'):
        call['start'] = call.get('end') or end or _now()
    store_to_queue(call)
    redis_delete(key)
    logger.info(f'HangUp processed, call stored in queue: {call}')


def store_to_queue(call, **kwargs):
    """Итог звонка уходит двумя дорогами, и это не дубль «на всякий случай».

    1. Очередь calls -> app_db -> строка в calls. Это журнал.
    2. Обмен events -> app_new_call -> исходящий webhook (ТЗ п.9.4). Клиенту
       нужен вызов в его CRM в момент завершения звонка, а не строка в нашей БД;
       app_db publish в events не делает, поэтому событие call_end/missed
       существует только потому, что оно уходит отсюда.

    Публикация во вторую дорогу не должна ронять первую: если CRM-приёмник
    клиента лежит или RabbitMQ не примет fanout, звонок всё равно обязан
    попасть в calls.
    """
    body = json.dumps(call)
    with pika.BlockingConnection(
            pika.ConnectionParameters(RABBIT_HOST, port=RABBIT_PORT,
                                      blocked_connection_timeout=5)) as connection:
        channel = connection.channel()
        channel.queue_declare(queue=RABBIT_CALLS_QUEUE)
        channel.basic_publish(exchange='',
                              routing_key=RABBIT_CALLS_QUEUE,
                              body=body)
        try:
            channel.exchange_declare(exchange=RABBIT_EVENTS_EXCHANGE,
                                     exchange_type='fanout')
            channel.basic_publish(exchange=RABBIT_EVENTS_EXCHANGE,
                                  routing_key='',
                                  body=json.dumps({'event': 'CallEnd',
                                                   'params': call}))
        except Exception as exc:
            logger.error(f'CallEnd не ушёл в events (webhook не придёт): {exc}')



def event_parse_and_route(body):
    event = json.loads(body)
    params = event.get('params') or {}
    key = call_key(params)
    tenant_id = params.get('tenant_id')
    if not key:
        logger.warning(f'Событие {event.get("event")} без Uniqueid/Linkedid')
        return

    # Набранный внешний номер живёт не в DialBegin (там DestExten='s' у ноги
    # сотрудника), а в VarSet/Newchannel ПОСЛЕ ответа (Exten=79991234567 в
    # tenant-internal). Для исходящего журнал обязан показывать номер, а не
    # endpoint первой ноги — обновляем callee из Exten/DestExten, пока он не
    # стал внешним. Только существующую строку: VarSet приходит ДО DialBegin
    # (MixMonitor включается раньше Dial()), и создание строки из VarSet
    # оставило бы tenant_id=None → app_db кладёт её в calls_dlq.
    exten = params.get('Exten') or params.get('DestExten')
    if exten and EXTERNAL_RE.match(exten) and direction_of(params) == 'outbound':
        raw = redis_get(key)
        if raw:
            call = json.loads(raw)
            if not EXTERNAL_RE.match(call.get('callee') or ''):
                call['callee'] = exten
                redis_set(key, call)

    if event['event'] == 'DialBegin':
        # начало дозвона
        # Dest*-варианты не «на всякий случай»: у DialBegin нет ни CallerIDNum,
        # ни ChannelStateDesc — есть DestCallerIDNum и DestChannelStateDesc.
        caller = params.get('CallerIDNum') or params.get('DestCallerIDNum')
        callee = (params.get('DialString') or '').replace("PJSIP/", "")
        exten = params.get('Exten') or params.get('DestExten')
        # Журнал: набранный внешний номер первее endpoint-а первой ноги.
        # Первичный источник — app_call_out: номер из тела /originate лежит в
        # Redis (callout_num:<tenant>:<exten>) и известен ДО ответа ноги (нога
        # на транк может вообще не стартовать — номер всё равно в журнале).
        # Fallback ниже — DestExten ноги на транк (после ответа); входящий
        # DID не затирает endpoint: следующая нога (очередь/оператор)
        # перезапишет callee своим DialString (PJSIP/<endpoint>), а DID
        # останется только если ног с endpoint-ом не было.
        if not EXTERNAL_RE.match(callee or ''):
            raw = redis_get(f'callout_num:{callee}')
            if raw is not None:
                # redis_get отдаёт json.loads от значения: setex со строкой
                # превращается в int — приводим обратно к строке перед match.
                raw = raw if isinstance(raw, str) else str(raw)
                if EXTERNAL_RE.match(raw):
                    callee = raw
        if exten and EXTERNAL_RE.match(exten) and not EXTERNAL_RE.match(callee or ''):
            callee = exten
        # CallerIDNum у Originate без CallerID — «<unknown>»: кто звонил —
        # endpoint канала первой ноги (PJSIP/<tenant>-2001-<hash>).
        if not caller or caller == '<unknown>':
            caller = channel_endpoint(params.get('Channel') or params.get('DestChannel'))
        ts = uniqueid_to_timestamp(key)
        # todo конвертация в timestamp с миллисекундами, сейчас отбрасываем
        start = datetime.fromtimestamp(ts).isoformat() if ts else None
        call_status = (params.get('ChannelStateDesc')
                       or params.get('DestChannelStateDesc'))
        if not tenant_id:
            logger.warning(f'DialBegin без tenant_id, '
                           f'Context={params.get("Context")}, key={key}')
        dial_begin(key, caller, callee, start, call_status, tenant_id,
                   direction_of(params))

    elif event['event'] == 'DialEnd' and params.get('DialStatus') in [
            'CANCEL', 'BUSY', 'NOANSWER', 'ANSWER']:
        dial_end(key, params['DialStatus'])

    elif event['event'] == 'Hangup':
        hangup(key, _now())

    elif (event['event'] == 'VarSet'
          and params.get('Variable') == 'MIXMONITOR_FILENAME_SOX'):
        varset(key, params.get('Value'), tenant_id)


def callback(ch, method, properties, body):
    """Ack только после успешной обработки.

    auto_ack=True означало, что исключение в обработчике (например, uniqueid
    неожиданного формата) рвёт start_consuming ПОСЛЕ того, как RabbitMQ уже снял
    сообщение с очереди: звонок терялся без следа.
    """
    try:
        event_parse_and_route(body)
    except Exception as exc:
        logger.exception(f'Событие не обработано: {exc}')
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        return
    ch.basic_ack(delivery_tag=method.delivery_tag)


def _heartbeat_loop():
    """Heartbeat в Redis вместо удалённого app_pm (ТЗ п.4).

    'ok' только если Redis реально доступен: healthcheck контейнера жив,
    но канал в Asterisk может лежать — консоль должна это показывать.
    """
    import threading
    # Продление захваченного шарда: упавшая реплика перестаёт продлевать,
    # и через TTL её шард займёт перезапустившаяся (см. _claim_shard).
    if _shard['i'] is not None:
        try:
            get_redis_client().expire(f'scc:app_call:shard:{_shard["i"]}', 60)
        except Exception:
            pass
    while True:
        # Ключ 'status' обязателен. app/pages/health.py собирает общий статус из
        # services[...]['status']; heartbeat без этого ключа бросал KeyError и
        # /health отвечал 500 — то есть эндпоинт мониторинга не работал ни разу,
        # хотя все контейнеры были healthy. app_call был единственным таким
        # писателем (app_ami/app_db/app_new_call/app_signup/app_*_trns пишут
        # 'status'), поэтому статически дефект не проявлялся вовсе.
        payload = {'status': 'ok', 'ts': datetime.now().isoformat()}
        try:
            r = get_redis_client()
            r.ping()
            r.set(f'scc:health:{SERVICE_NAME}', json.dumps(payload), ex=HEALTH_TTL)
        except Exception as exc:
            payload['status'] = 'degraded'
            logger.error(f'heartbeat: Redis недоступен: {exc}')
            try:
                redis.Redis(host=REDIS_HOST, port=REDIS_PORT).set(
                    f'scc:health:{SERVICE_NAME}', json.dumps(payload), ex=HEALTH_TTL)
            except Exception:
                pass
        time.sleep(HEALTH_INTERVAL)


def _claim_shard():
    """Реплика занимает свободный шард app_call-<i> через Redis SET NX.

    Очередь на шард должна иметь ровно ОДНОГО консумера: два консумера на
    одной очереди рвут порядок событий звонка. Захват атомарен (SET NX),
    TTL 60 c продлевается heartbeat-ом: упавшая реплика освобождает шард
    не позже чем через минуту, и его займёт перезапустившаяся.
    """
    r = get_redis_client()
    me = os.environ.get('HOSTNAME', 'solo')
    while True:
        for i in range(APP_CALL_SHARDS):
            key = f'scc:app_call:shard:{i}'
            if r.set(key, me, nx=True, ex=60):
                logger.info(f'Захвачен шард {i} (очередь app_call-{i})')
                return i
        logger.info('Все шарды заняты — жду освобождения')
        time.sleep(1)


def run():
    import threading
    _shard['i'] = _claim_shard()
    threading.Thread(target=_heartbeat_loop, daemon=True).start()

    with pika.BlockingConnection(
            pika.ConnectionParameters(host=RABBIT_HOST, port=RABBIT_PORT)) as connection:
        channel = connection.channel()
        channel.exchange_declare(exchange=RABBIT_EVENTS_DIRECT_EXCHANGE,
                                 exchange_type='direct')
        queue_name = f'{RABBIT_APP_CALL_EVENTS_QUEUE}-{_shard["i"]}'
        channel.queue_declare(queue=queue_name, exclusive=False)
        channel.queue_bind(exchange=RABBIT_EVENTS_DIRECT_EXCHANGE,
                           queue=queue_name, routing_key=queue_name)
        # prefetch=1 и ровно один консумер на очередь: события одного звонка
        # обрабатываются строго по порядку поступления.
        channel.basic_qos(prefetch_count=APP_CALL_PREFETCH)
        channel.basic_consume(queue=queue_name, auto_ack=False,
                              on_message_callback=callback)
        logger.info('[*] Waiting for messages. To exit press CTRL+C')
        channel.start_consuming()


if __name__ == '__main__':
    try:
        run()
    except KeyboardInterrupt:
        print('Interrupted')
        try:
            sys.exit(0)
        except SystemExit:
            os._exit(0)

