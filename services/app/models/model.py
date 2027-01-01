from contextlib import contextmanager
from datetime import datetime, timezone
import os
from typing import Optional
from flask_login import UserMixin
from sqlalchemy import JSON, Boolean, BigInteger, Column, DateTime, ForeignKey, Integer, SmallInteger, String, Text, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session, sessionmaker
from werkzeug.security import generate_password_hash, check_password_hash
import hashlib
from dotenv import load_dotenv

load_dotenv()

DB_DRIVER = os.getenv('DB_DRIVER')
DB_HOST = os.getenv('DB_HOST')
DB_PORT = int(os.getenv('DB_PORT', 3306))
DB_USER = os.getenv('DB_USER')
DB_PWD = os.getenv('DB_PWD')
DB_NAME = os.getenv('DB_NAME')
MANAGER_USER = os.getenv('APP_MANAGER_USER')
MANAGER_PWD = os.getenv('APP_MANAGER_PWD')

# Формируем строку подключения к базе данных
DATABASE_URI = f'{DB_DRIVER}+pymysql://{DB_USER}:{DB_PWD}@{DB_HOST}:{DB_PORT}/{DB_NAME}?charset=utf8mb4'

engine = create_engine(DATABASE_URI)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

class Base(DeclarativeBase):
    __abstract__ = True
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,        
        default=func.now(),         # Устанавливаем текущее время по умолчанию        
        onupdate=func.now()         # Обновляем время при каждом обновлении записи        
    )


class AsteriskBase(DeclarativeBase):
    """Отдельный Base для таблиц, которым принадлежит Asterisk.

    У ps_endpoints / ps_auths / ps_aors нет колонки updated_at — её добавлял
    общий Base, и любой INSERT через эти модели падал с «Unknown column
    'updated_at' in 'field list'». Разделяем намеренно: наша схема и схема
    Asterisk живут по разным правилам.
    """
    __abstract__ = True


class LogBase(DeclarativeBase):
    """Таблицы без updated_at.

    calls — партиционированная таблица журнала, в которую идёт постоянная
    запись. Колонка DATETIME с ON UPDATE CURRENT_TIMESTAMP там стоит дорогих
    страниц и ни на что не влияет: строка звонка не «редактируется», она
    дописывается (call_end, transcription_status). Схема задаётся initdb, и
    соответствовать ей должен и класс.
    """
    __abstract__ = True



class User(Base, UserMixin):
    __tablename__ = 'users'

    id: Mapped[int] = mapped_column(primary_key=True)
    # Компания пользователя. NULL только у технического/супер-администратора:
    # весь выборочный код обязан требовать совпадения tenant_id с tenant_id
    # строки calls, иначе журнал одной компании виден другой.
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    fio: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(11))
    # Хранится хеш пароля   
    password_hash: Mapped[str] = mapped_column(String(256), use_existing_column=True)  # Хранится хеш пароля    
    # Администратор компании: вправе менять номера, транк и входящий маршрут.
    # Оператор — только журнал и контакты своей компании.
    is_admin: Mapped[int] = mapped_column(SmallInteger, default=0)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f'<User {self.username}>'

class Call(LogBase):
    __tablename__ = 'calls'
    
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # Схема таблицы — services/mariadb/initdb/03-calls.sql (партиционирование по
    # call_start). PK составной (id, call_start), требование партиционированной
    # таблицы; выборки по id остаются валидными.
    tenant_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    caller: Mapped[str] = mapped_column(String(24))
    callee: Mapped[str] = mapped_column(String(24))
    caller_id: Mapped[Optional[str]] = mapped_column(String(64))
    callee_id: Mapped[Optional[str]] = mapped_column(String(64))
    contact_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    call_start: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    call_end: Mapped[Optional[datetime]]
    call_status: Mapped[str] = mapped_column(String(50))
    category_id: Mapped[Optional[int]] = mapped_column(Integer)
    record_file: Mapped[Optional[str]] = mapped_column(String(255))
    transcription_id: Mapped[Optional[str]] = mapped_column(String(255))
    transcription_status: Mapped[int] = mapped_column(default=0)
    # transcription / dialog убраны: текст лежит в call_transcriptions.
    
    def __repr__(self):
        return f'<Call {self.caller} -> {self.callee}>'


class CallTranscription(Base):
    """Текст транскрибации и саммари — отдельной таблицей (ТЗ п.8).

    10-50 КБ текста на звонок в самой горячей таблице журнала раздувают
    страницы и замедляют выборку списка звонков.
    """
    __tablename__ = 'call_transcriptions'

    call_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    text: Mapped[Optional[str]] = mapped_column(Text)
    dialog: Mapped[Optional[str]] = mapped_column(Text)
    summary: Mapped[Optional[str]] = mapped_column(Text)
    summary_requested: Mapped[int] = mapped_column(SmallInteger, default=0)
    summary_status: Mapped[int] = mapped_column(SmallInteger, default=0)
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0)


class TenantInboundConfig(Base):
    """tenant_inbound_config — настройки входящего звонка (ТЗ п.7, экран 2).

    Одна строка на компанию. Это замена «строки в realtime extensions» для
    варианта «наполняет»: диалплан [tenant-in] читает эти поля через func_odbc
    в момент звонка, поэтому после UPDATE не нужен ни reload, ни перезапуск.

    greeting_file — путь относительно каталога sounds/ и БЕЗ расширения:
    Asterisk сам подставит доступный формат (tenant/acme/greeting).
    """
    __tablename__ = 'tenant_inbound_config'

    tenant_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    queue_name: Mapped[str] = mapped_column(String(128))
    greeting_file: Mapped[str] = mapped_column(String(255), default='')
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=60)
    voicemail_exten: Mapped[Optional[str]] = mapped_column(String(24))
    recording: Mapped[int] = mapped_column(SmallInteger, default=1)


class TenantDidMap(LogBase):
    """tenant_did_map — городской номер -> компания (читает func_odbc).

    Без updated_at: таблица только читается диалпланом и перезаписывается
    экраном «Транки», колонка не нужна. Логическая группа с calls — отсюда
    LogBase, а не Base.
    """
    __tablename__ = 'tenant_did_map'

    did: Mapped[str] = mapped_column(String(24), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(32), nullable=False,
                                           index=True)
    trunk_endpoint: Mapped[Optional[str]] = mapped_column(String(80))


class Queue(LogBase):
    """queue_table — realtime-очередь app_queue (семья "queues").

    Схема принадлежит Asterisk, поэтому колонки — ровно те, что читает
    app_queue.c, а имена опций с дефисом пишутся через подчёркивание.
    Очереди НЕТ в queues.conf: одна строка в файле заставила бы app_queue
    игнорировать БД и вернула бы queue reload.
    """
    __tablename__ = 'queue_table'

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    context: Mapped[Optional[str]] = mapped_column(String(80))
    musicclass: Mapped[Optional[str]] = mapped_column(String(80))
    strategy: Mapped[Optional[str]] = mapped_column(String(16))
    timeout: Mapped[Optional[int]] = mapped_column(Integer)
    retry: Mapped[Optional[int]] = mapped_column(Integer)
    wrapuptime: Mapped[Optional[int]] = mapped_column(Integer)
    maxlen: Mapped[Optional[int]] = mapped_column(Integer)
    description: Mapped[Optional[str]] = mapped_column(String(255))


class QueueMember(LogBase):
    """queuemember_table — члены очереди (семья "queue_members").

    Колонка называется queue_name, не name, и обязательны paused / uniqueid /
    reason_paused: app_queue при загрузке модуля проверяет их наличие и
    отказывается работать с realtime-очередями без них (app_queue.c).
    """
    __tablename__ = 'queuemember_table'

    uniqueid: Mapped[int] = mapped_column(Integer, primary_key=True,
                                          autoincrement=True)
    queue_name: Mapped[str] = mapped_column(String(128), index=True)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    interface: Mapped[str] = mapped_column(String(128))
    membername: Mapped[Optional[str]] = mapped_column(String(128))
    state_interface: Mapped[Optional[str]] = mapped_column(String(128))
    paused: Mapped[int] = mapped_column(SmallInteger, default=0)
    penalty: Mapped[Optional[int]] = mapped_column(Integer)
    reason_paused: Mapped[Optional[str]] = mapped_column(String(80))


class TrunkProvider(Base):
    """trunk_providers — справочник операторов связи (ТЗ п.7, экран 3).

    Ведёт площадка, не клиент: добавление провайдера означает identify по
    домену в pjsip.conf, а это файл и reload. Клиент лишь выбирает из списка.
    """
    __tablename__ = 'trunk_providers'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    host: Mapped[str] = mapped_column(String(200))
    port: Mapped[int] = mapped_column(Integer, default=5060)
    scheme: Mapped[str] = mapped_column(String(10), default='sip')
    allow: Mapped[str] = mapped_column(String(100), default='alaw,ulaw')
    description: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    active: Mapped[int] = mapped_column(SmallInteger, default=1)

    def __repr__(self):
        return f'<TrunkProvider {self.name}>'


class Contact(Base):
    """Контакты компании (ТЗ п.9).

    Заменил таблицу contacts: прежняя была одна на всех, и оператор одной
    компании видел ФИО и договоры клиента другой.
    """
    __tablename__ = 'tenant_contacts'

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(24))
    email: Mapped[Optional[str]] = mapped_column(String(200))
    tags: Mapped[Optional[str]] = mapped_column(String(255))
    # Правка А (ТЗ п.9.1). contact_type — тег строки, а не лид-сущность:
    # воронки, стадий и «преобразования лида» в продукте нет (ТЗ п.13).
    contact_type: Mapped[str] = mapped_column(String(20), default='contact')
    owner_user_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(10), default='manual')
    # Колонка обязана быть в модели, а не только в БД. created_at стоит в
    # схеме как NOT NULL DEFAULT CURRENT_TIMESTAMP (initdb), её заполняет
    # загрузка CSV, её читает CSV-экспорт и GET /api/v1/contacts. Без неё
    # mysql_insert(Contact).values(...) падает на «Unconsumed column names:
    # created_at», а чтение бьётся об AttributeError — то есть весь API п.9.5
    # отвечает 500, хотя таблица в базе полностью готова.
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())

    def __repr__(self):
        return f'<Contact {self.name}>'


class CallCategory(Base):
    __tablename__ = 'call_categories'
    
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))

    def __repr__(self):
        return f'<CallCategory {self.name}>'


class PJSIPEndpoint(AsteriskBase):
    """ps_endpoints — таблица Asterisk, а не наша.

    Колонки строго те, что объявлены в
    services/mariadb/initdb/01-realtime-asterisk.sql. Раньше здесь висели
    department и fio с ForeignKey на ps_aors/ps_auths:

      * department/fio — не поля endpoint-а, sorcery их не знает; человекочитаемые
        данные переехали в tenant_extensions;
      * ForeignKey в реальной схеме Asterisk нет (см. contrib/ast-db-manage), и
        он заставлял бы вставлять aor/auth раньше endpoint-а;
      * updated_at от общего Base в таблице Asterisk тоже нет — поэтому класс
        наследует AsteriskBase.
    """
    __tablename__ = "ps_endpoints"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    transport: Mapped[Optional[str]] = mapped_column(String(40))
    aors: Mapped[Optional[str]] = mapped_column(String(200))
    auth: Mapped[Optional[str]] = mapped_column(String(40))
    context: Mapped[Optional[str]] = mapped_column(String(40))
    disallow: Mapped[Optional[str]] = mapped_column(String(200))
    allow: Mapped[Optional[str]] = mapped_column(String(200))
    direct_media: Mapped[Optional[str]] = mapped_column(String(20))
    rewrite_contact: Mapped[Optional[str]] = mapped_column(String(20))
    media_address: Mapped[Optional[str]] = mapped_column(String(80))
    rtp_symmetric: Mapped[Optional[str]] = mapped_column(String(20))
    dtls_auto_generate_cert: Mapped[Optional[str]] = mapped_column(String(20))
    webrtc: Mapped[Optional[str]] = mapped_column(String(20))
    language: Mapped[Optional[str]] = mapped_column(String(40))
    tenantid: Mapped[Optional[str]] = mapped_column(String(80))


class Tenant(Base):
    """Компания. plan/status/max_* — то, чем отличается тариф (ТЗ п.7)."""
    __tablename__ = 'tenants'

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    plan: Mapped[str] = mapped_column(String(16), default='free')
    status: Mapped[str] = mapped_column(String(16), default='trial')
    max_extensions: Mapped[int] = mapped_column(Integer, default=5)
    max_trunks: Mapped[int] = mapped_column(Integer, default=1)
    monthly_call_limit: Mapped[int] = mapped_column(Integer, default=100)
    email: Mapped[Optional[str]] = mapped_column(String(200))
    # Правка Е: в БД только хэш токена. Сам JWT показывается один раз при
    # выпуске, поэтому восстановить его нельзя — только перевыпустить.
    api_token_hash: Mapped[Optional[str]] = mapped_column(String(64))
    api_token_created_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class TenantWebhook(Base):
    """Настройка исходящего webhook (Правка Г, ТЗ п.9.4): одна на компанию.

    Пустой url = выключено: ни одного POST, а не запрос в пустоту. Отправкой
    занимается app_new_call, здесь только настройка, которую правит консоль.
    """
    __tablename__ = 'tenant_webhook'

    tenant_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    url: Mapped[str] = mapped_column(String(500), default='')
    ev_start: Mapped[int] = mapped_column(SmallInteger, default=1)
    ev_end: Mapped[int] = mapped_column(SmallInteger, default=1)
    ev_missed: Mapped[int] = mapped_column(SmallInteger, default=1)
    ev_lead: Mapped[int] = mapped_column(SmallInteger, default=1)


class CrmDef(Base):
    """Каталог CRM площадки (централизовано, platform_admin): какие CRM
    доступны компаниям и какие переменные каждая требует. Одна строка на CRM,
    crm_type уникален. variables — JSON-массив {name,label,type,secret}:
    secret=1 маскируется на экране тенанта (значение не показывается).
    Правит только администратор площадки — каталог один на все компании."""
    __tablename__ = 'crm_defs'

    id: Mapped[int] = mapped_column(primary_key=True)
    crm_type: Mapped[str] = mapped_column(String(32), unique=True)
    label: Mapped[str] = mapped_column(String(128))
    variables: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class TenantCrm(Base):
    """Выбор CRM компании + её переменные (одна строка на tenant). cfg — JSON
    {var_name: value}. Нет строки (или crm_type='') — CRM выключена: dispatch
    остаётся на tenant_webhook.url (интеграция вне скоупа). Для bitrix24
    compose_url собирает https://{domain}/rest/{user_id}/{code}/ в
    tenant_webhook.url — существующий dispatch (app_new_call) работает сразу."""
    __tablename__ = 'tenant_crm'

    tenant_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    crm_type: Mapped[str] = mapped_column(String(32), default='')
    cfg: Mapped[Optional[dict]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now())


class TenantExtension(Base):
    """tenant_extensions — наш справочник номеров (ТЗ п.6.3, экран 1).

    Экран «Абоненты» работает от этой таблицы, а ps_endpoints / ps_auths /
    ps_aors остаются зеркалом для Asterisk.
    """
    __tablename__ = 'tenant_extensions'

    tenant_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    exten: Mapped[str] = mapped_column(String(5), primary_key=True)
    endpoint_id: Mapped[str] = mapped_column(String(80), unique=True)
    username: Mapped[str] = mapped_column(String(80))
    password: Mapped[str] = mapped_column(String(16))
    callerid: Mapped[str] = mapped_column(String(80))
    fio: Mapped[str] = mapped_column(String(200), default='')
    department: Mapped[str] = mapped_column(String(100), default='')
    webrtc_enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    is_trunk: Mapped[int] = mapped_column(SmallInteger, default=0)
    # Ссылка на справочник провайдеров площадки (только для is_trunk=1).
    provider_id: Mapped[Optional[int]] = mapped_column(Integer)
    # Связь с аккаунтом консоли (users.id): один сотрудник = один человек.
    # Nullable — номер без аккаунта и аккаунт без номера допустимы.
    user_id: Mapped[Optional[int]] = mapped_column(Integer)

    def __repr__(self):
        return f'<TenantExtension {self.tenant_id}:{self.exten}>'


# Таблица pjsip_aors
class PJSIPAor(AsteriskBase):
    __tablename__ = 'ps_aors'
    
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    max_contacts: Mapped[int] = mapped_column(default=1)
    qualify_frequency: Mapped[int] = mapped_column(default=60)
    remove_existing: Mapped[str] = mapped_column(String(20), default='yes')
    contact: Mapped[Optional[str]] = mapped_column(String(256))
    # Колонка есть в схеме Asterisk (01-realtime-asterisk.sql) и её пишет
    # app_signup прямым INSERT. В модели её не было, и экран «Транки» падал:
    # PJSIPAor(default_expiration=120) -> TypeError, «invalid keyword argument».
    default_expiration: Mapped[Optional[int]] = mapped_column(Integer)


# Таблица pjsip_authentications
class PJSIPAuth(AsteriskBase):
    __tablename__ = 'ps_auths'
    
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    username: Mapped[str] = mapped_column(String(80))
    auth_type: Mapped[str] = mapped_column(String(80), default="md5")
    password: Mapped[Optional[str]] = mapped_column(String(80))
    md5_cred: Mapped[Optional[str]] = mapped_column(String(80))

    def set_password(self, password):
        # создать md5 пароль для asterisk
        self.auth_type = 'md5'
        self.md5_cred = hashlib.md5(f'{self.username}:asterisk:{password}'.encode()).hexdigest()


def init_db():
    """Создаёт ТОЛЬКО users и инициализирует учётку менеджера.

    Раньше здесь стоял Base.metadata.create_all() без списка таблиц. Пока
    схема жила только в этом коде это работало, но с появлением
    services/mariadb/initdb/ он становился вторым, конкурирующим источником
    схемы: calls он создавал НЕпартиционированной и без tenant_id, а
    ps_* — без колонок Asterisk. Таблица, уже созданная initdb, просто
    пропускалась, и расхождение всплывало только при первом звонке.
    Все остальные таблицы обязана создавать initdb.
    """
    Base.metadata.create_all(bind=engine, tables=[User.__table__])
    print("✅ Таблица users готова.")


    # Используем контекст сессии
    with Session(engine) as session:
        # Если пользователя менежер нет то создадим его и пароль по умолчанию
        user = session.query(User).filter(User.username == MANAGER_USER).first()

        if not user:
            manager = User(
                username=MANAGER_USER,
                fio='администратор',
                phone='0000',
                is_admin=1
            )
            manager.set_password(MANAGER_PWD)
            session.add(manager)
            session.commit()
            print('Начальные данные для пользователя manager добавлены.')        

@contextmanager
def get_db():
    """Сессия как context manager — для `with get_db() as session` (Flask/FastAPI)."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def get_db_ctx():
    """Алиас get_db (для admin_bp `with get_db_ctx() as session`)."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

