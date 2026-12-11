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

from flask import flash, redirect, url_for
from flask_login import current_user
from sqlalchemy import false


def is_tenant_admin():
    """Админ своей компании или платформенный администратор (tenant_id NULL)."""
    if not current_user.is_authenticated:
        return False
    return bool(getattr(current_user, 'is_admin', 0))


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            # дальше сработает LoginManager и сам отправит на /login
            return redirect(url_for('login'))
        if not is_tenant_admin():
            flash('Этот раздел доступен только администратору компании.',
                  'danger')
            return redirect(url_for('index'))
        return view(*args, **kwargs)
    return wrapped


# Разрешать ли администратору платформы (tenant_id NULL) видеть все компании.
# По умолчанию нет: «нет компании» должно означать «нет данных», а не
# «все данные». Включается осознанно, для поддержки.
PLATFORM_ALL = os.getenv('PLATFORM_ADMIN_ALL_TENANTS', 'false').lower() in (
    '1', 'true', 'yes', 'y')


def tenant_filter(query, column):
    """Фильтр выборки по компании текущего пользователя.

    Раньше в четырёх местах повторялось
        query.filter(X.tenant_id == tid) if tid else query
    и ветка «else» означала: у пользователя нет компании -> показывать все
    компании целиком. Достаточно было создать такого пользователя (а старый
    публичный /register создавал именно такого), чтобы журнал площадки стал
    открытым. Теперь отсутствие компании — это пустой выбор, а не открытый.
    """
    tid = getattr(current_user, 'tenant_id', None)
    if tid:
        return query.filter(column == tid)
    if PLATFORM_ALL and getattr(current_user, 'is_admin', 0):
        return query
    return query.filter(false())

