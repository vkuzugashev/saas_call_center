import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, MetaData, Table, Boolean, String, Integer, BigInteger, Column, DateTime, Text, JSON

load_dotenv()

db_user = os.environ.get('DB_USER')
db_pwd = os.environ.get('DB_PWD')
db_host = os.environ.get('DB_HOST', 'mariadb')
db_port = os.environ.get('DB_PORT', '3306')
db_name = os.environ.get('DB_NAME', 'call_center')
db_url = f'mysql+pymysql://{db_user}:{db_pwd}@{db_host}:{db_port}/{db_name}'
db = create_engine(db_url, echo=False, pool_pre_ping=True, pool_recycle=3600)

metadata = MetaData()

# Схема таблицы создаётся services/mariadb/initdb/03-calls.sql, а не SQLAlchemy:
# партиционирование по call_start через SQLAlchemy Core не выражается.
#
# ВАЖНО: колонок transcription / dialog здесь больше нет. Текст транскрибации
# лежит в call_transcriptions (02-saas.sql), иначе 10-50 КБ на звонок оседали
# бы в самой горячей таблице журнала.
table_calls = Table('calls', metadata,
    Column('id', BigInteger, primary_key=True, autoincrement='auto'),
    Column('tenant_id', String(32), nullable=False),
    Column('caller', String(24), nullable=False),
    Column('callee', String(24), nullable=False),
    Column('caller_id', String(64), nullable=True),
    Column('callee_id', String(64), nullable=True),
    Column('contact_id', BigInteger, nullable=True),
    Column('call_start', DateTime, nullable=False, primary_key=True),
    Column('call_end', DateTime, nullable=True),
    Column('call_status', String(50), nullable=True),
    Column('category_id', Integer, nullable=True),
    Column('record_file', String(255), nullable=True),
    Column('transcription_id', String(255), nullable=True),
    Column('transcription_status', Integer, nullable=False, default=0),
)

# Отклонённые сообщения. Без этой таблицы "потерянный звонок" неотличим от
# "звонка, которого не было".
table_calls_dlq = Table('calls_dlq', metadata,
    Column('id', BigInteger, primary_key=True, autoincrement='auto'),
    Column('reason', String(255), nullable=False),
    Column('body', Text, nullable=False),
    Column('created_at', DateTime, nullable=True),
)

table_users = Table('users', metadata,
    Column('id', Integer, primary_key=True),
    Column('tenant_id', String(32), nullable=True),
    Column('username', String(50), unique=True, nullable=False),
    Column('fio', String(200), nullable=False),
    Column('phone', String(11), nullable=False))

# Контакты теперь на tenant (ТЗ п.9). Таблица contacts остаётся только для
# чтения старых данных и удалена миграцией.
table_contacts = Table('tenant_contacts', metadata,
    Column('id', BigInteger, primary_key=True, autoincrement='auto'),
    Column('tenant_id', String(32), nullable=False),
    Column('name', String(200), nullable=False),
    Column('phone', String(24), nullable=False),
    Column('email', String(200), nullable=True),
    Column('tags', String(255), nullable=True),
    # ТЗ v3.0 Правка А. Авто-лид из звонка заводится с contact_type='lead' и
    # source='auto' — иначе он неотличим от загруженного CSV (приёмка п.14).
    Column('contact_type', String(20), nullable=True),
    Column('owner_user_id', BigInteger, nullable=True),
    Column('source', String(10), nullable=True),
    Column('created_at', DateTime, nullable=True),
    Column('updated_at', DateTime, nullable=True),
)


