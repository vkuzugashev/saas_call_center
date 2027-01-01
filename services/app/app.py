import os
import sys
from dotenv import load_dotenv
import logging
import base64
import hashlib
import hmac
import json
import threading
import time

import redis
from flask import (
    Flask, request, render_template, redirect, url_for, flash, jsonify, session, g
)
from flask_login import (
    LoginManager, current_user, login_user, logout_user, login_required
)
from sqlalchemy import select, text

from pages.settings import settings_bp, settings_crm
from pages.call_categories import categories_bp
from pages.users import users_bp, create_user, edit_user, delete_user, users_export_csv, users_upload_csv
from pages.extens import extens_bp, create_exten, edit_exten, delete_exten, extens_export_csv, extens_upload_csv
from pages.call_log import call_log_bp
from pages.contacts import contacts_bp, create_contact, edit_contact, delete_contact, upload_contacts, download_contacts
from pages.report import report_bp
from pages.health import health_bp
from pages.auth import PLATFORM_ADMIN_EMAILS, can_admin_tenant, is_platform_admin as auth_is_platform_admin
from pages.inbound import inbound_bp
from pages.trunks import trunks_bp, add_trunk, delete_trunk, edit_trunk
from pages.webphone import webphone_bp
from pages.admin import admin_bp
from pages.api import api_bp
from pages.callout import callout_bp

from sqlalchemy.orm import Session

# Импортируем модели из models.py
from models.model import User, get_db, init_db, SessionLocal


load_dotenv()

# Настройки сервера
# bool('false') == True — любая непустая строка включает debug (и reloader ~14% CPU).
APP_FLASK_DEBUG = os.getenv('APP_FLASK_DEBUG', 'true').lower() in ('true', '1', 't', 'y', 'yes')

# Уровень логирования
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
# Настройка логирования
logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger("app_client")

# Консоль Windows (cp1251) не кодирует эмодзи/кириллицу из init_db/флэшей:
# 'charmap' codec can't encode character '\u2705'. utf-8 + errors='replace'
# для stdout/stderr — в docker (локаль utf-8) no-op, на хосте чинит вывод.
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

# Читаем переменные из .env
LISTEN_HOST = os.getenv('APP_LISTEN_HOST')

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('APP_SECRET_KEY')

from pages.auth import is_platform_admin as auth_is_platform_admin


@app.before_request
def _set_platform_admin_g():
    # Площадка-видимость для nav (base.html) и маршрутов admin_bp:
    # сверяем username с PLATFORM_ADMIN_EMAILS на каждый запрос, без записи
    # в session['platform_admin'] (Flask 3.x session-прокси не поддерживает
    # item assignment на этом стенде → 500 на логине).
    g.platform_admin = bool(auth_is_platform_admin())


@app.context_processor
def _platform_admin_ctx():
    # Тот же флаг как обычная переменная шаблона (g.get() в Jinja на этом
    # стенде не пробрасывается — контекст-процессор надёжнее для base.html).
    return dict(platform_admin=bool(auth_is_platform_admin()),
                tenant_scope=_tenant_scope(),
                tid_scope=_tid_scope(),
                panel_for=_panel_for)


def _tid_scope():
    """Сырое значение scope компании для скрытых полей/ссылок шаблонов:
    ?tid= / path <tid> панели / tenant_id привязанного админа."""
    try:
        return (request.args.get('tid') or (request.view_args or {}).get('tid')
                or getattr(current_user, 'tenant_id', None) or None)
    except AttributeError:
        return getattr(current_user, 'tenant_id', None) or None


# Консольный endpoint -> endpoint зеркального маршрута панели
# /admin/tenant/<tid>/... (адреса панели держат тенант в ПУТИ, не в ?tid=).
PANEL_ENDPOINTS = {
    'extens_bp.create_exten': 'admin_tenant_exten_new',
    'extens_bp.edit_exten': 'admin_tenant_exten_edit',
    'extens_bp.delete_exten': 'admin_tenant_exten_delete',
    'extens_bp.show_extens': 'admin_bp.admin_tenant_exten',
    'extens_bp.extens_export_csv': 'admin_tenant_exten_export_csv',
    'extens_bp.extens_upload_csv': 'admin_tenant_exten_upload_csv',
    'users_bp.create_user': 'admin_tenant_users_new',
    'users_bp.edit_user': 'admin_tenant_users_edit',
    'users_bp.delete_user': 'admin_tenant_users_delete',
    'users_bp.show_users': 'admin_bp.admin_tenant_users',
    'settings_bp.settings_crm': 'admin_tenant_crm',
    'settings_bp.settings': 'admin_bp.admin_tenant',
    'users_bp.users_upload_csv': 'admin_tenant_users_upload_csv',
    'users_bp.users_export_csv': 'admin_tenant_users_export_csv',
    'contacts_bp.contacts': 'admin_bp.admin_tenant_contacts',
    'contacts_bp.edit_contact': 'admin_tenant_contacts_edit',
    'contacts_bp.delete_contact': 'admin_tenant_contacts_delete',
    'contacts_bp.upload_contacts': 'admin_tenant_contacts_upload',
    'contacts_bp.download_contacts': 'admin_tenant_contacts_download',
    'contacts_bp.create_contact': 'admin_tenant_contacts_new',
    'trunks_bp.trunks': 'admin_bp.admin_tenant_trunks',
    'trunks_bp.add_trunk': 'admin_tenant_trunks_add',
    'trunks_bp.delete_trunk': 'admin_tenant_trunks_delete',
    'trunks_bp.edit_trunk': 'admin_tenant_trunks_edit',
}


def _panel_for(endpoint, **kw):
    """URL консольного действия: если запрос идёт по пути панели
    (/admin/tenant/<tid>/... — view_args.tid), возвращает зеркальный
    путь панели с tid в ПУТИ; иначе обычный консольный URL (+ ?tid=
    если scope пришёл query-параметром). Адреса не меняют текущий тенант.
    Устойчив к неполным request-заглушкам (smoke-рендер шаблонов)."""
    try:
        panel_tid = (request.view_args or {}).get('tid')
    except AttributeError:
        panel_tid = None
    try:
        scope_tid = panel_tid or request.args.get('tid')
    except AttributeError:
        scope_tid = panel_tid
    panel = PANEL_ENDPOINTS.get(endpoint)
    if panel_tid and panel:
        return url_for(panel, tid=panel_tid, **kw)
    url = url_for(endpoint, **kw)
    if scope_tid and 'tid=' not in url:
        url += ('&' if '?' in url else '?') + 'tid=' + scope_tid
    return url


def _tenant_scope():
    """Текущий scope компании для баннера «Компания: …» вверху страницы.

    Источник: явный ?tid= из запроса (админ площадки открыл консоль/панель
    компании) ИЛИ tenant_id привязанного админа компании. None — нет scope
    (платформенный админ без выбранной компании) → баннер не показываем.
    Имя тенанта — один запрос в БД на запрос (кэш на g)."""
    tid = request.args.get('tid') or (request.view_args or {}).get('tid') or getattr(current_user, 'tenant_id', None) or None
    if not tid:
        return None
    cache_attr = '_tenant_scope_name_' + str(tid)
    name = getattr(g, cache_attr, None)
    if name is None:
        try:
            with get_db() as s:
                row = s.execute(text('SELECT name FROM tenants WHERE id = :t'), {'t': tid}).fetchone()
            name = row[0] if row else tid
        except Exception:
            name = tid
        setattr(g, cache_attr, name)
    return {'id': tid, 'name': name, 'platform_admin': bool(auth_is_platform_admin())}
# Настройки пользователя администратора
app.config['MANAGER_USER'] = os.getenv('APP_MANAGER_USER')


# Общий секрет с app_new_call. WebSocket всплывающей карточки не имеет
# собственной аутентификации: без подписанного токена любой подключившийся
# получал карточки всех компаний сразу (ТЗ п.3).
WS_AUTH_SECRET = os.getenv('WS_AUTH_SECRET', '')
WS_TOKEN_TTL = int(os.getenv('WS_TOKEN_TTL', '43200'))
APP_NEW_CALL_WS_URL = os.getenv('APP_NEW_CALL_WS_URL', '')

REDIS_HOST = os.getenv('REDIS_HOST', 'redis')
REDIS_PORT = int(os.getenv('REDIS_PORT', '6379'))
HEALTH_KEY = 'scc:health:app_client'
HEALTH_TTL = 30
HEALTH_INTERVAL = 10


# Инициализируем LoginManager
login_manager = LoginManager(app)
login_manager.login_view = 'login'

# Получение сессии
def get_session() -> Session:
    return SessionLocal()

def get_modules_settings():
    modules = {}
    modules['MOD_STATISTIC'] = os.environ.get('MOD_STATISTIC', 'False').lower() in ('true', '1', 't', 'y', 'yes')
    modules['MOD_RECORD'] = os.environ.get('MOD_RECORD', 'False').lower() in ('true', '1', 't', 'y', 'yes')
    modules['MOD_TRANSCRIPT'] = os.environ.get('MOD_TRANSCRIPT', 'False').lower() in ('true', '1', 't', 'y', 'yes')
    modules['MOD_NEW_CALL'] = os.environ.get('MOD_NEW_CALL', 'False').lower() in ('true', '1', 't', 'y', 'yes')
    print(modules)
    return modules


# Модули фич (MOD_STATISTIC/RECORD/TRANSCRIPT/NEW_CALL) — конфиг приложения, нужен
# и при импорте (WSGI/gunicorn/launcher), не только под __main__. Раньше строка
# жила в `if __name__ == '__main__'` — при импорте app.config['modules']
# отсутствовал и любой шаблон с modules=current_app.config['modules'] падал KeyError.
app.config['modules'] = get_modules_settings()

def current_tenant_id():
    """Чей tenant у текущего пользователя. None = платформенный администратор.

    Всё, что читает calls / tenant_contacts / записи, обязано прогонять
    выборку через этот tenant_id. NULL у администратора означает «без
    фильтра» намеренно и явно, а не как значение по умолчанию для звонка.
    """
    if not current_user.is_authenticated:
        return None
    return getattr(current_user, 'tenant_id', None) or None


def sign_ws_token(tenant_id):
    expires = int(time.time()) + WS_TOKEN_TTL
    sig = hmac.new(WS_AUTH_SECRET.encode(), f'{tenant_id}.{expires}'.encode(),
                   hashlib.sha256).hexdigest()[:32]
    return base64.urlsafe_b64encode(
        f'{tenant_id}.{expires}.{sig}'.encode()).decode()


@login_manager.user_loader
def load_user(user_id):
    with get_session() as session:
        return session.get(User, int(user_id))

@app.route('/')
@login_required
def index():
    return render_template('index.html', modules = app.config['modules'])


@app.route('/login', methods=['GET', 'POST'])
def login():
    """
    Обработчик для входа пользователя в систему.

    Returns:
       Response: Ответ сервера.
    """
    if current_user.is_authenticated:
        return redirect(url_for('index'))

    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
       
        with get_session() as session:
            user = session.execute(
                select(User)
                .where(User.username == username)
            ).scalar_one_or_none()

            if user and user.check_password(password):
                logger.debug(f'Logging username: {username}, password: {password}')
                login_user(user)
                # Администратор площадки (задача 3): видит все компании в
                # /admin. Отзыв — убрать username из .env + recreate app.
                # (session['platform_admin']=True НЕ ставим: Flask 3.x session
                # прокси на этом стенде не поддерживает item assignment → 500;
                # is_platform_admin() сверяет username с PLATFORM_ADMIN_EMAILS.)
                logger.debug(f'Logged username: {username}, password: {password}')
                return redirect(url_for('index'))

        flash('Неправильное имя пользователя или пароль.', 'danger')

    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    """
    Обработчик для выхода пользователя из системы.

    Returns:
        Response: Ответ сервера.
    """
    logout_user()
    return redirect(url_for('login'))

@app.route('/ws_token')
@login_required
def ws_token():
    """Токен для WebSocket всплывающей карточки.

    tenant_id берётся из сессии, а не из запроса: иначе клиент мог бы
    попросить карточки чужой компании, подставив другой tenant в URL.
    """
    tenant_id = current_tenant_id()
    if not tenant_id:
        return jsonify({'error': 'у пользователя не задана компания'}), 403
    return jsonify({'token': sign_ws_token(tenant_id),
                    'tenant_id': tenant_id,
                    'url': APP_NEW_CALL_WS_URL or None})


# Регистрируем маршруты из других модулей
app.register_blueprint(settings_bp)
app.register_blueprint(users_bp)
app.register_blueprint(extens_bp)
app.register_blueprint(categories_bp)
app.register_blueprint(call_log_bp)
app.register_blueprint(contacts_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(report_bp)
app.register_blueprint(health_bp)
app.register_blueprint(inbound_bp)
app.register_blueprint(trunks_bp)
app.register_blueprint(webphone_bp)
app.register_blueprint(api_bp)
app.register_blueprint(callout_bp)


# Зеркальные маршруты панели /admin/tenant/<tid>/... — те же консольные
# view-функции, но tid идёт в ПУТИ (не ?tid=): «адреса не меняют тенант».
# Scope view-функция берёт из request.view_args.tid (current_tid_arg).
def _tid_shim(view_func):
    """Зеркальный маршрут панели всегда несёт <tid> в view_args, а консольные
    view-функции его не принимают (у них свой набор параметров: id/exten/...).
    Shim принимает tid и прочие path-параметры, а view-функции отдаёт только
    её собственные (scope она берёт из request.view_args.tid сама)."""
    def _view(tid=None, **kw):
        if tid and not can_admin_tenant(tid):
            flash('Нет доступа к компании %s' % tid, 'danger')
            return redirect(url_for('index'))
        return view_func(**kw)
    _view.__name__ = 'panel_' + getattr(view_func, '__name__', 'view')
    return _view


def _panel_rules():
    _r = app.add_url_rule
    _r('/tenant/<tid>/exten/new', view_func=_tid_shim(create_exten),
       methods=['GET', 'POST'], endpoint='admin_tenant_exten_new')
    _r('/tenant/<tid>/exten/edit/<exten>', view_func=_tid_shim(edit_exten),
       methods=['GET', 'POST'], endpoint='admin_tenant_exten_edit')
    _r('/tenant/<tid>/exten/delete/<exten>', view_func=_tid_shim(delete_exten),
       methods=['GET', 'POST'], endpoint='admin_tenant_exten_delete')
    _r('/tenant/<tid>/exten/upload_csv', view_func=_tid_shim(extens_upload_csv),
       methods=['GET', 'POST'], endpoint='admin_tenant_exten_upload_csv')
    _r('/tenant/<tid>/exten/export_csv', view_func=_tid_shim(extens_export_csv),
       methods=['GET'], endpoint='admin_tenant_exten_export_csv')
    _r('/tenant/<tid>/users/new', view_func=_tid_shim(create_user),
       methods=['GET', 'POST'], endpoint='admin_tenant_users_new')
    _r('/tenant/<tid>/users/edit/<int:id>', view_func=_tid_shim(edit_user),
       methods=['GET', 'POST'], endpoint='admin_tenant_users_edit')
    _r('/tenant/<tid>/users/delete/<int:id>', view_func=_tid_shim(delete_user),
       methods=['GET', 'POST'], endpoint='admin_tenant_users_delete')
    _r('/tenant/<tid>/users/upload_csv', view_func=_tid_shim(users_upload_csv),
       methods=['GET', 'POST'], endpoint='admin_tenant_users_upload_csv')
    _r('/tenant/<tid>/users/export_csv', view_func=_tid_shim(users_export_csv),
       methods=['GET'], endpoint='admin_tenant_users_export_csv')
    _r('/tenant/<tid>/contacts/<int:id>/edit', view_func=_tid_shim(edit_contact),
       methods=['GET', 'POST'], endpoint='admin_tenant_contacts_edit')
    _r('/tenant/<tid>/contacts/<int:id>/delete', view_func=_tid_shim(delete_contact),
       methods=['GET', 'POST'], endpoint='admin_tenant_contacts_delete')
    _r('/tenant/<tid>/contacts/upload', view_func=_tid_shim(upload_contacts),
       methods=['GET', 'POST'], endpoint='admin_tenant_contacts_upload')
    _r('/tenant/<tid>/contacts/new', view_func=_tid_shim(create_contact),
       methods=['GET', 'POST'], endpoint='admin_tenant_contacts_new')
    _r('/tenant/<tid>/contacts/download', view_func=_tid_shim(download_contacts),
       methods=['GET'], endpoint='admin_tenant_contacts_download')
    _r('/tenant/<tid>/trunks/add', view_func=_tid_shim(add_trunk),
       methods=['POST'], endpoint='admin_tenant_trunks_add')
    _r('/tenant/<tid>/trunks/delete/<endpoint_id>', view_func=_tid_shim(delete_trunk),
       methods=['POST'], endpoint='admin_tenant_trunks_delete')
    _r('/tenant/<tid>/trunks/edit/<endpoint_id>', view_func=_tid_shim(edit_trunk),
       methods=['GET', 'POST'], endpoint='admin_tenant_trunks_edit')
    _r('/tenant/<tid>/crm', view_func=_tid_shim(settings_crm),
       methods=['GET', 'POST'], endpoint='admin_tenant_crm')


_panel_rules()


def _heartbeat_loop():
    """app_client тоже пишет своё состояние (ТЗ п.4).

    'degraded' = процесс жив, но Redis недоступен: значит /health физически
    не сможет показать состояние остальных сервисов, и страница «Сервисы»
    врёт про down у всех подряд.
    """
    while True:
        status = 'ok'
        try:
            client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT,
                                 socket_connect_timeout=2)
            client.ping()
        except Exception:
            # Redis лег — /health физически не сможет показать состояние
            # остальных сервисов, и страница «Сервисы» начнёт врать про down.
            status = 'degraded'
            client = None
        if client is not None:
            try:
                client.set(HEALTH_KEY, json.dumps({'status': 'ok',
                                                   'ts': time.time()}),
                           ex=HEALTH_TTL)
            except Exception:
                pass
        else:
            logger.warning('Redis недоступен: heartbeat app_client не записан')
        time.sleep(HEALTH_INTERVAL)



if __name__ == '__main__':
    init_db()
    threading.Thread(target=_heartbeat_loop, daemon=True).start()
    app.run(host=LISTEN_HOST, port=5000, debug=APP_FLASK_DEBUG)
