"""Состояние сервисов — замена «списку процессов» из app_pm (ТЗ п.4).

app_pm умел отвечать только на вопрос «запущен ли процесс». На практике это
бесполезно: docker compose сам перезапускает упавший контейнер, и к моменту
вопроса процесс уже запущен, а канал в Asterisk — нет. Здесь состояние
«жив ли процесс» не спрашивается вообще: каждый сервис сам пишет в Redis,
что он реально делает, а консоль читает Redis и не опрашивает 12 портов.

Ключ: scc:health:<сервис>, значение — JSON с полем status, TTL 30 сек.
Ключа нет = сервис молчит дольше TTL = down.
"""

import json
import logging
import os
import socket

import redis
from flask import Blueprint, jsonify

logger = logging.getLogger('health')

health_bp = Blueprint('health_bp', __name__)

REDIS_HOST = os.getenv('REDIS_HOST', 'redis')
REDIS_PORT = int(os.getenv('REDIS_PORT', '6379'))

ASTERISK_HOST = os.getenv('ASTERISK_HOST', 'asterisk')
ASTERISK_AMI_PORT = int(os.getenv('ASTERISK_AMI_PORT', '5038'))
ASTERISK_HTTP_PORT = int(os.getenv('ASTERISK_HTTP_PORT', '8088'))

DB_HOST = os.getenv('DB_HOST', 'mariadb')
DB_PORT = int(os.getenv('DB_PORT', '3306'))

# Сервисы, которые сами пишут heartbeat в Redis (scc:health:<имя>).
# Ключа нет = сервис молчит дольше TTL = down.
HEARTBEAT_SERVICES = [
    'app_ami', 'app_call', 'app_db', 'app_new_call',
    'app_snd_trns', 'app_rcv_trns', 'app_summary', 'app_client',
    'app_signup', 'app_call_out',
]

INFRA_SERVICES = ['mariadb', 'redis', 'asterisk', 'rabbitmq']



def _probe_tcp(host, port, timeout=2):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_rabbitmq():
    """Не «порт открыт», а отвечает ли management API.

    Открытый 5672 ничего не говорит: RabbitMQ принимает соединения, но
    обменник events может не существовать, и тогда app_ami публикует в никуда.
    """
    import base64
    import urllib.request

    user = os.getenv('RABBIT_USER', 'guest')
    pwd = os.getenv('RABBIT_PWD', 'guest')
    url = f"http://{os.getenv('RABBIT_HOST', 'rabbitmq')}:15672/api/overview"
    try:
        req = urllib.request.Request(url)
        token = base64.b64encode(f'{user}:{pwd}'.encode()).decode()
        req.add_header('Authorization', f'Basic {token}')
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode())
        totals = data.get('object_totals', {}) or {}
        return {'status': 'ok',
                'queues': totals.get('queues'),
                'exchanges': totals.get('exchanges')}
    except Exception as exc:
        logger.debug(f'RabbitMQ management недоступен: {exc}')
        return {'status': 'degraded', 'detail': str(exc)}


def _probe_mariadb():
    try:
        import pymysql
        conn = pymysql.connect(host=DB_HOST, port=DB_PORT,
                               user=os.getenv('DB_USER', 'root'),
                               password=os.getenv('DB_PWD', ''),
                               connect_timeout=3, read_timeout=3)
        try:
            with conn.cursor() as cur:
                cur.execute('SELECT 1')
                cur.fetchone()
        finally:
            conn.close()
        return {'status': 'ok'}
    except Exception as exc:
        logger.debug(f'MariaDB недоступна: {exc}')
        return {'status': 'degraded', 'detail': str(exc)}


def build_status():
    services = {}

    try:
        client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT,
                             socket_connect_timeout=2)
        client.ping()
        redis_up = True
    except Exception as exc:
        logger.debug(f'Redis недоступен: {exc}')
        client = None
        redis_up = False

    for name in HEARTBEAT_SERVICES:
        if not redis_up:
            services[name] = {'status': 'unknown',
                              'detail': 'redis недоступен, heartbeat не читается'}
            continue
        raw = client.get(f'scc:health:{name}')
        if raw is None:
            # Ключа нет = сервис не писал дольше TTL. Именно этот случай
            # app_pm показывал как «ok», потому что процесс уже был поднят.
            services[name] = {'status': 'down',
                              'detail': 'нет heartbeat дольше TTL'}
            continue
        try:
            hb = json.loads(raw)
        except ValueError:
            hb = None
        # Проверка на месте, а не «починим всех писателей»: heartbeat пишет 10
        # независимых сервисов, и один payload без 'status' ронял весь /health
        # в KeyError -> HTTP 500. Мониторинг не имеет права падать из-за
        # соседнего сервиса — это ровно то, для чего его и делают.
        if not isinstance(hb, dict) or 'status' not in hb:
            services[name] = {'status': 'degraded',
                              'detail': f'heartbeat без поля status: {raw!r}'}
            continue
        services[name] = hb

    services['redis'] = ({'status': 'ok'} if redis_up
                         else {'status': 'degraded', 'detail': 'ping не прошёл'})
    services['mariadb'] = _probe_mariadb()
    services['rabbitmq'] = _probe_rabbitmq()
    services['asterisk'] = (
        {'status': 'ok'}
        if _probe_tcp(ASTERISK_HOST, ASTERISK_AMI_PORT)
        else {'status': 'degraded', 'detail': f'AMI {ASTERISK_HOST}:{ASTERISK_AMI_PORT} не отвечает'}
    )
    if services['asterisk']['status'] == 'ok' and not _probe_tcp(ASTERISK_HOST, ASTERISK_HTTP_PORT):
        services['asterisk'] = {'status': 'degraded',
                                'detail': f'HTTP {ASTERISK_HTTP_PORT} не отвечает — записи не отдаются'}

    # 'disabled' — намеренно выключенная опция (нет ключей YOS/LLM), а не
    # поломка. Без этого разделения /health на dev-среде никогда не бывает 'ok',
    # и пункт 10 приёмки («kill app_ami -> degraded/down») теряет смысл:
    # статус degraded там уже и так у всего.
    alarming = {s['status'] for s in services.values()} - {'ok', 'disabled'}
    overall = 'ok' if not alarming else 'degraded'
    return {'status': overall, 'services': services}


@health_bp.route('/health')
def health():
    """Без @login_required: это эндпоинт мониторинга, не экран оператора."""
    payload = build_status()
    code = 200 if payload['status'] == 'ok' else 503
    return jsonify(payload), code
