import os
import sys
import tempfile
import threading
import json
from dotenv import load_dotenv
import pymysql
import requests
import time
import logging
import boto3
from botocore.client import Config

# Загрузим переменные окружения из .env файла
load_dotenv()

# Переменные окружения
# Настройки БД
DB_USER = os.getenv("DB_USER")
DB_PWD = os.getenv("DB_PWD")
DB_HOST = os.getenv("DB_HOST")
DB_NAME = os.getenv("DB_NAME")

# URL подключения к базе данных
DB_URL = f"mysql+pymysql://{DB_USER}:{DB_PWD}@{DB_HOST}/{DB_NAME}"

# Уровень логирования
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# Настройки для Yandex Object Storage
# Имя бакета было зашито в коде ("penart-record") — на чистой машине это чужой
# бакет. Теперь только из окружения.
YOS_ACCESS_KEY_ID = os.getenv("YOS_ACCESS_KEY_ID")
YOS_SECRET_ACCESS_KEY = os.getenv("YOS_SECRET_ACCESS_KEY")
YOS_BUCKET_NAME = os.getenv("YOS_BUCKET_NAME")
YOS_REGION = os.getenv("YOS_REGION", "ru-central1")
YOS_ENDPOINT_URL = os.getenv("YOS_ENDPOINT_URL", "https://storage.yandexcloud.net")

# SPEECH
SPEECH_API_SECRET_KEY = os.getenv("SPEECH_API_SECRET_KEY")
SPEECH_API_ENDPOINT = "https://transcribe.api.cloud.yandex.net/speech/stt/v2/longRunningRecognize"
SPEECH_MODEL = os.getenv("SPEECH_MODEL")

# Интервал опроса базы данных (в секундах)
POLLING_INTERVAL = int(os.getenv("POLLING_INTERVAL", "900"))  # По умолчанию 15 минут

ASTERISK_RECORD_URL  = os.getenv('ASTERISK_RECORD_URL','http://asterisk:8088/static')

# Redis — heartbeat состояния сервиса (ТЗ п.4)
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
SERVICE_NAME = "app_snd_trns"
HEALTH_KEY = f"scc:health:{SERVICE_NAME}"
HEALTH_TTL = 30
HEALTH_INTERVAL = 10

# Настройки транскрибации включаются, только если задан бакет и ключи.
TRANSCRIPTION_ENABLED = bool(YOS_BUCKET_NAME and YOS_ACCESS_KEY_ID
                             and SPEECH_API_SECRET_KEY)


# Настройка логирования
logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

# Подключение к базе данных
def connect_db():
    return pymysql.connect(host=DB_HOST,
                           user=DB_USER,
                           password=DB_PWD,
                           database=DB_NAME,
                           autocommit=True,
                           connect_timeout=10)


connection = None
cursor = None


def ensure_db():
    """MariaDB поднимается дольше, чем alpine-контейнер с Python.

    Исходная версия делала exit(1) при первой неудачной попытке — при
    `compose up` после перезагрузки хоста воркер умирал и не возвращался.
    """
    global connection, cursor
    while True:
        try:
            connection = connect_db()
            cursor = connection.cursor(pymysql.cursors.DictCursor)
            return
        except pymysql.err.MySQLError as exc:
            logger.error(f"Ошибка подключения к базе данных: {exc}")
            time.sleep(5)


# Создаем временный каталог для скачиваемых файлов
TEMP_DIR = tempfile.mkdtemp()

# Функция для скачивания файла по ссылке
def download_file(record_file, save_path):
    url = ASTERISK_RECORD_URL.rstrip('/') + '/' + record_file.lstrip('/')
    try:
        response = requests.get(url, stream=True, timeout=60)
        response.raise_for_status()  # Проверка успешного ответа
        with open(save_path, 'wb') as file:
            for chunk in response.iter_content(chunk_size=8192):
                file.write(chunk)
        logger.info(f"Файл успешно скачан и сохранен в {save_path}")
        return save_path
    except requests.exceptions.RequestException as e:
        logger.error(f"Ошибка при скачивании файла: {e}")
        return None

# Функция для загрузки файла в Yandex Object Storage
def upload_file_to_yos_bucket(file_path, object_name):
    session = boto3.session.Session()
    s3 = session.resource(
        service_name="s3",
        endpoint_url=YOS_ENDPOINT_URL,
        aws_access_key_id=YOS_ACCESS_KEY_ID,
        aws_secret_access_key=YOS_SECRET_ACCESS_KEY,
        config=Config(signature_version="s3v4"),
        region_name=YOS_REGION
    )

    bucket = s3.Bucket(YOS_BUCKET_NAME)
    bucket.upload_file(file_path, object_name)
    uploaded_url = f"{YOS_ENDPOINT_URL}/{YOS_BUCKET_NAME}/{object_name}"
    logger.info(f"Файл успешно загружен в Yandex Object Storage: {uploaded_url}")

    # Возвращаем публичную ссылку на файл
    return uploaded_url


# Функция для отправки запроса на распознавание речи
def recognize_audio(record_file):
    headers = {"Authorization": f"Api-Key {SPEECH_API_SECRET_KEY}"}
    payload = {"config": {
                    "specification": { 
                        "model": SPEECH_MODEL,    #general - основной режим, deferred-general - отложенный
                        "audioEncoding": "LINEAR16_PCM", 
                        "sampleRateHertz": "8000",
                        "audioChannelCount": 2,
                        "languageCode": "ru-RU"
                    }
                }, 
                "audio": {
                    "uri": record_file
                }
            }
    
    retries = 0
    while retries < 3:  # Максимум 3 попытки
        try:
            response = requests.post(SPEECH_API_ENDPOINT, headers=headers, json=payload)
            if response.ok:
                return response.json().get("id")
            else:
                logger.error(f"Ошибка распознавания речи: статус-код {response.status_code}")
                retries += 1
                continue
        except requests.exceptions.RequestException as e:
            logger.error(f"Ошибка отправки запроса на распознавание: {e}")
            retries += 1
            continue
    return None

def _run_batch():
    """Одна партия выборки+обработки (без сна). Возвращает число строк."""
    ensure_db()
    try:
        # Транскрибация — платная функция: она включена только там, где её
        # оплатят (ТЗ п.8). Три строки по плану tenant:
        #   free    — нет (исключены);
        #   pro     — все звонки с записью;
        #   premium — только category='problem' (calls.category_id).
        # JOIN calls даёт category_id; call_categories.slug='problem' — id
        # категории (заводится миграцией/seed; нет строки → premium молчит).
        cursor.execute("""
            SELECT c.id, c.record_file, c.tenant_id
            FROM calls c
            JOIN tenants t ON t.id = c.tenant_id
            WHERE c.call_status = 'ANSWER'
              AND c.record_file IS NOT NULL
              AND c.transcription_id IS NULL
              AND t.plan <> 'free'
              AND t.status <> 'suspended' AND t.status <> 'deleted'
              AND (t.plan <> 'premium'
                   OR c.category_id = (SELECT id FROM call_categories
                                       WHERE slug = 'problem' LIMIT 1))
            LIMIT 100
        """)
        records = cursor.fetchall()
    except pymysql.err.MySQLError as exc:
        logger.error(f'Не удалось выбрать звонки: {exc}')
        time.sleep(5)
        return 0

    for record in records:
        call_id, record_file, tenant_id = (record["id"],
                                           record["record_file"],
                                           record["tenant_id"])
        logger.info(f"Пытаемся распознать звонок {call_id} tenant {tenant_id}")

        downloaded_file_path = os.path.join(TEMP_DIR, f"{call_id}.wav")
        if not download_file(record_file, downloaded_file_path):
            logger.error(f"Не удалось скачать файл для звонка с ID: {call_id}")
            continue

        try:
            # Ключ в бакете повторяет раскладку записей на диске:
            # <tenant_id>/<call_id>.wav — иначе пятьдесят компаний лежат
            # в одном префиксе и раздать их по доступу нельзя.
            yos_object_name = f"{tenant_id}/{call_id}.wav"
            yos_file_uri = upload_file_to_yos_bucket(downloaded_file_path,
                                                    yos_object_name)
            transcription_id = recognize_audio(yos_file_uri)
            if transcription_id:
                cursor.execute("""
                    UPDATE calls
                    SET transcription_id = %s
                    WHERE id = %s
                """, (transcription_id, call_id))
                logger.info(f"Успешно создано задание с transcription_id: {transcription_id}")
            else:
                logger.warning(f"Не создать задание с ID: {call_id}")
        except Exception as exc:
            logger.error(f"Ошибка обработки звонка {call_id}: {exc}")
        finally:
            try:
                os.remove(downloaded_file_path)
            except OSError as exc:
                logger.error(f"Ошибка при удалении временного файла: {exc}")
    return len(records)


# Основная функция для периодического опроса базы данных
def poll_and_process_records():
    while True:
        _run_batch()
        logger.info(f"Жду {POLLING_INTERVAL} секунд...")
        time.sleep(POLLING_INTERVAL)


def heartbeat():
    import redis as redis_lib
    client = redis_lib.Redis(host=REDIS_HOST, port=REDIS_PORT)
    while True:
        # Три состояния, а не два. 'degraded' = сломано то, что должно работать
        # (легла БД); 'disabled' = функция намеренно выключена отсутствием
        # конфигурации (ключи YOS не заведены). Прежнее сведение их в одно
        # делало /health вечно 'degraded' на любой dev-среде без внешних
        # сервисов, и отличить настоящую поломку от «просто не включено»
        # было нельзя — а пункт 10 приёмки читает именно /health.
        if not TRANSCRIPTION_ENABLED:
            status = 'disabled'
        elif connection is None:
            status = 'degraded'
        else:
            status = 'ok'
        try:
            client.set(HEALTH_KEY, json.dumps({
                'status': status,
                'enabled': TRANSCRIPTION_ENABLED,
                'db_connected': connection is not None,
                'ts': time.time(),
            }), ex=HEALTH_TTL)
        except Exception as exc:
            logger.error(f'Не удалось записать heartbeat: {exc}')
        time.sleep(HEALTH_INTERVAL)


def _run_batch_once():
    """Одна партия без сна — для приёмки п.7/офлайн-проверки фильтра."""
    return _run_batch()


try:
    threading.Thread(target=heartbeat, daemon=True).start()
    if '--once' in sys.argv:
        _run_batch_once()
    else:
        poll_and_process_records()
except KeyboardInterrupt:
    logger.info("\nПрервано пользователем.")
finally:
    if connection is not None:
        connection.close()
