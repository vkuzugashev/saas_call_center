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

# Heartbeat состояния (ТЗ п.4): сервис сам пишет своё состояние в Redis,
# консоль читает. app_pm удалён.
SERVICE_NAME = 'app_call'
HEALTH_TTL = 30
HEALTH_INTERVAL = 10


logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

def uniqueid_to_timestamp(uniqueid):
    ts = int(re.search(r'\d{10}', uniqueid)[0])
    return ts

def get_redis_client():
    pool = redis.ConnectionPool(host=REDIS_HOST, port=REDIS_PORT)
    return redis.Redis(connection_pool=pool)

def redis_get(key):
    r = get_redis_client()
    value = r.get(key)
    logger.debug(f'Get from redis: {key} -> {value}')
    if value is not None:
        return json.loads(value)
    else:
        return None
    
def redis_set(key, value):
    r = get_redis_client()
    str_call = json.dumps(value)
    r.set(key, str_call, ex=REDIS_KEY_EXPIRE)
    logger.debug(f'Stored in redis: {key} -> {str_call}')
    
def get_client_id(msisdn):
    if CLIENT_INFO_URL != "":
        response = requests.get(f'{CLIENT_INFO_URL}/{msisdn}')
        content = response.content
        if response.status_code == 200:
            data = json.loads(content)
            client_id = data.get('client_id')
            logger.info(f'Got client_id: {client_id}')
            return client_id
        elif response.status_code == 404:
            return None
    else:
        return None

def dial_begin(uniqueid, caller, callee, start, call_status, tenant_id=None):
    caller_id = get_client_id(caller)
    call = {'uniqueid': uniqueid,
            'start': start, 
            'end': None, 
            'caller': caller, 
            'callee': callee, 
            'caller_id': caller_id, 
            'callee_id': None, 
            'call_status': call_status, 
            'tenant_id': tenant_id,
            'record_file': None}    
    logger.info(f'DialBegin, start processing, call: {call}')    
    redis_set(uniqueid, call)
    logger.info(f'DialBegin processed, call stored in redis: {call}')

def varset(uniqueid, record_file):
    call = redis_get(uniqueid)
    logger.info(f'VarSet, start processing, call: {call}, record_file: {record_file}')  
    if call is not None:
        # Храним путь относительно корня статики Asterisk, а не абсолютный путь
        # внутри контейнера: вид записи теперь на tenant,
        # /var/spool/asterisk/recordings/<tenant_id>/<call_id>.wav
        record_file = record_file.replace("/var/spool/asterisk", "")
        call['record_file'] = record_file  
        redis_set(uniqueid, call)
        logger.info(f'VarSet processed, call stored in redis: {call}')  
    else:
        logger.error(f'VarSet processed, redis have`t key: {uniqueid}, call: {call}')        

def dial_end(uniqueid, call_status):
    call = redis_get(uniqueid)
    logger.info(f'DialEnd, start processing, call: {call}')    
    if call is not None:
        call['call_status'] = call_status
        redis_set(uniqueid, call)
        logger.info(f'DialEnd processed, call stored in redis: {call}')
    else:
        logger.error(f'DialEnd processed, redis have`t key: {uniqueid}, call: {call}')
   
def hangup(uniqueid, end):
    logger.info(f'HangUp, start processing, uniqueid: {uniqueid}')
    call = redis_get(uniqueid)
    if call is not None:
        if call['call_status'] == 'ANSWER':
            call['end'] = end
        redis_set(uniqueid, call)
        store_to_queue(call)
        logger.info(f'HangUp processed, call stored in queue: {call}')
    else:
        logger.error(f'HangUp processed, redis have`t key: {uniqueid}')

def store_to_queue(call,**kwargs):
    with pika.BlockingConnection(pika.ConnectionParameters(RABBIT_HOST, port=RABBIT_PORT)) as connection:
        channel = connection.channel()    
        channel.queue_declare(queue='calls')
        channel.basic_publish(exchange='',
                              routing_key='calls',
                              body=json.dumps(call))
    
    
def event_parse_and_route(body):    
    event = json.loads(body)
   
    if event['event'] == 'DialBegin':
        # начало дозвона
        uniqueid = event['params']['Uniqueid']        
        caller = event['params']['CallerIDNum']
        callee = event['params']['DialString']
        # удалим префикс
        callee = callee.replace("PJSIP/","")
        # todo сделать конвертацию в timestamp с милисекундами, сейчас мы их отбрасываем
        ts = uniqueid_to_timestamp(uniqueid)
        start = datetime.fromtimestamp(ts).isoformat()  #.strftime('%Y-%m-%d %H:%M:%S')     
        call_status = event['params']['ChannelStateDesc']
        # tenant_id проставил app_ami по Context -> tenant_context_map.
        # Без него app_db отклонит запись — здесь только прозрачно переносим.
        tenant_id = event['params'].get('tenant_id')
        if not tenant_id:
            logger.warning(f'DialBegin без tenant_id, Context='
                           f'{event["params"].get("Context")}, uniqueid={uniqueid}')
        dial_begin(uniqueid, caller, callee, start, call_status, tenant_id)
        
    elif event['event'] == 'DialEnd' and event['params']['DialStatus'] in ['CANCEL','BUSY','NOANSWER','ANSWER']:
        # Конец дозвона
        uniqueid = event['params']['Uniqueid']
        call_status = event['params']['DialStatus']
        dial_end(uniqueid, call_status)
                
    elif event['event'] == 'Hangup':
        # Конц вызова абонент повешал трубку
        uniqueid = event['params']['Uniqueid']
        end = datetime.now().isoformat() #.strftime('%Y-%m-%d %H:%M:%S')   
        hangup(uniqueid, end)

    elif event['event'] == 'VarSet' and event['params']['Variable'] == 'MIXMONITOR_FILENAME_SOX':
        # запись аудео файла
        uniqueid = event['params']['Linkedid']
        record_file = event['params']['Value']
        varset(uniqueid, record_file)    
    
def callback(ch, method, properties, body):    
    #logger.info(f'Received new event: {body}')
    event_parse_and_route(body)
        
def _heartbeat_loop():
    """Heartbeat в Redis вместо удалённого app_pm (ТЗ п.4).

    'ok' только если Redis реально доступен: healthcheck контейнера жив,
    но канал в Asterisk может лежать — консоль должна это показывать.
    """
    import threading
    while True:
        payload = {'ts': datetime.now().isoformat()}
        status = 'ok'
        try:
            r = get_redis_client()
            r.ping()
            r.set(f'scc:health:{SERVICE_NAME}', json.dumps(payload), ex=HEALTH_TTL)
        except Exception as exc:
            status = 'degraded'
            logger.error(f'heartbeat: Redis недоступен: {exc}')
            try:
                redis.Redis(host=REDIS_HOST, port=REDIS_PORT).set(
                    f'scc:health:{SERVICE_NAME}',
                    json.dumps({**payload, 'status': status}), ex=HEALTH_TTL)
            except Exception:
                pass
        time.sleep(HEALTH_INTERVAL)


def run():
    import threading
    threading.Thread(target=_heartbeat_loop, daemon=True).start()

    with pika.BlockingConnection(pika.ConnectionParameters(host=RABBIT_HOST)) as connection:
        channel = connection.channel()
        channel.exchange_declare(exchange=RABBIT_EVENTS_EXCHANGE, exchange_type='fanout')
        result = channel.queue_declare(queue=RABBIT_APP_CALL_EVENTS_QUEUE, exclusive=True)
        queue_name = result.method.queue
        channel.queue_bind(exchange=RABBIT_EVENTS_EXCHANGE, queue=queue_name)
        channel.basic_consume(queue=queue_name, auto_ack=True, on_message_callback=callback)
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
