"""app_summary — суммаризация разговора по готовой транскрибации.

Воркер, а НЕ функция веб-консоли (ТЗ п.8): консоль не должна держать в себе
внешний вызов к LLM на 10-30 секунд и время ожидания клиента.

Источник данных — call_transcriptions (текст лежит там, а не в calls).
Очередь работы = строки с текстом и без саммари; явная кнопка «осуммировать»
ставит summary_requested=1 и такая строка уходит в голову выборки.

Ручной запуск для приёмки:
    docker compose exec app_summary python app.py --once
"""

import argparse
import json
import logging
import os
import threading
import time
from datetime import datetime

import pymysql
import redis
import requests
from dotenv import load_dotenv

load_dotenv()

LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO').upper()

DB_USER = os.environ.get('DB_USER', 'root')
DB_PWD = os.environ.get('DB_PWD', '')
DB_HOST = os.environ.get('DB_HOST', 'mariadb')
DB_PORT = int(os.environ.get('DB_PORT', '3306'))
DB_NAME = os.environ.get('DB_NAME', 'call_center')

REDIS_HOST = os.environ.get('REDIS_HOST', 'redis')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))
SERVICE_NAME = 'app_summary'
HEALTH_KEY = f'scc:health:{SERVICE_NAME}'
HEALTH_TTL = 30
HEALTH_INTERVAL = 10

POLLING_INTERVAL = int(os.environ.get('POLLING_INTERVAL', '60'))
BATCH_SIZE = int(os.environ.get('SUMMARY_BATCH_SIZE', '10'))
# Не крутим один и тот же звонок вечно: после N неудач строка помечается -1.
MAX_ATTEMPTS = int(os.environ.get('SUMMARY_MAX_ATTEMPTS', '3'))

# OpenAI-совместимый chat completions. По умолчанию — YandexGPT через
# /openai/v1, чтобы смена вендора была правкой URL и ключа, а не кода.
LLM_URL = os.environ.get('LLM_URL',
                         'https://llm.api.cloud.yandex.net/openai/v1/chat/completions')
LLM_API_KEY = os.environ.get('LLM_API_KEY', '')
LLM_MODEL = os.environ.get('LLM_MODEL', 'yandexgpt-lite')
LLM_TIMEOUT = int(os.environ.get('LLM_TIMEOUT', '60'))
# Транскрибация длинного разговора в LLM не влезает и стоит денег.
MAX_CHARS = int(os.environ.get('SUMMARY_MAX_CHARS', '24000'))

SUMMARY_ENABLED = bool(LLM_API_KEY and LLM_URL) or bool(
    os.environ.get('SUMMARY_STUB', ''))

logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

connection = None
cursor = None
_counters = {'done': 0, 'failed': 0, 'db_down': False, 'llm_down': False}

PROMPT = ('Сожми разговор в 3-5 пунктов: цель звонка, что обсудили, '
          'договорённости, проблемы клиента. Если саммари уже было, учти его.')


def ensure_db():
    global connection, cursor
    while True:
        try:
            if connection is not None:
                connection.ping(reconnect=True)
                _counters['db_down'] = False
                return
            connection = pymysql.connect(host=DB_HOST, port=DB_PORT,
                                         user=DB_USER, password=DB_PWD,
                                         database=DB_NAME, autocommit=False,
                                         connect_timeout=10,
                                         cursorclass=pymysql.cursors.DictCursor)
            cursor = connection.cursor()
            _counters['db_down'] = False
            return
        except pymysql.err.MySQLError as exc:
            _counters['db_down'] = True
            logger.error(f'Ошибка подключения к базе данных: {exc}')
            connection = None
            time.sleep(5)


def extract_text(row):
    """call_transcriptions.text хранит сырой JSON ответа SPEECH."""
    raw = row.get('text')
    if not raw:
        return ''
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return str(raw)

    # res_speech отдает {"result": {"chunks": [{"alternatives": [{"text": ...}]}]}}
    chunks = (data.get('result') or data).get('chunks') if isinstance(data, dict) else None
    if chunks:
        parts = []
        for chunk in chunks:
            alternatives = chunk.get('alternatives') or []
            if alternatives:
                parts.append(alternatives[0].get('text', ''))
        return ' '.join(p for p in parts if p)

    if isinstance(data, dict) and data.get('text'):
        return data['text']
    return json.dumps(data, ensure_ascii=False)


def call_llm(transcript, previous=None):
    """Сводка через LLM; SUMMARY_STUB=1 — офлайн-заглушка для приёмки п.7."""
    if os.environ.get('SUMMARY_STUB'):
        return f'Сводка (stub) звонка {transcript[:40]}'
    if not SUMMARY_ENABLED:
        raise RuntimeError('LLM_API_KEY / LLM_URL не заданы')

    messages = [{'role': 'system', 'content': PROMPT}]
    user = transcript[:MAX_CHARS]
    if previous:
        user = f'Предыдущее саммари:\n{previous}\n\nРазговор:\n{user}'
    messages.append({'role': 'user', 'content': user})

    response = requests.post(
        LLM_URL,
        headers={'Authorization': f'Api-Key {LLM_API_KEY}',
                 'Content-Type': 'application/json'},
        json={'model': LLM_MODEL, 'messages': messages,
              'temperature': 0.2, 'max_tokens': 512},
        timeout=LLM_TIMEOUT)
    response.raise_for_status()
    data = response.json()
    return data['choices'][0]['message']['content'].strip()


def summarize(row):
    call_id = row['call_id']
    try:
        text = extract_text(row)
    except Exception as exc:
        logger.error(f'Не удалось разобрать транскрибацию {call_id}: {exc}')
        return False

    if len(text.strip()) < 20:
        logger.info(f'Звонок {call_id}: транскрибация слишком короткая')
        return False

    try:
        summary = call_llm(text, row.get('summary'))
    except (requests.RequestException, KeyError, RuntimeError) as exc:
        _counters['llm_down'] = True
        logger.error(f'LLM недоступен для звонка {call_id}: {exc}')
        return False

    _counters['llm_down'] = False
    try:
        cursor.execute(
            'UPDATE call_transcriptions SET summary = %s, summary_status = 1, '
            'summary_requested = 0, updated_at = %s WHERE call_id = %s',
            (summary, datetime.now(), call_id))
        connection.commit()
    except pymysql.err.MySQLError as exc:
        connection.rollback()
        _counters['db_down'] = True
        logger.error(f'Не удалось сохранить саммари {call_id}: {exc}')
        return False

    _counters['done'] += 1
    logger.info(f'Саммари готово для звонка {call_id}')
    return True


def mark_failed(call_id):
    try:
        cursor.execute('UPDATE call_transcriptions SET summary_status = -1 '
                       'WHERE call_id = %s', (call_id,))
        connection.commit()
        _counters['failed'] += 1
    except pymysql.err.MySQLError as exc:
        connection.rollback()
        logger.error(f'Не удалось пометить ошибку саммари {call_id}: {exc}')


def pending_rows():
    """summary_requested в голове: явный запрос пользователя важнее очереди.

    Источник — call_transcriptions (текст лежит там, не в calls), ТЗ п.8.
    План tenant: free — нет; pro — все готовые; premium — только
    category='problem' (calls.category_id через JOIN calls).
    """
    cursor.execute("""
        SELECT ct.call_id, ct.text, ct.summary, ct.attempts, c.category_id
        FROM call_transcriptions ct
        JOIN tenants t ON t.id = ct.tenant_id
        JOIN calls c ON c.id = ct.call_id
        WHERE ct.summary IS NULL
          AND ct.text IS NOT NULL
          AND ct.summary_status <> -1
          AND ct.attempts < %s
          AND t.plan <> 'free'
          AND t.status <> 'suspended'
          AND (t.plan <> 'premium'
               OR c.category_id = (SELECT id FROM call_categories
                                   WHERE slug = 'problem' LIMIT 1))
        ORDER BY ct.summary_requested DESC, ct.call_id ASC
        LIMIT %s
    """, (MAX_ATTEMPTS, BATCH_SIZE))
    return cursor.fetchall()


def run_loop(once=False):
    while True:
        ensure_db()

        if not SUMMARY_ENABLED:
            # Конфиг неполный — это не ошибка звонка, крутить LLM-запросы
            # бессмысленно. Состояние сервиса при этом degraded (см. heartbeat).
            logger.warning('LLM_API_KEY / LLM_URL не заданы — суммаризация '
                           'выключена, жду POLLING_INTERVAL')
            if once:
                return
            time.sleep(POLLING_INTERVAL)
            continue

        try:
            rows = pending_rows()
        except pymysql.err.MySQLError as exc:
            _counters['db_down'] = True
            logger.error(f'Не удалось выбрать задачи: {exc}')
            time.sleep(5)
            if once:
                return
            continue

        for row in rows:
            if summarize(row):
                continue
            bump_attempt(row['call_id'])
            if _counters['llm_down']:
                # LLM лежит — продолжать бессмысленно, остальные звонки
                # только сожгут попытки.
                logger.warning('LLM недоступен, прерываю партию')
                break
            if row.get('attempts', 0) + 1 >= MAX_ATTEMPTS:
                mark_failed(row['call_id'])

        if once:
            return
        logger.info(f'Жду {POLLING_INTERVAL} секунд...')
        time.sleep(POLLING_INTERVAL)



def bump_attempt(call_id):
    try:
        cursor.execute('UPDATE call_transcriptions '
                       'SET attempts = attempts + 1 WHERE call_id = %s',
                       (call_id,))
        connection.commit()
    except pymysql.err.MySQLError as exc:
        connection.rollback()
        logger.error(f'Не удалось увеличить attempts {call_id}: {exc}')


def heartbeat():
    client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT)
    while True:
        # См. app_snd_trns: 'disabled' (опция выключена конфигурацией) и
        # 'degraded' (опция должна работать, но не может) — разные состояния.
        if not SUMMARY_ENABLED:
            status = 'disabled'
        elif _counters['db_down'] or _counters['llm_down']:
            status = 'degraded'
        else:
            status = 'ok'
        try:
            client.set(HEALTH_KEY, json.dumps({
                'status': status,
                'enabled': SUMMARY_ENABLED,
                'done': _counters['done'],
                'failed': _counters['failed'],
                'ts': time.time(),
            }), ex=HEALTH_TTL)
        except Exception as exc:
            logger.error(f'Не удалось записать heartbeat: {exc}')
        time.sleep(HEALTH_INTERVAL)


def main():
    parser = argparse.ArgumentParser(description='app_summary worker')
    parser.add_argument('--once', action='store_true',
                        help='обработать доступные задачи и выйти (для приёмки)')
    args = parser.parse_args()

    threading.Thread(target=heartbeat, daemon=True).start()
    run_loop(once=args.once)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        logger.info('Прервано пользователем.')
    finally:
        if connection is not None:
            connection.close()

