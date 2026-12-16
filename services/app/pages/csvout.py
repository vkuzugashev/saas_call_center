"""Единый CSV-экспорт (ТЗ п.9.3): одна функция, два вызова.

Вызывается из консоли (кнопка «Выгрузить CSV», пользователь с сессией) и из
API (ручка GET /api/v1/... с JWT). Развести эти два пути — значит получить
два набора колонок, которые расходятся при первом же изменении: классический
случай, когда «экспорт из интерфейса» и «выгрузка по API» показывают разные
цифры, и клиент три дня выясняет, кому верить.

Фильтр по компании передаётся АРГУМЕНТОМ, а не берётся из current_user: у API
пользователя нет, есть только sub из токена. Если бы функция сама лезла в
сессию, API-вызов либо упал бы, либо — хуже — отдал всё подряд.
"""

import csv
import io

from sqlalchemy import func

from models.model import Call, CallCategory, CallTranscription, Contact, User

CONTACTS_HEADER = ['name', 'phone', 'email', 'tags', 'contact_type', 'source',
                   'owner', 'created_at']

# Порядок и состав — ровно ТЗ п.9.3.
CALLS_HEADER = ['call_start', 'caller', 'callee', 'contact_name',
                'contact_type', 'duration', 'status', 'category', 'summary']


def _writer():
    si = io.StringIO()
    return si, csv.writer(si)


def contacts_csv(session, tenant_id, contact_type=None, search=None):
    """Контакты компании. contact_type/search — фильтры экрана «Контакты»."""
    q = session.query(Contact).filter(Contact.tenant_id == tenant_id)
    if contact_type:
        q = q.filter(Contact.contact_type == contact_type)
    if search:
        like = f'%{search}%'
        q = q.filter((Contact.phone.like(like)) | (Contact.name.like(like)))
    rows = q.order_by(Contact.id).all()

    owners = {u.id: u.fio for u in session.query(User).filter(
        User.tenant_id == tenant_id).all()} if rows else {}

    si, w = _writer()
    w.writerow(CONTACTS_HEADER)
    for c in rows:
        w.writerow([
            c.name, c.phone, c.email or '', c.tags or '',
            c.contact_type or 'contact', c.source or 'manual',
            owners.get(c.owner_user_id, '') if c.owner_user_id else '',
            c.created_at.isoformat(sep=' ', timespec='seconds') if c.created_at else '',
        ])
    return si.getvalue(), len(rows)


def calls_select(session, tenant_id, status=None, contact_id=None,
                 missed_only=False, date_from=None, date_to=None):
    """Один запрос на экран журнала, кнопку CSV и GET /api/v1/calls.

    summary берётся из call_transcriptions отдельным LEFT JOIN: держать текст
    транскрибации в самой таблице calls означало бы тащить 10-50 КБ на строку
    в самой горячей таблице журнала.

    ФИО и тип контакта — тоже JOIN, а не второй запрос на строку: экран
    «История» обязан показывать, КТО звонил, за один проход (ТЗ п.9.1).
    """
    q = (session.query(
            Call, Contact.name, Contact.contact_type,
            CallCategory.name, CallTranscription.summary,
            CallTranscription.text)
         .outerjoin(Contact, Contact.id == Call.contact_id)
         .outerjoin(CallCategory, CallCategory.id == Call.category_id)
         .outerjoin(CallTranscription, CallTranscription.call_id == Call.id)
         .filter(Call.tenant_id == tenant_id))
    if status:
        q = q.filter(Call.call_status == status)
    if missed_only:
        q = q.filter(Call.call_status == 'missed')
    if contact_id:
        q = q.filter(Call.contact_id == contact_id)
    if date_from:
        q = q.filter(Call.call_start >= date_from)
    if date_to:
        q = q.filter(Call.call_start < date_to)
    return q


def calls_csv(session, tenant_id, **filters):
    q = calls_select(session, tenant_id, **filters)
    rows = q.order_by(Call.call_start.desc()).limit(50000).all()

    si, w = _writer()
    w.writerow(CALLS_HEADER)
    for call, cname, ctype, category, summary, _text in rows:
        duration = ''
        if call.call_start and call.call_end:
            duration = int((call.call_end - call.call_start).total_seconds())
        w.writerow([
            call.call_start.isoformat(sep=' ', timespec='seconds') if call.call_start else '',
            call.caller or '', call.callee or '', cname or '',
            ctype or '', duration, call.call_status or '',
            category or '', summary or '',
        ])
    return si.getvalue(), len(rows)
