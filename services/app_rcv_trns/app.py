import os
import time
import json
import logging
import threading
from datetime import datetime
from dotenv import load_dotenv
import pymysql
import requests
import json

# Загрузим переменные окружения из .env файла
load_dotenv()

# Переменные окружения
# Настройки БД
DB_USER = os.getenv("DB_USER")
DB_PWD = os.getenv("DB_PWD")
DB_HOST = os.getenv("DB_HOST", "mariadb")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_NAME = os.getenv("DB_NAME", "call_center")

# Redis — heartbeat состояния сервиса (ТЗ п.4)
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
SERVICE_NAME = "app_rcv_trns"
HEALTH_KEY = f"scc:health:{SERVICE_NAME}"
HEALTH_TTL = 30
HEALTH_INTERVAL = 10

# URL подключения к базе данных
DB_URL = f"mysql+pymysql://{DB_USER}:{DB_PWD}@{DB_HOST}/{DB_NAME}"

# Уровень логирования
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# SPEECH
SPEECH_API_SECRET_KEY = os.getenv("SPEECH_API_SECRET_KEY")  # Обратите внимание на переименование переменной
SPEECH_API_ENDPOINT = "https://operation.api.cloud.yandex.net//operations"

# Интервал опроса базы данных (в секундах)
POLLING_INTERVAL = int(os.getenv("POLLING_INTERVAL", "300"))  # По умолчанию 5 минут

# Настройка логирования
logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

# Подключение к базе данных
connection = None
cursor = None
_counters = {'done': 0, 'failed': 0, 'db_down': False}


def ensure_db():
    """Переподключение вместо exit(1).

    Исходная версия выходила из процесса при первой неудачной попытке:
    рестарт MariaDB (или `compose up` на пустом томе) убивал воркер навсегда,
    и healthcheck контейнера этого не видел — процесс-то не оставался жив.
    """
    global connection, cursor
    while True:
        try:
            if connection is not None:
                connection.ping(reconnect=True)
                _counters['db_down'] = False
                return
            connection = pymysql.connect(host=DB_HOST,
                                         port=DB_PORT,
                                         user=DB_USER,
                                         password=DB_PWD,
                                         database=DB_NAME,
                                         autocommit=False,
                                         connect_timeout=10)
            cursor = connection.cursor(pymysql.cursors.DictCursor)
            _counters['db_down'] = False
            return
        except pymysql.err.MySQLError as exc:
            _counters['db_down'] = True
            logger.error(f"Ошибка подключения к базе данных: {exc}")
            connection = None
            time.sleep(5)



def process_dialogue(dialogue_data):
    channels = dialogue_data['response']['chunks']
    dialog_parts = []  # Список для хранения всех реплик

    # Парсим данные по каналам и добавляем в общий список
    for chunk in channels:
        channel_tag = chunk['channelTag']
        alternatives = chunk['alternatives'][0]  # Берём первую альтернативу
        words = alternatives['words']
        text = alternatives['text']

        # Собираем слова по времени
        words.sort(key=lambda x: float(x['startTime'].strip('s')))  # Сортируем слова по времени
        channel_words = [word['word'] for word in words]
        full_text = ' '.join(channel_words)

        # Добавляем в список с указанием канала и времени начала
        start_time = float(words[0]['startTime'].strip('s'))
        dialog_parts.append({
            'channel': channel_tag,
            'time': start_time,
            'text': full_text
        })

    # Сортируем по времени
    dialog_parts.sort(key=lambda x: x['time'])

    # Формируем итоговый диалог
    formatted_dialogue = ""
    for part in dialog_parts:
        formatted_dialogue += f"[{part['channel']}]: {part['text']}\n"

    return formatted_dialogue

# Функция для проверки статуса задания
def check_transcription_status(transcription_id):
    url = f'{SPEECH_API_ENDPOINT}/{transcription_id}'
    headers = {
        'Authorization': f'Api-Key {SPEECH_API_SECRET_KEY}',  # Убедитесь, что здесь используется правильный ключ
    }
    try:
        response = requests.get(url, headers=headers)
        response.raise_for_status()  # Проверка на успешный ответ
        return response.json()
    except requests.HTTPError as e:
        logger.error(f"Ошибка при проверке статуса транскрибации: {e}")
        return {}
    except requests.RequestException as e:
        logger.error(f"Ошибка при запросе статуса транскрибации: {e}")
        return {}

# Функция для обновления статуса транскрибации в базе данных
def save_transcription(call_id, tenant_id, status, result, dialog=None):
    """Текст пишется в call_transcriptions, а НЕ в calls.

    10-50 КБ текста на звонок в самой горячей таблице журнала — это
    раздувание страниц, медленный журнал и медный бэкап (ТЗ п.8).

    ВАЖНО: в исходной версии эта функция имела 4 параметра, а в ветке ошибки
    вызывалась с тремя (app.py:139) — первый же неудачный результат SPEECH
    ронял весь воркер TypeError-ом.
    """
    payload = json.dumps(result, ensure_ascii=False) if result is not None else None
    try:
        cursor.execute("""
            INSERT INTO call_transcriptions
                (call_id, tenant_id, text, dialog, summary_status, created_at)
            VALUES (%s, %s, %s, %s, 0, %s)
            ON DUPLICATE KEY UPDATE
                text = VALUES(text),
                dialog = VALUES(dialog),
                summary_status = 0
        """, (call_id, tenant_id, payload, dialog, datetime.now()))
        cursor.execute("""
            UPDATE calls SET transcription_status = %s WHERE id = %s
        """, (status, call_id))
        connection.commit()
    except pymysql.err.MySQLError as exc:
        connection.rollback()
        _counters['db_down'] = True
        logger.error(f'Не удалось сохранить транскрибацию звонка {call_id}: {exc}')


# Функция для периодической проверки статуса транскрибации
def poll_and_update_transcriptions():
    while True:
        ensure_db()
        # Получаем все записи, у которых есть transcription_id, но нет is_transcription
        try:
            cursor.execute("""
                SELECT id, tenant_id, transcription_id
                FROM calls
                WHERE transcription_id IS NOT NULL AND transcription_status = 0
                LIMIT 500
            """)
            records = cursor.fetchall()
        except pymysql.err.MySQLError as exc:
            logger.error(f'Не удалось выбрать звонки: {exc}')
            time.sleep(5)
            continue

        for record in records:
            call_id, tenant_id, transcription_id = (
                record['id'], record['tenant_id'], record['transcription_id'])
            logger.info(f"Проверяю статус транскрибации для звонка с ID: {call_id}")

            # Получаем результат транскрибации
            response = check_transcription_status(transcription_id)
            logger.debug(f'Получен ответ: {response}')
            status = response.get('done', False)
            error = response.get('error', None)
            if status and error is None:
                logger.info("Транскрибация завершена!")
                dialog = process_dialogue(response)
                save_transcription(call_id, tenant_id,
                                   1, response.get('response'), dialog)
                _counters['done'] += 1
            elif status and error is not None:
                logger.error("Возникла ошибка при выполнении транскрибации.")
                save_transcription(call_id, tenant_id, -1, error)  # Ставим статус -1
                _counters['failed'] += 1
            else:
                logger.info(f"Статус транскрибации: {status}.")

        logger.info(f"Жду {POLLING_INTERVAL} секунд...")
        time.sleep(POLLING_INTERVAL)


def heartbeat():
    import redis as redis_lib
    client = redis_lib.Redis(host=REDIS_HOST, port=REDIS_PORT)
    while True:
        status = 'degraded' if _counters['db_down'] else 'ok'
        try:
            client.set(HEALTH_KEY, json.dumps({
                'status': status,
                'done': _counters['done'],
                'failed': _counters['failed'],
                'ts': time.time(),
            }), ex=HEALTH_TTL)
        except Exception as exc:
            logger.error(f'Не удалось записать heartbeat: {exc}')
        time.sleep(HEALTH_INTERVAL)


# Основной цикл программы
try:
    threading.Thread(target=heartbeat, daemon=True).start()
    poll_and_update_transcriptions()
except KeyboardInterrupt:
    logger.info("\nПрервано пользователем.")
finally:
    if connection is not None:
        connection.close()
