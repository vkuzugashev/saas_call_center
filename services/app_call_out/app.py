"""app_call_out — исходящий звонок по клику (ТЗ п.8, «разрыв 5»).

Один POST /originate: {tenant_id, exten, number} -> AMI Originate. Сервис
слушает только внутреннюю сеть compose, порта наружу не публикует: он умеет
ставить звонки за чужой счёт, и «доступен только изнутри» — единственная
преграда после проверки прав.

Права на from_exten проверяются ЗДЕСЬ, а не в браузере (ТЗ п.290: «права на
from_exten (бэкенд)»). Консоль добавляет свою проверку по сессии, но полагаться
только на неё нельзя: curl с валидным журнальным cookie не обязан быть единственным
способом попасть в эту ручку.

Что проверяется до Originate:
  * номер принадлежит ИМЕННО этой компании (иначе звонок от чужого имени);
  * это не транк (транком звонить нельзя — это номер провайдера);
  * компания не в suspend и месячный лимит не выбран (ТЗ п.5.4 — валидатор до
    действия, а не «Asterisk сам разберётся»);
  * у компании есть транк: без него диалплан уйдёт в отказ, и лучше вернуть
    понятную ошибку сейчас, чем «звонок не состоялся» через минуту.
"""

import logging
import json
import os
import re
import threading
import time

import pymysql
import redis
from asterisk.ami import AMIClient, AutoReconnect, SimpleAction
from dotenv import load_dotenv
from flask import Flask, jsonify, request

load_dotenv()

LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO')
ASTERISK_HOST = os.environ.get('ASTERISK_HOST', 'asterisk')
ASTERISK_PORT = int(os.environ.get('ASTERISK_PORT', '5038'))
ASTERISK_USER = os.environ.get('ASTERISK_USER')
ASTERISK_PWD = os.environ.get('ASTERISK_PWD')

DB_HOST = os.environ.get('DB_HOST', 'mariadb')
DB_PORT = int(os.environ.get('DB_PORT', '3306'))
DB_USER = os.environ.get('DB_USER', os.environ.get('DB_USERNAME', 'root'))
DB_PWD = os.environ.get('DB_PWD', '')
DB_NAME = os.environ.get('DB_NAME', 'call_center')

REDIS_HOST = os.environ.get('REDIS_HOST', 'redis')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))

SERVICE_NAME = 'app_call_out'
HEALTH_KEY = f'scc:health:{SERVICE_NAME}'
HEALTH_TTL = 30
HEALTH_INTERVAL = 10

# Общий секрет консоли и этого сервиса. Пустой = сервис отказывает, а не
# принимает команды от кого попало: «забыли задать секрет» обязан быть слышно,
# а не превращаться в открытый originate внутри сети.
CALL_OUT_SECRET = os.environ.get('CALL_OUT_SECRET', '')

PORT = int(os.environ.get('CALLOUT_PORT', '5079'))

logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

_counters = {'ok': 0, 'denied': 0, 'failed': 0}
_state = {'ami_connected': False, 'last_ok': 0.0}


def _db():
    return pymysql.connect(host=DB_HOST, port=DB_PORT, user=DB_USER,
                           password=DB_PWD, database=DB_NAME,
                           connect_timeout=5, read_timeout=5,
                           cursorclass=pymysql.cursors.DictCursor)


def check_rights(tenant_id, exten):
    """-> (endpoint_id, None) либо (None, причина). Побочных эффектов нет.

    Возвращает причину текстом, а не кодом: консоль показывает её человеку, и
    «месячный лимит выбран» либо есть, либо его нет. Заглушка «ошибка доступа»
    заставила бы поддержку разбирать, что именно выбрано.
    """
    try:
        conn = _db()
    except pymysql.MySQLError as exc:
        return None, f'база недоступна: {exc}'
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT endpoint_id, is_trunk FROM tenant_extensions '
                'WHERE tenant_id = %s AND exten = %s', (tenant_id, exten))
            row = cur.fetchone()
            if not row:
                return None, 'номер не принадлежит этой компании'
            if row['is_trunk']:
                return None, 'транковый номер для набора недоступен'

            cur.execute(
                'SELECT t.status, t.monthly_call_limit, '
                '       (SELECT COUNT(*) FROM calls c '
                '        WHERE c.tenant_id = t.id AND c.call_start >= '
                "        DATE_FORMAT(CURDATE(), '%%Y-%%m-01')) AS used "
                'FROM tenants t WHERE t.id = %s', (tenant_id,))
            t = cur.fetchone()
            if not t:
                return None, 'компания не найдена'
            if t['status'] == 'suspended':
                return None, 'компания приостановлена'
            if t['monthly_call_limit'] and t['used'] >= t['monthly_call_limit']:
                return None, 'месячный лимит звонков выбран'

            cur.execute(
                'SELECT endpoint_id FROM tenant_extensions '
                "WHERE tenant_id = %s AND is_trunk = 1 LIMIT 1", (tenant_id,))
            if not cur.fetchone():
                return None, 'у компании нет транка — внешний номер набрать некуда'
        return row['endpoint_id'], None
    finally:
        conn.close()


_ami = None
_ami_lock = threading.Lock()


def ami_client():
    """Одно соединение на процесс.

    Новый AMIClient на каждый клик означал бы логин в Asterisk на каждый звонок;
    при 50 компаниях это и узкое место, и лишняя запись в security.log.
    AutoReconnect держит соединение живым сам.
    """
    global _ami
    with _ami_lock:
        if _ami is None:
            client = AMIClient(address=ASTERISK_HOST, port=ASTERISK_PORT,
                               timeout=30, encoding='ascii')
            AutoReconnect(client)
            future = client.login(username=ASTERISK_USER, secret=ASTERISK_PWD)
            if future.response.is_error():
                raise RuntimeError(f'AMI login: {future.response}')
            _ami = client
            _state['ami_connected'] = True
        return _ami


def _heartbeat_loop():
    try:
        r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, socket_timeout=3)
    except Exception as exc:
        logger.error(f'redis недоступен: {exc}')
        return
    while True:
        payload = {'status': 'ok' if _state['ami_connected'] else 'down',
                   'service': SERVICE_NAME,
                   'ami_connected': _state['ami_connected'],
                   'sent': _counters['ok'], 'denied': _counters['denied'],
                   'failed': _counters['failed'], 'ts': int(time.time())}
        try:
            r.set(HEALTH_KEY, json.dumps(payload), ex=HEALTH_TTL)
        except Exception as exc:
            logger.warning(f'heartbeat не записан: {exc}')
        time.sleep(HEALTH_INTERVAL)


app = Flask(__name__)


@app.route('/health')
def health():
    ok = _state['ami_connected']
    return jsonify({'status': 'ok' if ok else 'down', 'service': SERVICE_NAME,
                    'secret_set': bool(CALL_OUT_SECRET)}), (200 if ok else 503)


@app.route('/originate', methods=['POST'])
def originate():
    if not CALL_OUT_SECRET:
        logger.error('CALL_OUT_SECRET пуст — originate недоступен')
        return jsonify({'error': 'сервис не настроен (CALL_OUT_SECRET)'}), 503
    if request.headers.get('X-Callout-Token', '') != CALL_OUT_SECRET:
        _counters['denied'] += 1
        return jsonify({'error': 'нет права на originate'}), 401

    body = request.get_json(silent=True) or {}
    tenant_id = (body.get('tenant_id') or '').strip()
    exten = (body.get('exten') or '').strip()
    number = (body.get('number') or '').strip()

    if not tenant_id or not exten:
        return jsonify({'error': 'нужны tenant_id и exten'}), 400
    digits = number.replace(' ', '').replace('-', '').replace('(', '').replace(')', '')
    if not digits or not all(c.isdigit() or c in '+*#' for c in digits):
        return jsonify({'error': 'номер должен быть цифрами'}), 400
    if len(digits) < 4 or len(digits) > 24:
        return jsonify({'error': 'номер выглядит неполным'}), 400

    endpoint_id, why = check_rights(tenant_id, exten)
    if not endpoint_id:
        _counters['denied'] += 1
        logger.info(f'отказ tenant={tenant_id} exten={exten}: {why}')
        return jsonify({'error': why}), 403

    try:
        client = ami_client()
    except Exception as exc:
        _state['ami_connected'] = False
        _counters['failed'] += 1
        logger.error(f'AMI недоступен: {exc}')
        return jsonify({'error': 'Asterisk недоступен'}), 503

    # SimpleAction, а не dict: send_action обращается к action.keys КАК К АТРИБУТУ
    # (`if 'ActionID' not in action.keys`), и у обычного словаря это связанный
    # метод. Отсюда TypeError «argument of type builtin_function_or_method is not
    # a container or iterable» на каждом звонке — сервис healthy, права
    # проверены, а originate падает до отправки в Asterisk.
    action = SimpleAction(
        'Originate',
        # Звоним СОТРУДНИКУ, и только когда он поднял трубку — идём к абоненту
        # (originate-тип «both legs after answer»). Обратный порядок дал бы
        # «мне позвонили из ниоткуда», а вызываемый слушал бы гудки, даже если
        # сотрудник трубку не взял.
        Channel=f'PJSIP/{endpoint_id}',
        Context='tenant-internal',
        Exten=digits,
        Priority='1',
        CallerID=endpoint_id,
        Timeout='30',
        Async='true',
        Variable=f'CALLOUT_TENANT={tenant_id}',
    )
    # Журнал исходящего обязан показывать набранный номер (callee), а не
    # endpoint первой ноги: номер известен здесь (тело /originate), а в
    # событиях Asterisk он появляется только после ответа ноги сотрудника
    # (VarSet Exten) — ненадёжно (нога может не сняться). Кладём номер в
    # Redis по tenant+exten ДО отправки Originate, чтобы app_call успел
    # прочитать его к моменту DialBegin (иначе гонка: INVITE/DialBegin
    # приходит раньше записи ключа → callee остаётся endpoint первой ноги).
    if re.match(r'^[78]\d{10}$', digits):
        try:
            redis.Redis(host=REDIS_HOST, port=REDIS_PORT).setex(
                f'callout_num:{endpoint_id}', 300, digits)
        except Exception as exc:
            logger.warning(f'callout_num не сохранён: {exc}')
    try:
        resp = client.send_action(action).response
    except Exception as exc:
        _counters['failed'] += 1
        logger.error(f'Originate не ушёл: {exc}')
        return jsonify({'error': 'не удалось поставить звонок'}), 502

    if resp.is_error():
        _counters['failed'] += 1
        err = str(resp.message or resp)
        logger.warning(f'Originate отказал: {err}')
        return jsonify({'error': f'Asterisk отклонил звонок: {err}'}), 502

    _counters['ok'] += 1
    _state['ami_connected'] = True
    _state['last_ok'] = time.time()
    logger.info(f'originate tenant={tenant_id} {endpoint_id} -> {digits}')
    return jsonify({'status': 'dialing', 'from': endpoint_id,
                    'to': digits}), 202


def _ami_warmup():
    """Соединение с AMI при старте, а не на первом звонке.

    Иначе /health отвечает 503 ровно до тех пор, пока кто-нибудь не позвонит,
    healthcheck compose считает сервис больным, restart: unless-stopped его
    пересоздаёт, и первый клиентский клик уходит в падающий контейнер. Это же
    чинит и второй случай: AMI падает во время работы — поток переподключается,
    и статус снова становится правдой.
    """
    while True:
        try:
            ami_client()
            _state['ami_connected'] = True
        except Exception as exc:
            _state['ami_connected'] = False
            logger.warning(f'AMI не подключился: {exc}')
        time.sleep(15)


def run():
    if not CALL_OUT_SECRET:
        logger.warning('CALL_OUT_SECRET не задан: /originate будет отвечать 503')
    threading.Thread(target=_heartbeat_loop, daemon=True).start()
    threading.Thread(target=_ami_warmup, daemon=True).start()
    app.run(host='0.0.0.0', port=PORT, threaded=True)


if __name__ == '__main__':
    run()
