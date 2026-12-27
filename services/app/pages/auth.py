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

from flask import flash, redirect, session, url_for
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
    if getattr(current_user, 'is_admin', 0) and PLATFORM_ADMIN_ALL_TENANTS:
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
    if getattr(current_user, 'is_admin', 0) and PLATFORM_ALL:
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
PLATFORM_ADMIN_EMAILS = [
    e.strip() for e in os.getenv('PLATFORM_ADMIN_EMAILS', '').split(';')
    if e.strip()]


def is_tenant_admin():
    """Админ своей компании или платформенный администратор (tenant_id NULL)."""
    if not current_user.is_authenticated:
        return False
    return bool(getattr(current_user, 'is_admin', 0))


def tenant_filter(query, column):
    """Фильтр выборки по компании текущего пользователя.

    Раньше в четырёх местах повторялось
        query.filter(X.tenant_id == tid) if tid else query
    и ветка «else» означала: у пользователя нет компании -> показывать все
    компании целиком. Достаточно было создать такого пользователя (а старый
    публичный /register создавал именно такого), чтобы журнал площадки стал
    открытым. Теперь отсутствие компании — это пустой выбор, а не открытый.
    Администратор площадки (whitelist-сессия is_platform_admin) видит всё —
    это и есть панель «Площадка» (задача 3).
    """
    if is_platform_admin():
        return query
    tid = getattr(current_user, 'tenant_id', None)
    if tid:
        return query.filter(column == tid)
    if PLATFORM_ALL and getattr(current_user, 'is_admin', 0):
        return query
    return query.filter(false())
def admin_required(view):
    """Экраны настройки компании: только администратор своей компании (ТЗ п.7)."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('login'))
        if not is_tenant_admin():
            flash('Этот раздел доступен только администратору компании.',
                  'danger')
            return redirect(url_for('index'))
        return view(*args, **kwargs)
    return wrapped

