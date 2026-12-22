import logging
import os
from datetime import datetime, timedelta
from flask import Blueprint, abort, current_app, flash, make_response, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
import requests
from sqlalchemy import func
from models.model import get_db, Call
from pages.csvout import calls_csv, calls_select
from .paginate import Pagination

call_log_bp = Blueprint('call_log_bp', __name__, template_folder='../templates/call_log')

logger = logging.getLogger("call_log")

# Url для загрузки файла записи
RECORD_URL = os.getenv('ASTERISK_RECORD_URL')

DATE_FORMAT = '%Y-%m-%d'


def get_session():
    return next(get_db())


def tenant_id():
    return getattr(current_user, 'tenant_id', None)


def _filters():
    """Фильтры экрана журнала — ОДНИ на экран и на кнопку выгрузки.

    Развести их было бы значит получить «в таблице 12 звонков, в CSV 12
    других». ТЗ п.9.3 про это и говорит: одна функция экспорта, два вызова.

    Компания берётся из сессии и передаётся в запрос аргументом: у пользователя
    без компании строк нет. Прежняя запись «если tid есть — фильтруем, иначе
    нет» означала, что аккаунт без tenant_id видит журнал всей площадки.
    """
    today = datetime.now().strftime(DATE_FORMAT)
    fromdt = request.args.get('fromdt', today)
    todt = request.args.get('todt', today)
    try:
        from_date = datetime.strptime(fromdt, DATE_FORMAT)
        to_date = datetime.strptime(todt, DATE_FORMAT) + timedelta(days=1)
    except ValueError:
        from_date = datetime.now().replace(hour=0, minute=0, second=0,
                                           microsecond=0)
        to_date = from_date + timedelta(days=1)
        fromdt, todt = fromdt or today, todt or today

    contact_id = request.args.get('contact_id') or None
    try:
        contact_id = int(contact_id) if contact_id else None
    except ValueError:
        contact_id = None

    return {
        'fromdt': fromdt,
        'todt': todt,
        'missed': request.args.get('missed') == '1',
        'contact_id': contact_id,
        'status': request.args.get('status') or None,
        'date_from': from_date,
        'date_to': to_date,
    }


def _query_filters(f):
    return {'status': f['status'], 'missed_only': f['missed'],
            'contact_id': f['contact_id'], 'date_from': f['date_from'],
            'date_to': f['date_to']}


@call_log_bp.route('/calls/log')
@login_required
def show_log():
    """Экран 4 (ТЗ п.7): журнал своей компании, фильтры, выгрузка."""
    f = _filters()
    try:
        page = max(int(request.args.get('page', 1) or 1), 1)
    except ValueError:
        page = 1
    limit = 10
    tid = tenant_id()

    with get_session() as session:
        base = calls_select(session, tid, **_query_filters(f))
        total = (base.order_by(None).with_entities(func.count(Call.id)).scalar()
                 if tid else 0)
        rows = (base.order_by(Call.call_start.desc())
                .offset((page - 1) * limit).limit(limit).all()) if tid else []

        # Кортеж из JOIN превращается в словарь здесь, а не в шаблоне: Jinja
        # молча отдаёт пустоту на неверном индексе, и «контакт не показался»
        # выглядел бы как отсутствие данных, а не как ошибка разметки.
        items = [{'call': call, 'contact_name': cname, 'contact_type': ctype,
                  'category': category, 'summary': summary, 'text': text}
                 for call, cname, ctype, category, summary, text in rows]

        paginate = Pagination(items, page, limit, total)

    return render_template('calls_log.html', pagination=paginate,
                           fromdt=f['fromdt'], todt=f['todt'],
                           missed='1' if f['missed'] else '',
                           contact_id=f['contact_id'],
                           modules=current_app.config['modules'])


@call_log_bp.route('/calls/log/export_csv')
@login_required
def export_calls_csv():
    """Кнопка «Выгрузить звонки (CSV)» — те же колонки, что GET /api/v1/calls."""
    f = _filters()
    tid = tenant_id()
    if not tid:
        flash('Выгрузка журнала доступна пользователю компании.', 'warning')
        return redirect(url_for('call_log_bp.show_log'))

    with get_session() as session:
        text, _count = calls_csv(session, tid, **_query_filters(f))

    resp = make_response(text)
    resp.headers['Content-Type'] = 'text/csv; charset=utf-8'
    resp.headers['Content-Disposition'] = 'attachment; filename=calls.csv'
    return resp


@call_log_bp.route('/calls/<int:call_id>/summary', methods=['POST'])
@login_required
def request_summary(call_id):
    """«Сделать summary»: флаг в call_transcriptions, воркер забирает (ТЗ п.8).

    Не HTTP-вызов воркера из консоли — иначе 50 клиентов жмут и консоль
    висит. Строка создаётся, если транскрибации ещё нет (звонок без
    записи/транскрибации — флаг ждёт появления текста).
    """
    tid = tenant_id()
    if not tid:
        flash('Сводка доступна пользователю компании.', 'warning')
        return redirect(url_for('call_log_bp.show_log'))
    with get_session() as session:
        session.execute(
            text('INSERT INTO call_transcriptions (call_id, tenant_id, '
                 'summary_requested, created_at) VALUES (:cid, :tid, 1, '
                 'NOW()) ON DUPLICATE KEY UPDATE summary_requested = 1, '
                 'updated_at = NOW()'),
            {'cid': call_id, 'tid': tid})
        session.commit()
    return redirect(url_for('call_log_bp.show_log'))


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

