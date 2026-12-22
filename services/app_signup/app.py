"""app_signup — самостоятельная регистрация компании (ТЗ п.6.1).

Отдельный сервис, а не страница внутри консоли: форма доступна ДО появления
учётки, а консоль требует входа. Плюс её публичная поверхность не должна расти.

Что делает одна отправка формы, в одной транзакции:

    tenants                 компания, trial/free, лимиты 5/1/100
    users                   администратор компании (tenant_id = slug)
    tenant_extensions       2 внутренних номера + пароль SIP
    ps_aors/ps_auths/ps_endpoints  зеркало для Asterisk по шаблону tenant-base
    queue_table             очередь <slug>-queue
    queuemember_table       члены очереди = эти же номера
    voicemail               ящики под VoiceMail(<exten>@<tenant>) из диалплана
    tenant_inbound_config   маршрут входящего: очередь, приветствие, таймаут

Чего здесь НЕТ:

    * ни одного reload, ни CLI, ни HTTP к Asterisk. Всё перечисленное читается
      Asterisk в момент звонка (realtime + func_odbc), поэтому компания
      начинает звонить сразу после COMMIT. Проверка — acceptance.sh, пункт 12.
    * ни одной строки в pjsip.conf / extensions.conf / queues.conf. Транк и
      транспорт остаются файлом (ТЗ п.5.2) — их добавляет оператор, раз в
      квартал.
    * записей в tenant_context_map. В варианте «наполняет» контекст ОДИН на все
      компании (tenant-internal), привязка контекста к компании вернула бы
      диалплан на компанию — то, от чего этот пункт отказался.
"""

import json
import hashlib
import logging
import os
import re
import secrets
import string
import threading
import time
import uuid

import pymysql
import redis
import smtplib
import jwt
from email.message import EmailMessage
from flask import Flask, jsonify, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash
from dotenv import load_dotenv

load_dotenv()

LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO')

DB_HOST = os.environ.get('DB_HOST', 'mariadb')
DB_PORT = int(os.environ.get('DB_PORT', '3306'))
DB_USER = os.environ.get('DB_USER', os.environ.get('DB_USERNAME', 'root'))
DB_PWD = os.environ.get('DB_PWD', '')
DB_NAME = os.environ.get('DB_NAME', 'call_center')

REDIS_HOST = os.environ.get('REDIS_HOST', 'redis')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))
MAP_DIRTY_CHANNEL = os.environ.get('TENANT_MAP_DIRTY_CHANNEL',
                                   'scc:tenant_map_dirty')

# Консоль, на ссылку в письме. Без слэша на конце.
CONSOLE_URL = os.environ.get('CONSOLE_URL', 'https://cc.example.com')
# Публичный адрес Asterisk для WebRTC-клиента браузера (ТЗ п.6.2: должен
# резолвиться с клиентской машины, не только из сети сервера).
WSS_URL = os.environ.get('WSS_URL', 'wss://asterisk:8089/ws')

SMTP_HOST = os.environ.get('SMTP_HOST', '')
SMTP_PORT = int(os.environ.get('SMTP_PORT', '587'))
SMTP_USER = os.environ.get('SMTP_USER', '')
SMTP_PWD = os.environ.get('SMTP_PWD', '')
SMTP_FROM = os.environ.get('SMTP_FROM', 'no-reply@example.com')

SERVICE_NAME = 'app_signup'
HEALTH_KEY = f'scc:health:{SERVICE_NAME}'
HEALTH_TTL = 30
HEALTH_INTERVAL = 10

# Лимиты тарифа free (ТЗ п.6.1).
FREE_PLAN = {'plan': 'free', 'status': 'trial', 'max_extensions': 5,
             'max_trunks': 1, 'monthly_call_limit': 100}
EXTENSIONS_AT_SIGNUP = 2

# ТЗ п.6.1 (Правка Е): API-токен выпускается здесь же, где и компания. Секрет
# общий с app_client (env_file у всех сервисов один) — и это единственная
# причина, по которой app_signup вообще умеет подписывать JWT.
JWT_SECRET = os.environ.get('JWT_SECRET', '')
# Токен не бессрочный: «один валидный токен в момент» означает, что утечка
# перестаёт быть опасной когда-нибудь. Год — компромисс между «не успели
# перевыпустить» и «не надоело перевыпускать».
JWT_TTL_SECONDS = int(os.environ.get('JWT_TTL_SECONDS', str(365 * 86400)))


def make_api_token(slug):
    """JWT (sub = tenant_id) и его sha256-хэш для tenants.api_token_hash.

    Форма расчёта обязана совпадать с app/pages/api.py: token_hash и алгоритм.
    Дублирование намеренное и того же рода, что ENDPOINT_TEMPLATE ниже — два
    сервиса не имеют общего пакета, а расхождение в одном месте дало бы токен,
    который успешно выпущен и никогда не принят.
    """
    now = int(time.time())
    payload = {'sub': slug, 'iat': now, 'exp': now + JWT_TTL_SECONDS,
               'iss': 'app_signup'}
    token = jwt.encode(payload, JWT_SECRET, algorithm='HS256')
    return token, hashlib.sha256(token.encode('utf-8')).hexdigest()


# Шаблон tenant-base (ТЗ п.6.1). Совпадает с app/pages/extens.py намеренно:
# расхождение в одном поле = компания регистрируется с одними настройками, а
# номера добавляет с другими.
ENDPOINT_TEMPLATE = {
    'transport': 'transport-wss',
    'context': 'tenant-internal',
    'disallow': 'all',
    'allow': 'opus,alaw,ulaw',
    'direct_media': 'no',
    'rewrite_contact': 'yes',
    'rtp_symmetric': 'yes',
    'dtls_auto_generate_cert': 'yes',
    'webrtc': 'yes',
    'language': 'ru',
}
AOR_TEMPLATE = {'max_contacts': 4, 'remove_existing': 'yes',
                'qualify_frequency': 60}

logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

# Счётчики для /health и heartbeat: «сколько компаний создали» — то, по чему
# отличают живой сервис от молча работающего.
_counters = {'registered': 0, 'failed': 0}


# ------------------------------------------------------------------ slug / pwd
# Транслитерация: компания «Рога и Копыта» должна получить читаемый slug
# `roga-i-kopyta`, а не пустую строку после фильтра [a-z0-9]. Без этого форма
# падала бы на кириллическом названии — то есть всегда.
TRANSLIT = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e',
    'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'i', 'к': 'k', 'л': 'l', 'м': 'm',
    'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
    'ф': 'f', 'х': 'h', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sch',
    'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
}


def make_slug(company):
    """Название компании -> slug tenant-а: [a-z0-9-], 3..12 символов."""
    out = []
    for ch in company.strip().lower():
        if ch in TRANSLIT:
            out.append(TRANSLIT[ch])
        elif ch in string.ascii_letters + string.digits:
            out.append(ch)
        else:
            out.append('-')
    slug = re.sub(r'-+', '-', ''.join(out)).strip('-')
    # Имя зарезервировано tenant-ом одиночной АТС из legacy-контекстов.
    if slug in ('system', 'internal', 'tenant', 'default'):
        slug = slug + '-co'
    return slug[:12].strip('-')


def gen_sip_password():
    """16 символов (ТЗ п.5.4). Без символов, которые ломают строку конфига:
    кавычек, пробелов, решёток и слэшей — SIP-пароль уходит в URI браузера."""
    alphabet = string.ascii_letters + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(16))


def db():
    return pymysql.connect(host=DB_HOST, port=DB_PORT, user=DB_USER,
                           password=DB_PWD, database=DB_NAME,
                           autocommit=False, connect_timeout=5, read_timeout=10,
                           cursorclass=pymysql.cursors.DictCursor)


def validate(form):
    """Валидатор ДО INSERT (ТЗ п.5.4).

    Asterisk кривые данные не отклоняет — он просто не поднимет endpoint, и
    искать это придётся в логах AMI, а не в форме. Поэтому непускаем сами.
    Возвращает список ошибок; пустой список = данные пригодны.
    """
    errors = []

    fio = (form.get('fio') or '').strip()
    if len(fio) < 2:
        errors.append('Укажите имя администратора.')

    email = (form.get('email') or '').strip().lower()
    if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]{2,}$', email):
        errors.append('Email выглядит некорректно.')

    company = (form.get('company') or '').strip()
    if len(company) < 2:
        errors.append('Укажите название компании.')

    slug = make_slug(company)
    if len(slug) < 3:
        errors.append('Из названия не получается получить латиницей короткое '
                      'имя компании — добавьте в название латинские буквы.')

    password = form.get('password') or ''
    # Минимум к паролю администратора консоли — не к SIP-паролю.
    if len(password) < 8:
        errors.append('Пароль администратора — не короче 8 символов.')

    did = (form.get('did') or '').strip()
    if did and not re.match(r'^\+?\d{7,15}$', did.replace(' ', '')):
        errors.append('Городской номер — только цифры, 7-15 знаков.')

    return errors


# ------------------------------------------------------------------ provision
class SlugTaken(Exception):
    """Slug компании занят — ожидаемая ветка формы, не ошибка БД."""


def provision(conn, slug, company, email, fio, password, did):
    """Создаёт компанию. Один COMMIT: наполовину зарегистрированной компании
    быть не должно — без очереди или без администратора она неработоспособна,
    а повторная попытка упрётся в занятый slug."""
    extens = ['2001', '2002']
    queue = f'{slug}-queue'
    details = {'slug': slug, 'queue': queue, 'extensions': [], 'did': did}

    # Токен выпускается до INSERT и кладётся в ту же транзакцию: компания без
    # API-токена была бы компанией, которой нечего показывать на «Настройки →
    # API-токен», а вторым UPDATE это уже не чинится (падение между ними
    # оставило бы компанию без токена навсегда).
    api_token = None
    api_hash = None
    if JWT_SECRET:
        api_token, api_hash = make_api_token(slug)

    with conn.cursor() as cur:
        cur.execute(
            'INSERT INTO tenants (id, name, plan, status, max_extensions, '
            '                    max_trunks, monthly_call_limit, email, '
            '                    api_token_hash, api_token_created_at) '
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, "
            'NOW())',
            (slug, company, FREE_PLAN['plan'], FREE_PLAN['status'],
             FREE_PLAN['max_extensions'], FREE_PLAN['max_trunks'],
             FREE_PLAN['monthly_call_limit'], email, api_hash))

        # Логин = email: он уже уникален в голове клиента и не требует
        # второго поля в форме (ТЗ п.6.1: минимум полей).
        cur.execute(
            'INSERT INTO users (tenant_id, username, fio, phone, '
            'password_hash, is_admin) VALUES (%s, %s, %s, %s, %s, 1)',
            (slug, email, fio, '', generate_password_hash(password)))

        for exten in extens:
            endpoint_id = f'{slug}-{exten}'
            sip_pwd = gen_sip_password()
            vm_pin = ''.join(secrets.choice(string.digits) for _ in range(6))

            cur.execute(
                'INSERT INTO tenant_extensions (tenant_id, exten, endpoint_id, '
                '    username, password, callerid, fio, department, '
                '    webrtc_enabled, is_trunk) '
                'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 1, 0)',
                (slug, exten, endpoint_id, endpoint_id, sip_pwd, exten,
                 f'{fio} ({exten})', ''))

            # Зеркало для Asterisk. Порядок aors -> auth -> endpoint значения не
            # имеет (внешних ключей в схеме ps_* нет), но держим его одинаковым
            # с экраном «Номера», чтобы diff между двумя путями не искал никто.
            cur.execute(
                'INSERT INTO ps_aors (id, max_contacts, remove_existing, '
                '                    qualify_frequency, default_expiration) '
                'VALUES (%s, %s, %s, %s, %s)',
                (endpoint_id, AOR_TEMPLATE['max_contacts'],
                 AOR_TEMPLATE['remove_existing'],
                 AOR_TEMPLATE['qualify_frequency'], 120))

            # auth_type=userpass: sorcery сама считает MD5 из password.
            # md5_cred вручную — значит два места расчёта хеша.
            cur.execute(
                'INSERT INTO ps_auths (id, auth_type, username, password) '
                'VALUES (%s, %s, %s, %s)',
                (endpoint_id, 'userpass', endpoint_id, sip_pwd))

            cur.execute(
                'INSERT INTO ps_endpoints (id, transport, context, aors, auth, '
                '    disallow, allow, direct_media, rewrite_contact, '
                '    rtp_symmetric, dtls_auto_generate_cert, webrtc, language, '
                '    tenantid) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, '
                '    %s, %s, %s, %s, %s)',
                (endpoint_id, ENDPOINT_TEMPLATE['transport'],
                 ENDPOINT_TEMPLATE['context'], endpoint_id, endpoint_id,
                 ENDPOINT_TEMPLATE['disallow'], ENDPOINT_TEMPLATE['allow'],
                 ENDPOINT_TEMPLATE['direct_media'],
                 ENDPOINT_TEMPLATE['rewrite_contact'],
                 ENDPOINT_TEMPLATE['rtp_symmetric'],
                 ENDPOINT_TEMPLATE['dtls_auto_generate_cert'],
                 ENDPOINT_TEMPLATE['webrtc'], ENDPOINT_TEMPLATE['language'],
                 slug))

            # ТЗ п.6.1: контекст <tenant>-inbound в realtime extensions —
            # ОДНА INSERT-строка при регистрации, не файл диалплана. appdata
            # ведёт в статический [tenant-in] (маршрутизация данными
            # func_odbc, reload не нужен); экран «Входящий звонок» дописывает
            # s,1 Playback / s,2 Queue тем же контекстом (ON DUPLICATE KEY).
            cur.execute(
                'INSERT INTO extensions (tenant_id, context, exten, priority, '
                '    app, appdata) VALUES (%s, %s, %s, %s, %s, %s) '
                'ON DUPLICATE KEY UPDATE appdata = VALUES(appdata)',
                (slug, f'{slug}-inbound', 's', 1, 'Goto', 'tenant-in,s,1'))

            # VoiceMail(${VM_EXTEN}@${TENANT_ID}) из [tenant-in] — контекст
            # ящика равен slug-у, иначе голосовая почта не найдёт mailbox.
            cur.execute(
                'INSERT INTO voicemail (tenant_id, context, mailbox, password, '
                '    fullname, email, tz, attach, saycid, filefmt, language, '
                '    maxmsgs) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, '
                '    %s, %s, %s)',
                (slug, slug, exten, vm_pin, fio, email, 'Europe/Moscow',
                 'yes', 'yes', 'wav49', 'ru', 100))

            cur.execute(
                'INSERT INTO queuemember_table (queue_name, tenant_id, '
                '    interface, membername, state_interface, paused, penalty) '
                'VALUES (%s, %s, %s, %s, %s, 0, 0)',
                (queue, slug, f'PJSIP/{endpoint_id}', fio,
                 f'Agent/{endpoint_id}'))

            details['extensions'].append(
                {'exten': exten, 'endpoint_id': endpoint_id,
                 'password': sip_pwd, 'voicemail_pin': vm_pin})

        # Очередь — шаблон при регистрации (ТЗ п.7, экран 2): клиент её
        # наполняет, не создаёт. Ни одной очереди в queues.conf, поэтому
        # app_queue читает именно эту строку.
        cur.execute(
            'INSERT INTO queue_table (name, tenant_id, context, musicclass, '
            '    strategy, timeout, retry, wrapuptime, maxlen, autofill, '
            '    autopause, ringinuse, description) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
            (queue, slug, 'tenant-in', 'default', 'ringall', 30, 5, 5, 20,
             'yes', 'yes', 'no', f'Очередь {company}'))

        cur.execute(
            'INSERT INTO tenant_inbound_config (tenant_id, queue_name, '
            '    greeting_file, timeout_seconds, voicemail_exten, recording) '
            'VALUES (%s, %s, %s, %s, %s, %s)',
            (slug, queue, '', 60, extens[0], 1))

        if did:
            cur.execute(
                'INSERT INTO tenant_did_map (did, tenant_id) VALUES (%s, %s)',
                (did.replace(' ', ''), slug))
            details['did'] = did.replace(' ', '')

    # Сам токен возвращается наружу ровно один раз — показать его больше нечем,
    # в БД лежит только хэш (ТЗ п.6.1).
    details['api_token'] = api_token
    return details


# ------------------------------------------------------------------- notify
def notify(details, email, fio, company):
    """Письмо со ссылкой на консоль (ТЗ п.6.1).

    SMTP не настроен — регистрация НЕ откатывается: компания уже работает, а
    отказ «500» после успешного INSERT был бы хуже. Credentials уходят в лог
    уровня WARNING ровно в этом случае — иначе администратор не узнает пароль.
    """
    body = (
        f'Компания {company} зарегистрирована.\n\n'
        f'Консоль: {CONSOLE_URL}\n'
        f'Логин: {email}\n\n'
        f'Внутренние номера (параметры SIP-клиента):\n'
    )
    for ext in details['extensions']:
        body += (f'  {ext["exten"]}: {ext["endpoint_id"]} / {ext["password"]} '
                 f'(гол. почта PIN {ext["voicemail_pin"]})\n')
    body += f'\nВеб-телефон: {CONSOLE_URL}/webphone\n'
    if details.get('did'):
        body += f'Городской номер: {details["did"]}\n'

    if not SMTP_HOST:
        logger.warning('SMTP не настроен — письмо не отправлено. Данные '
                       f'регистрации {details["slug"]}: {body}')
        return False

    msg = EmailMessage()
    msg['Subject'] = f'Доступ к мини-АТС: {company}'
    msg['From'] = SMTP_FROM
    msg['To'] = email
    msg.set_content(body)
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as smtp:
            smtp.ehlo()
            if smtp.has_extn('starttls'):
                smtp.starttls()
                smtp.ehlo()
            if SMTP_USER:
                smtp.login(SMTP_USER, SMTP_PWD)
            smtp.send_message(msg)
        return True
    except Exception as exc:
        # Тот же принцип: почтовый сервер — не причина откатывать компанию.
        logger.error(f'не удалось отправить письмо {email}: {exc}')
        return False


def publish_maps_dirty():
    """Сообщить app_ami, что карты пополнились, не дожидаясь TTL."""
    try:
        redis.Redis(host=REDIS_HOST, port=REDIS_PORT).publish(
            MAP_DIRTY_CHANNEL, json.dumps({'by': SERVICE_NAME,
                                           'ts': time.time()}))
    except Exception as exc:
        # Не критично: у app_ami есть TTL, он подхватит сам.
        logger.warning(f'не удалось опубликовать {MAP_DIRTY_CHANNEL}: {exc}')


# ---------------------------------------------------------------------- flask
app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', os.urandom(32).hex())


@app.route('/')
def index():
    return render_template('signup.html', prefill={}, errors=[])


@app.route('/register', methods=['POST'])
def register():
    form = request.form
    errors = validate(form)
    if errors:
        return render_template('signup.html', errors=errors, prefill=form), 400

    slug = make_slug(form['company'])
    try:
        conn = db()
    except pymysql.MySQLError as exc:
        logger.error(f'MariaDB недоступна: {exc}')
        return render_template('signup.html', prefill=form,
                               errors=['Сервис временно недоступен, '
                                       'попробуйте через минуту.']), 503

    details = None
    try:
        # Здесь НЕ может быть `with conn:`. Начиная с PyMySQL 1.1
        # Connection.__exit__ вызывает close(), а не commit(): соединение
        # закрывалось ещё до conn.commit() ниже, commit бросал
        # InterfaceError(0, ''), он ловился как pymysql.MySQLError, и
        # регистрация ВСЕГДА отдавала 500 — при этом сервер откатывал всю
        # транзакцию, то есть компания не создавалась ни разу. Статические
        # проверки этого не видят: код синтаксически верен. Транзакцию ведём
        # явно: commit после provision, rollback в except, close в finally.
        with conn.cursor() as cur:
            cur.execute('SELECT id FROM tenants WHERE id = %s', (slug,))
            if cur.fetchone():
                # Slug занят — просим уточнить название, а не молча
                # добавлять суффикс: клиент не поймёт, кто его зарегистрировал.
                raise SlugTaken(slug)
            details = provision(conn, slug, form['company'].strip(),
                                form['email'].strip().lower(),
                                form['fio'].strip(), form['password'],
                                (form.get('did') or '').strip())
        conn.commit()
    except SlugTaken:
        conn.rollback()
        _counters['failed'] += 1
        return render_template(
            'signup.html', prefill=form,
            errors=[f'Компания с именем «{form["company"]}» уже зарегистрирована '
                    f'(код {slug}). Уточните название.']), 409
    except pymysql.MySQLError as exc:
        conn.rollback()
        _counters['failed'] += 1
        logger.exception('регистрация отменена')
        # Текст ошибки БД клиенту не показываем: там имя таблицы и хост сервера.
        return render_template('signup.html', prefill=form,
                               errors=['Не удалось завершить регистрацию, '
                                       'попробуйте ещё раз.']), 500
    finally:
        conn.close()

    _counters['registered'] += 1
    publish_maps_dirty()
    mailed = notify(details, form['email'].strip().lower(),
                    form['fio'].strip(), form['company'].strip())
    logger.info(f'зарегистрирована компания {slug}, письмо={mailed}')
    return render_template('done.html', details=details, mailed=mailed,
                           console_url=CONSOLE_URL, wss_url=WSS_URL)


@app.route('/health')
def health():
    """Рабочий путь (ТЗ п.4.5): не «процесс жив», а «можем писать в БД»."""
    db_ok = True
    detail = ''
    try:
        conn = db()
        with conn.cursor() as cur:
            cur.execute('SELECT 1')
        conn.close()
    except Exception as exc:
        db_ok = False
        detail = str(exc)

    payload = {'service': SERVICE_NAME, 'db': db_ok, 'counters': _counters}
    if detail:
        payload['error'] = detail
    return (jsonify(payload), 200 if db_ok else 503)


def _heartbeat_loop():
    client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT)
    while True:
        try:
            client.set(HEALTH_KEY, json.dumps({
                'status': 'ok', 'service': SERVICE_NAME,
                'registered': _counters['registered'],
                'failed': _counters['failed'], 'ts': time.time(),
            }), ex=HEALTH_TTL)
        except Exception as exc:
            logger.error(f'heartbeat не записан: {exc}')
        time.sleep(HEALTH_INTERVAL)


threading.Thread(target=_heartbeat_loop, daemon=True).start()


if __name__ == '__main__':
    # APP_SIGNUP_PORT, а не PORT: env_file у всех сервисов compose общий
    # (services/.env), и универсальное имя PORT перекрывалось бы на весь стек.
    app.run(host='0.0.0.0',
            port=int(os.environ.get('APP_SIGNUP_PORT', '8890')))

