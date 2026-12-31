"""Ограничение доступа к экранам настройки (ТЗ п.7).

Проверка обязана быть на бэкенде. Раньше «Конфигурация» скрывалась только
ссылкой в меню, а маршруты /extens, /users, /call_categories требовали
@login_required — то есть любой оператор, набрав URL руками, попадал в
настройку номеров своей компании. Изоляция по tenant это держало, права — нет.

Дополнительно убрана проверка username == 'admin': администратор компании из
app_signup входит по email, и сверка с литералом навсегда закрыла бы ему
собственный кабинет.
"""

import os
from functools import wraps

from flask import flash, redirect, request, session, url_for
from flask_login import current_user
from sqlalchemy import false


def is_platform_admin():
    """Администратор площадки: username в PLATFORM_ADMIN_EMAILS (env, ';'),
    ИЛИ is_admin=1 + PLATFORM_ADMIN_ALL_TENANTS (не требует tenant_id NULL —
    на стенде env-whitelist может не совпасть, is_admin-путь надёжен).
    Без записи в session['platform_admin'] (Flask 3.x session-прокси не
    поддерживает item assignment на этом стенде → TypeError на логине)."""
    if not current_user.is_authenticated:
        return False
    if getattr(current_user, 'username', '') in PLATFORM_ADMIN_EMAILS:
        return True
    if getattr(current_user, 'is_admin', 0) and PLATFORM_ADMIN_ALL_TENANTS and getattr(current_user, 'tenant_id', None) is None:
        return True
    return False


def platform_admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('login'))
        if not is_platform_admin():
            flash('Раздел «Площадка» доступен только администратору площадки.',
                  'danger')
            return redirect(url_for('index'))
        return view(*args, **kwargs)
    return wrapped


# Whitelist email-ов администраторов площадки (compose env, ';' разделитель).
# Логин ставит session['platform_admin']=True при совпадении — отзыв без SQL
# (убрать email из .env + recreate app). Альтернатива seed-пользователем
# (tenant_id NULL, пароль в миграции) отклонена: нет штатного пути создания.
PLATFORM_ALL = os.getenv('PLATFORM_ADMIN_ALL_TENANTS', '')
PLATFORM_ADMIN_ALL_TENANTS = os.getenv('PLATFORM_ADMIN_ALL_TENANTS', '')
PLATFORM_ADMIN_EMAILS = [
    e.strip() for e in os.getenv('PLATFORM_ADMIN_EMAILS', '').split(';')
    if e.strip()]


def _current_tenant_id():
    """Чей tenant у текущего пользователя. None = платформенный администратор."""
    if not current_user.is_authenticated:
        return None
    return getattr(current_user, 'tenant_id', None) or None


def is_platform_admin():
    """Администратор площадки: username в PLATFORM_ADMIN_EMAILS (env ';')
    ИЛИ is_admin=1 + PLATFORM_ALL (не требует tenant_id NULL — надёжно на
    стенде, где env-whitelist может не совпасть). Без записи в
    session['platform_admin'] (Flask 3.x session-прокси не поддерживает
    item assignment на этом стенде → TypeError на логине)."""
    if not current_user.is_authenticated:
        return False
    if getattr(current_user, 'username', '') in PLATFORM_ADMIN_EMAILS:
        return True
    if getattr(current_user, 'is_admin', 0) and PLATFORM_ALL and getattr(current_user, 'tenant_id', None) is None:
        return True
    return False


def platform_admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('login'))
        if not is_platform_admin():
            flash('Раздел «Площадка» доступен только администратору площадки.',
                  'danger')
            return redirect(url_for('index'))
        return view(*args, **kwargs)
    return wrapped


# Whitelist email-ов администраторов площадки (compose env, ';' разделитель).
# Логин ставит session['platform_admin']=True при совпадении — отзыв без SQL
# (убрать email из .env + recreate app). Альтернатива seed-пользователем
# (tenant_id NULL, пароль в миграции) отклонена: нет штатного пути создания.
PLATFORM_ALL = os.getenv('PLATFORM_ADMIN_ALL_TENANTS', '')
PLATFORM_ADMIN_ALL_TENANTS = os.getenv('PLATFORM_ADMIN_ALL_TENANTS', '')
PLATFORM_ADMIN_EMAILS = [
    e.strip() for e in os.getenv('PLATFORM_ADMIN_EMAILS', '').split(';')
    if e.strip()]
def panel_access(view):
    """Доступ к «формам компании»: панель /tenant/<tid> и зеркальные CRUD
    /tenant/<tid>/... (те же формы, что консоль компании — единые формы,
    отдельных «форм platform_admin» нет).

    Пускает: администратора площадки (полный доступ, ТЗ §5) ИЛИ администратора
    этой же компании (is_admin=1 И tenant_id == tid — меж-тенантных переходов
    у привязанного админа нет). Не пускает не-админов и чужих tenant_admin.
    Маршруты-действия площадки (delete/status/plan/limits/password) остаются
    на @platform_admin_required — это не «формы тенанта»."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('login'))
        tid = (request.view_args or {}).get('tid')
        if is_platform_admin():
            return view(*args, **kwargs)
        if is_tenant_admin() and str(getattr(current_user, 'tenant_id', '')) == str(tid):
            return view(*args, **kwargs)
        flash('Нет доступа к компании %s' % (tid or ''), 'danger')
        if is_tenant_admin():
            return redirect(url_for('admin_bp.admin_tenant', tid=current_user.tenant_id))
        return redirect(url_for('admin_bp.admin_index'))
    return wrapped


def is_tenant_admin():
    """Админ своей компании: is_admin=1 И привязан к tenant (tenant_id NOT NULL).

    Консоль компании (ТЗ §7) — только администратор конкретной компании.
    Seed-менеджер площадки (admin, tenant_id NULL, is_admin=1) НЕ админ
    никакой компании — ему «Конфигурация» не положена (это панель /tenants,
    ТЗ §1/§5, доступ platform_admin). Раньше bool(is_admin) пускал его во
    все экраны консоли (пустые списки + системные блоки «Модули»/«Сервисы»)."""
    if not current_user.is_authenticated:
        return False
    return bool(getattr(current_user, 'is_admin', 0)) and bool(getattr(current_user, 'tenant_id', None))


def is_company_admin():
    """То же, что is_tenant_admin, но явно: админ компании (не площадки)."""
    return is_tenant_admin()


def effective_tenant_id():
    """Компания текущего запроса.

    Администратор площадки (is_platform_admin) может управлять данными
    компании напрямую (ТЗ §5, не только через impersonate): тогда компания
    берётся из `?tid=` (GET) / `tid` (POST-форма) / path `<tid>` панели
    /tenant/<tid>/... — сессионные записи на этом стенде ненадёжны (Flask
    3.x session-прокси), поэтому scope передаётся параметром, а не
    session['tenant_scope']. Привязанный админ компании меж-тенантных
    переходов не имеет: его tenant_id игнорирует `?tid=`/path. None =
    платформенный админ без scope (панель /tenants, все тенанты)."""
    if not current_user.is_authenticated:
        return None
    if is_platform_admin():
        tid = (request.args.get('tid') or request.form.get('tid')
               or (request.view_args or {}).get('tid'))
        if tid:
            return str(tid)
    return getattr(current_user, 'tenant_id', None) or None


def current_tid_arg():
    """Явный `tid` текущего запроса (?tid= GET / <input name=tid> POST / path
    <tid> панели /tenant/<tid>/...).

    Не путать с effective_tenant_id(): для привязанного админа компании
    effective_tenant_id() всегда возвращает его tenant_id, а здесь нужен
    именно явный параметр из запроса (он есть только когда админ площадки
    открыл консоль/панель компании через ?tid= или путь панели)."""
    val = (request.args.get('tid') or request.form.get('tid')
           or (request.view_args or {}).get('tid'))
    return val.strip() if val else None


def redirect_tid(endpoint, panel=None, **values):
    """Редирект с сохранением scope `?tid=`, если текущий запрос нёс явный tid.

    Лечит «выпал из компании после POST»: консольные POST-маршруты
    (extens/users/trunks/contacts) редиректили на список БЕЗ ?tid=, и админ
    площадки после создания/редактирования видел список всех компаний.

    Если запрос нёс явный `?tid=` и пользователь — администратор площадки,
    возвращаем на вкладку панели компании (admin_bp.<panel>), откуда он
    пришёл («адреса не меняют текущий тенант»); иначе — в консольный список
    с сохранённым ?tid=."""
    tid = current_tid_arg()
    if tid and panel and is_platform_admin():
        return redirect(url_for('admin_bp.' + panel, tid=tid))
    if tid:
        values['tid'] = tid
    return redirect(url_for(endpoint, **values))


def can_admin_tenant(tid=None):
    """Может редактировать данные компании: администратор площадки (полный
    доступ, ТЗ §5) ИЛИ администратор своей компании (с опциональной сверкой
    tid — без меж-тенантных переходов для привязанных админов)."""
    if is_platform_admin():
        return True
    if is_tenant_admin():
        if tid is None:
            return True
        return str(getattr(current_user, 'tenant_id', '')) == str(tid)
    return False


def tenant_filter(query, column):
    """Фильтр выборки по компании текущего запроса.

    Раньше в четырёх местах повторялось
        query.filter(X.tenant_id == tid) if tid else query
    и ветка «else» означала: у пользователя нет компании -> показывать все
    компании целиком. Достаточно было создать такого пользователя (а старый
    публичный /register создавал именно такого), чтобы журнал площадки стал
    открытым. Теперь отсутствие компании — это пустой выбор, а не открытый.

    Администратор площадки с `?tid=` (effective_tenant_id) видит только эту
    компанию в консольных экранах (extens/users/contacts/...) — прямое
    управление данными компании, ТЗ §5. Без `?tid=` — пустой список, а не
    все тенанты: «выпал из компании -> вижу всех» недопустимо; панель
    /tenants читает сырыми SQL по tid из URL, не этим фильтром."""
    tid = effective_tenant_id()
    if tid:
        return query.filter(column == tid)
    if is_platform_admin():
        return query.filter(false())
    if PLATFORM_ALL and getattr(current_user, 'is_admin', 0) and getattr(current_user, 'tenant_id', None) is None:
        return query
    return query.filter(false())


def admin_required(view):
    """Экраны настройки компании: администратор своей компании (ТЗ п.7),
    а также администратор площадки (полный доступ, ТЗ §5 — не только через
    impersonate)."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('login'))
        if not can_admin_tenant():
            flash('Этот раздел доступен только администратору компании.',
                  'danger')
            return redirect(url_for('index'))
        return view(*args, **kwargs)
    return wrapped