import os
import io
import logging
import csv
import re
from datetime import datetime
import tempfile
from flask import Blueprint, current_app, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_
from models.model import get_db, Contact, TenantExtension
from pages.auth import effective_tenant_id, tenant_filter, redirect_tid
from pages.csvout import contacts_csv
from pages.api import CONTACT_TYPES

logger = logging.getLogger("contacts")
contacts_bp = Blueprint('contacts_bp', __name__, template_folder='../templates/contacts')

CSV_HEADER = ['name', 'phone', 'email', 'tags']


def get_session():
    return get_db()


def tenant_id():
    """Компания текущего запроса; None — платформенный администратор без scope."""
    return effective_tenant_id()


def scoped(query):
    """Контакты компании (ТЗ п.9).

    Прежняя таблица contacts была одна на всех: оператор «А» видел ФИО и
    договоры клиента «Б», если номер совпадал или просто в списке всех.
    """
    return tenant_filter(query, Contact.tenant_id)


# показать все контакты с фильтром по номеру телефона
@contacts_bp.route('/contacts')
@login_required
def contacts():
    search = request.args.get('search')
    ctype = request.args.get('contact_type') or None
    tid = tenant_id()

    with get_session() as session:
        query = scoped(session.query(Contact))
        if search:
            query = query.filter(
                or_(
                    Contact.phone.like(f'%{search}%'),
                    Contact.name.like(f'%{search}%')
                )
            )
        # Тип — не украшение списка: приёмка считает лиды отдельно, и без
        # фильтра экран «показать все лиды» пришлось бы листать глазами.
        if ctype in CONTACT_TYPES:
            query = query.filter(Contact.contact_type == ctype)
        result = query.all()
        # Номера, с которых разрешён click-to-call: только внутренние номера
        # своей компании. Список отдаётся сервером, а не собирается в браузере,
        # иначе «выбери любой номер» превратилось бы в подстановку чужого
        # endpoint-а прямо в запросе.
        exts = (session.query(TenantExtension)
                .filter(TenantExtension.tenant_id == tid,
                        TenantExtension.is_trunk == 0)
                .order_by(TenantExtension.exten).all()) if tid else []

    return render_template('contacts.html', contacts=result, search=search,
                           contact_type=ctype, types=CONTACT_TYPES,
                           extensions=[{'exten': e.exten, 'fio': e.fio}
                                       for e in exts],
                           modules=current_app.config['modules'])


@contacts_bp.route('/contacts/<int:id>/edit', methods=['GET', 'POST'])
@login_required
def edit_contact(id):
    with get_session() as session:
        # session.get(Contact, id) вернул бы чужой контакт — фильтруем.
        contact = scoped(session.query(Contact)).filter(Contact.id == id).first()
        if not contact:
            flash('Контакт не найден.', 'danger')
            return redirect_tid('contacts_bp.contacts', panel='admin_tenant_contacts')

        if request.method == 'POST':
            contact.name = request.form.get('name')
            contact.phone = request.form.get('phone')
            contact.email = request.form.get('email')
            contact.tags = request.form.get('tags')
            # Разметку типа ведёт клиент (ТЗ п.9.1): лид -> контакт ->
            # контрагент. Шаблон до этого показывал чекбокс «Лид» от старой
            # таблицы contacts, где такой колонки нет: управление выглядело
            # живым, а значение никуда не писалося.
            new_type = request.form.get('contact_type')
            if new_type in CONTACT_TYPES:
                contact.contact_type = new_type
            session.commit()
            flash('Контакт успешно обновлен!', 'success')
            return redirect_tid('contacts_bp.contacts', panel='admin_tenant_contacts')

    return render_template('edit_contact.html', contact=contact,
                           types=CONTACT_TYPES,
                           modules=current_app.config['modules'])


@contacts_bp.route('/contacts/new', methods=['GET', 'POST'])
@login_required
def create_contact():
    tid = tenant_id()
    if not tid:
        flash('Создание контакта доступно пользователю компании.', 'warning')
        return redirect_tid('contacts_bp.contacts', panel='admin_tenant_contacts')

    if request.method == 'POST':
        name = (request.form.get('name') or '').strip()
        phone = (request.form.get('phone') or '').strip()
        email = (request.form.get('email') or '').strip()
        tags = (request.form.get('tags') or '').strip()
        new_type = request.form.get('contact_type')
        errors = []
        if not name:
            errors.append('Имя обязательно.')
        if not phone or not re.match(r'^\d{11}$', phone):
            errors.append('Телефон — 11 цифр.')
        if new_type not in CONTACT_TYPES:
            new_type = None

        with get_session() as session:
            if not errors:
                dup = scoped(session.query(Contact)).filter(Contact.phone == phone).first()
                if dup:
                    errors.append('Этот номер уже есть в контактах компании.')
                else:
                    session.add(Contact(tenant_id=tid, name=name, phone=phone,
                                        email=email, tags=tags, contact_type=new_type))
                    session.commit()
                    flash('Контакт создан.', 'success')
                    return redirect_tid('contacts_bp.contacts', panel='admin_tenant_contacts')
            for e in errors:
                flash(e, 'danger')

    return render_template('edit_contact.html', contact=None, types=CONTACT_TYPES,
                           modules=current_app.config['modules'])


@contacts_bp.route('/contacts/<int:id>/delete', methods=['GET', 'POST'])
@login_required
def delete_contact(id):
    with get_session() as session:
        contact = scoped(session.query(Contact)).filter(Contact.id == id).first()
        if not contact:
            flash('Контакт не найден.', 'danger')
            return redirect_tid('contacts_bp.contacts', panel='admin_tenant_contacts')

        if request.method == 'POST':
            session.delete(contact)
            session.commit()
            flash('Контакт успешно удален!', 'success')
            return redirect_tid('contacts_bp.contacts', panel='admin_tenant_contacts')
    return render_template('delete_contact.html', contact=contact,
                           modules=current_app.config['modules'])


@contacts_bp.route('/contacts/download', methods=['GET'])
@login_required
def download_contacts():
    """Кнопка «Выгрузить CSV». Тот же экспорт, что GET /api/v1/contacts.

    Здесь не было return: функция присваивала output и заканчивалась, Flask
    получал None и отвечал 500. Строки, которые должны были вешать заголовки,
    лежали в конце upload_contacts после всех return и никогда не исполнялись.
    """
    tid = tenant_id()
    if not tid:
        flash('Выгрузка контактов доступна пользователю компании.', 'warning')
        return redirect_tid('contacts_bp.contacts', panel='admin_tenant_contacts')

    with get_session() as session:
        text, _ = contacts_csv(session, tid,
                               contact_type=request.args.get('contact_type') or None,
                               search=request.args.get('search') or None)

    resp = make_response(text)
    resp.headers['Content-Type'] = 'text/csv; charset=utf-8'
    resp.headers['Content-Disposition'] = 'attachment; filename=contacts.csv'
    return resp


@contacts_bp.route('/contacts/upload', methods=['GET', 'POST'])
@login_required
def upload_contacts():
    if request.method != 'POST':
        return render_template('upload_contacts.html',
                               modules=current_app.config['modules'])

    if 'file' not in request.files:
        flash('Нет файла для загрузки', 'warning')
        return redirect(request.url)

    file = request.files['file']
    if file.filename == '':
        flash('Не выбран файл', 'warning')
        return redirect(request.url)

    if not file.filename.lower().endswith('.csv'):
        logger.warning(f'Загружен файл контактов с неправильным расширением: {file.filename}')
        flash('Поддерживаются только CSV-файлы', 'warning')
        return redirect(request.url)

    tid = tenant_id()
    if not tid:
        flash('Загрузка контактов доступна пользователю компании.', 'warning')
        return redirect_tid('contacts_bp.contacts', panel='admin_tenant_contacts')

    filepath = os.path.join(tempfile.gettempdir(), file.filename)
    file.save(filepath)
    logger.info(f'загружен файл контактов: {filepath}')
    upload_time = datetime.now().replace(microsecond=0)

    try:
        with get_session() as session:
            with open(filepath, 'r', encoding='utf-8') as csv_file:
                reader = csv.reader(csv_file)
                next(reader)  # Пропускаем первую строку (заголовки)
                for row in reader:
                    try:
                        name, phone, email, tags = row[:4]
                    except ValueError:
                        continue  # Пропускаем строки с неверной структурой

                    # Дедупликация по (tenant_id, phone): один номер в двух
                    # компаниях — это два разных контакта.
                    contact = session.query(Contact).filter(
                        Contact.tenant_id == tid,
                        Contact.phone == phone).first()
                    if contact:
                        contact.name = name or contact.name
                        contact.email = email
                        contact.tags = tags
                        # Перезаписывать тип и источник у уже существующего
                        # контакта нельзя: лид, которого менеджер перевёл в
                        # «контрагенты», вернулся бы в лиды при следующем
                        # импорте того же файла.
                        contact.updated_at = upload_time
                    else:
                        session.add(Contact(
                            tenant_id=tid,
                            name=name,
                            phone=phone,
                            email=email,
                            tags=tags,
                            contact_type='contact',
                            source='csv',
                            created_at=upload_time,
                            updated_at=upload_time,
                        ))
            session.commit()
        flash('Контакты успешно загружены!', 'success')
        return redirect_tid('contacts_bp.contacts', panel='admin_tenant_contacts')
    except Exception as exc:
        logger.error(f'Ошибка при обработке файла контактов: {exc}')
        flash(f'Ошибка при обработке файла: {exc}', 'danger')
        return redirect(request.url)
    finally:
        if os.path.exists(filepath):
            os.remove(filepath)
