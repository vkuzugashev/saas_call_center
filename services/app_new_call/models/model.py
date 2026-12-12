import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, MetaData, Table, String, Integer, BigInteger, Column, JSON

load_dotenv()

db_user = os.environ.get('DB_USER', os.environ.get('DB_USERNAME', 'root'))
db_pwd = os.environ.get('DB_PWD', '1234567')
db_host = os.environ.get('DB_HOST', 'mariadb')
db_port = os.environ.get('DB_PORT', 3306)
db_name = os.environ.get('DB_NAME', 'call_center')
db_url = f'mysql+pymysql://{db_user}:{db_pwd}@{db_host}:{db_port}/{db_name}'

db = create_engine(db_url, echo=False, pool_pre_ping=True, pool_recycle=3600)
metadata = MetaData()

table_users = Table('users', metadata,
    Column('id', Integer, primary_key=True),
    Column('tenant_id', String(32)),
    Column('username', String(50), unique=True, nullable=False),
    Column('fio', String(200), nullable=False),
    Column('phone', String(11), nullable=False))

# Контакты на tenant (ТЗ п.9): поиск по номеру идёт всегда внутри tenant-а,
# иначе оператор одной компании видит ФИО и договоры клиента другой.
table_contacts = Table('tenant_contacts', metadata,
    Column('id', BigInteger, primary_key=True),
    Column('tenant_id', String(32), nullable=False),
    Column('name', String(200), nullable=False),
    Column('phone', String(24), nullable=False),
    Column('email', String(200)),
    Column('tags', String(255)),
    # Правка А: карточка звонка показывает, лид это или клиент, — без этого
    # оператор не отличит нового номера от постоянного клиента.
    Column('contact_type', String(20)),
    Column('source', String(10)))

# Правка Г (ТЗ п.9.4): настройка исходящего webhook — одна строка на компанию.
table_webhook = Table('tenant_webhook', metadata,
    Column('tenant_id', String(32), primary_key=True),
    Column('url', String(500)),
    Column('ev_start', Integer),
    Column('ev_end', Integer),
    Column('ev_missed', Integer),
    Column('ev_lead', Integer))

