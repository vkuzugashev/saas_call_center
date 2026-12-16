import logging
import os
from datetime import datetime, timedelta
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
import requests
from sqlalchemy import and_, func
from models.model import get_db, User, Call, Contact
from pages.auth import tenant_filter
from .paginate import Pagination

call_log_bp = Blueprint('call_log_bp', __name__, template_folder='../templates/call_log')

logger = logging.getLogger("call_log")

# Url для загрузки файла записи
RECORD_URL = os.getenv('ASTERISK_RECORD_URL')


def get_session():
    return next(get_db())


def scoped(query):
    """Журнал одной компании (ТЗ п.3).

    Имя — scoped, а не tenant_filter. Функция с тем же именем, что импортирован
    выше, затеняет импорт: её собственное тело начинает вызывать саму себя с
    двумя аргументами и падает на TypeError. Экран журнала отвечал бы 500 на
    каждом заходе, а проверка «страница вообще открывается» этого бы не заметила.

    У пользователя без tenant_id (платформенный администратор) фильтра нет —
    это осознанно и проверяемо, а не значение по умолчанию.
    """
    return tenant_filter(query, Call.tenant_id)


@call_log_bp.route('/calls/log')
@login_required
def show_log():
    """
    Обработчик для отображения журнала вызовов.

    Returns:
       Response: Ответ сервера.
    """
    # Установка значений by default
    date_time_format = '%Y-%m-%d'   # формат DD.MM.YY
    limit = 10
    today = datetime.now().strftime(date_time_format)  # Текущая дата в формате DD.MM.YYYY
    page = int(request.args.get('page', 1))
    fromdt = request.args.get('fromdt', today)
    todt = request.args.get('todt', today)

    # Преобразование строковых значений в объекты datetime
    try:
        from_date = datetime.strptime(fromdt, date_time_format)
        to_date = datetime.strptime(todt, date_time_format) + timedelta(days=1)
       
    except ValueError:
        # Если дата некорректна, возвращаем ошибку
        flash(f'Некорректный формат даты. Должен быть YYYY-MM-DD.')
        return redirect(url_for('call_log_bp.calls_log'))

    with get_session() as session:
        # Определяем базовый запрос
        stmt = scoped(session.query(Call)).order_by(Call.call_start)

        # Применяем фильтры по дате
        stmt = stmt.filter(and_(Call.call_start >= from_date, Call.call_start < to_date))
    
        # Подсчёт общего количества записей
        total_stmt = scoped(session.query(func.count('*')).select_from(Call))
        total_stmt = total_stmt.filter(and_(Call.call_start >= from_date,
                                            Call.call_start < to_date))
        total = session.execute(total_stmt).scalar()

        # Выборка данных для страницы
        items = stmt.offset((page - 1) * limit).limit(limit).all()

        paginate = Pagination(items, page, limit, total)

        if paginate.items:
            phones = [item.caller for item in paginate.items]
            phones.extend([item.callee for item in paginate.items])
        else:
            phones = []

        # Получим список контактов. Контакт тоже берётся только свой:
        # прежняя выборка по номеру без tenant_id возвращала ФИО клиента
        # чужой компании, если номер совпал.
        tenant_id = getattr(current_user, 'tenant_id', None)
        if phones:
            contact_q = session.query(Contact).filter(Contact.phone.in_(phones))
            user_q = session.query(User).filter(User.phone.in_(phones))
            if tenant_id:
                contact_q = contact_q.filter(Contact.tenant_id == tenant_id)
                user_q = user_q.filter(
                    (User.tenant_id == tenant_id) | (User.tenant_id.is_(None)))
            contacts = {item.phone: item.name for item in contact_q.all()}
            users = {item.phone: item.fio for item in user_q.all()}
            contacts = {**contacts, **users}
        else:
            contacts = {}

        # Формируем контекст для рендеринга
        context = {
        'pagination': paginate,
        'fromdt': fromdt,
        'todt': todt,
        'modules': current_app.config['modules'],
        'contacts': contacts
        }

        return render_template('calls_log.html', **context)


@call_log_bp.route("/record/<int:id>")
@login_required
def get_record_file(id):
    """
    Обработчик для загрузки файла записи звонка.

    Запись — не общая папка. Отдаём файл, только если tenant_id сессии
    совпал с tenant_id строки в calls (ТЗ п.3, приёмка: чужой звонок -> 404).

    Args:
       id (int): Идентификатор звонка.

    Returns:
       Response: Ответ сервера.
    """
    tenant_id = getattr(current_user, 'tenant_id', None)

    with get_session() as session:
        # session.get(Call, id) больше не работает: у calls составной PK
        # (id, call_start) — требование партиционированной таблицы.
        query = session.query(Call).filter(Call.id == id)
        if tenant_id:
            query = query.filter(Call.tenant_id == tenant_id)
        call = query.first()

        # Чужой звонок и несуществующий звонок отвечаются одинаково — 404,
        # а не 403: иначе появляется способ перебором узнавать чужие id.
        if not call or not call.record_file:
            abort(404)

        file_url = RECORD_URL.rstrip('/') + '/' + call.record_file.lstrip('/')
        logger.debug(f'Начало загрузки файла: {file_url}')
        # Загрузка файла по ссылке
        response = requests.get(file_url, stream=True, timeout=30)
    
        # Проверяем успешность загрузки
        if response.status_code == 200:
            # Передача файла клиенту
            filename = os.path.basename(file_url)
            logger.debug(f'Загружен файл: {filename}')
            return send_file(response.raw, download_name=filename, as_attachment=True)
        else:
            return f"Не удалось загрузить файл. Код статуса: {response.status_code}", 500

