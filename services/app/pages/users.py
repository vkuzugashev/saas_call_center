import csv
import hashlib
from datetime import datetime
from io import StringIO
import logging
import os
import tempfile
from flask import Blueprint, current_app, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user, login_required
import requests
from sqlalchemy import func, select
from models.model import get_db, User, TenantExtension
from pages.auth import tenant_filter
from pages.auth import admin_required, effective_tenant_id, tenant_filter, redirect_tid
from pages.extens import _mirror_asterisk, _limits, _drop_asterisk

users_bp = Blueprint('users_bp', __name__, template_folder='../templates/users')

logger = logging.getLogger("users")

def get_session():
    return get_db()


def tenant_id():
    return effective_tenant_id()


def scoped(query):
    """Список пользователей компании (ТЗ п.3).

    Без фильтра любой вошедший оператор мог видеть и редактировать учётки
    чужих компаний, включая смену пароля.
    """
    return tenant_filter(query, User.tenant_id)


@users_bp.route('/users')
@login_required
@admin_required
def show_users():
    """
    Обработчик для отображения списка пользователей.

    Returns:
        Response: Ответ сервера.
    """
    with get_session() as session:
        users = scoped(session.query(User)).all()
        # SIP-номер (exten) каждого пользователя для колонки списка.
        exts = (session.query(TenantExtension)
                .filter(TenantExtension.tenant_id == tenant_id(),
                        TenantExtension.is_trunk == 0).all()
                if tenant_id() else [])
        ext_by_user = {e.user_id: e.exten for e in exts if e.user_id}
        return render_template('users.html',
                                users=users,
                                ext_by_user=ext_by_user,
                                modules = current_app.config['modules'])


def _exten_ok(exten):
    return exten.isdigit() and 3 <= len(exten) <= 5


def _save_extension(session, tid, user, exten, department, password, webrtc):
    """Единая форма: exten задан -> создать/обновить tenant_extensions + зеркало.

    SIP username = логин консоли (user.username), пароль общий с аккаунтом:
    в users — bcrypt (set_password), в tenant_extensions/ps_auths — plaintext
    (ограничение realtime Asterisk, auth_type=userpass). Возвращает None при
    успехе, иначе строку с текстом ошибки для flash.
    """
    if not _exten_ok(exten):
        return 'Внутренний номер — от 3 до 5 цифр.'

    endpoint_id = f'{tid}-{exten}' if tid else exten

    # exten занят другой строкой? Номер без аккаунта (user_id NULL) или
    # отвязанный ранее — можно привязать заново.
    taken = session.query(TenantExtension).filter(
        TenantExtension.tenant_id == tid,
        TenantExtension.exten == exten).first()
    if taken and taken.user_id not in (None, user.id):
        return f'Внутренний номер {exten} уже занят.'

    # У пользователя уже есть другой номер — exten не редактируется (часть PK).
    own = session.query(TenantExtension).filter(
        TenantExtension.tenant_id == tid,
        TenantExtension.user_id == user.id).first()
    if own and own.exten != exten:
        return (f'У пользователя уже привязан номер {own.exten}; '
                'номер нельзя сменить, только отвязать.')

    row = taken if taken else TenantExtension(
        tenant_id=tid, exten=exten, endpoint_id=endpoint_id,
        callerid=exten, fio=user.fio or '')
    if not taken:
        # Новый номер: пароль обязателен (колонка password NOT NULL, и без
        # него SIP-аккаунт неработоспособен). Пустой пароль допустим только
        # для уже существующего номера — тогда он не меняется.
        if not password:
            return ('Для привязки нового номера задайте пароль '
                    '(он же станет паролем софтона).')
        used, limit = _limits(session, tid)
        if used >= limit:
            return f'Превышен лимит номеров на тарифе ({limit}).'
        session.add(row)

    row.endpoint_id = endpoint_id
    # SIP username = логин консоли; пароль общий (пишем только если задан).
    row.username = user.username
    if password:
        row.password = password
    row.fio = user.fio or ''
    row.department = department
    row.webrtc_enabled = 1 if webrtc else 0
    row.user_id = user.id
    session.flush()
    _mirror_asterisk(session, endpoint_id, row.username,
                     row.password or '', tid, bool(row.webrtc_enabled))
    return None


def _unlink_extension(session, tid, user_id):
    """Отвязка = удаление номера: строка tenant_extensions + зеркало ps_*."""
    rows = session.query(TenantExtension).filter(
        TenantExtension.tenant_id == tid,
        TenantExtension.user_id == user_id).all()
    for row in rows:
        _drop_asterisk(session, row.endpoint_id)
        session.delete(row)


@users_bp.route('/users/new', methods=['GET', 'POST'])
@login_required
@admin_required
def create_user():
    """Единая форма «Пользователь»: аккаунт консоли + опциональный SIP-номер.

    exten задан -> пишем users (bcrypt) И tenant_extensions + зеркало ps_*
    (один пароль в двух таблицах, по-разному хранимый). exten пуст -> только
    users. Поддерживает предзаполнение из списка (?exten=&fio=&department=)
    для номеров без аккаунта.
    """
    # Предзаполнение из «номера без аккаунта» (GET-параметры).
    prefill = {k: request.args.get(k, '') for k in
               ('exten', 'fio', 'department')}

    with get_session() as session:
        if request.method == 'POST':
            username = request.form['username'].strip()
            fio = request.form['fio'].strip()
            phone = request.form['phone'].strip()
            password = request.form['password'].strip()
            exten = request.form.get('exten', '').strip()
            department = request.form.get('department', '').strip()
            webrtc = bool(request.form.get('webrtc'))

            if not password:
                flash('Пароль не может быть пустым.', 'danger')
                return render_template('user_edit.html', user=None,
                                       prefill=prefill,
                                       modules=current_app.config['modules'])

            user = User(username=username, fio=fio, phone=phone,
                        tenant_id=tenant_id())
            user.set_password(password)
            user.is_admin = 1 if request.form.get('is_admin') else 0
            user.updated_at = datetime.now()

            try:
                session.add(user)
                session.flush()
                if exten:
                    err = _save_extension(session, tenant_id(), user, exten,
                                          department, password, webrtc)
                    if err:
                        session.rollback()
                        flash(err, 'danger')
                        return render_template('user_edit.html', user=None,
                                               prefill=prefill,
                                               modules=current_app.config['modules'])
                session.commit()
                flash(f'Пользователь [{user.username}] успешно создан!', 'success')
                return redirect_tid('users_bp.show_users', panel='admin_tenant_users')
            except Exception as e:
                session.rollback()
                flash(f'Ошибка при создании пользователя [{username}]: {e}', 'danger')

    return render_template('user_edit.html',
                            user = None,
                            prefill = prefill,
                            modules = current_app.config['modules'])


@users_bp.route('/users/edit/<int:id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_user(id):
    """
    Обработчик для редактирования пользователя.

    Args:
        id (int): Идентификатор пользователя, которого нужно редактировать.

    Returns:
        Response: Ответ сервера.
    """
    with get_session() as session:
        
        user = scoped(session.query(User)).filter(User.id == id).first()        
        if not user:
            flash('Пользователь не найден.', 'danger')
            return redirect_tid('users_bp.show_users', panel='admin_tenant_users')
        
        if request.method == 'POST':
            # Получаем данные из формы
            user.fio = request.form['fio'].strip()
            user.phone = request.form['phone'].strip()
            user.is_admin = 1 if request.form.get('is_admin') else 0
            password = request.form['password'].strip()
            exten = request.form.get('exten', '').strip()
            department = request.form.get('department', '').strip()
            webrtc = bool(request.form.get('webrtc'))
            # user.updated_at = datetime.now()

            # Проверяем, если пароль введен и не пустая строка
            if password:
                user.set_password(password)

            try:
                if exten:
                    err = _save_extension(session, tenant_id(), user, exten,
                                          department, password, webrtc)
                    if err:
                        session.rollback()
                        flash(err, 'danger')
                        return render_template('user_edit.html', user=user,
                                               modules=current_app.config['modules'])
                else:
                    # exten очищен -> номер удаляется (tenant_extensions + ps_*).
                    _unlink_extension(session, tenant_id(), user.id)
                session.commit()

                flash(f'Пользователь [{user.username}] успешно обновлен!', 'success')
                return redirect_tid('users_bp.show_users', panel='admin_tenant_users')
            except Exception as e:
                session.rollback()
                flash(f'Ошибка при обновлении пользователя: {e}', 'danger')

        # Связанный номер (для единой формы: exten не редактируется, только
        # добавляется/отвязывается).
        ext = (session.query(TenantExtension)
               .filter(TenantExtension.tenant_id == tenant_id(),
                       TenantExtension.user_id == user.id,
                       TenantExtension.is_trunk == 0).first())
        return render_template('user_edit.html',
                                user = user,
                                ext = ext,
                                modules = current_app.config['modules'])


@users_bp.route('/users/delete/<int:id>', methods=['GET', 'POST'])
@login_required
@admin_required
def delete_user(id):
    """
    Обработчик для удаления пользователя.

    Args:
       id (int): Идентификатор пользователя, которого нужно удалить.

    Returns:
       Response: Ответ сервера.
    """
    with get_session() as session:

        user = scoped(session.query(User)).filter(User.id == id).first()        
        if not user:
            flash('Пользователь не найден.', 'danger')
            return redirect_tid('users_bp.show_users', panel='admin_tenant_users')
        
        if request.method == 'POST':
            if current_user.id == user.id:
                flash('Вы не можете удалить самого себя.', 'danger')
                return redirect_tid('users_bp.show_users', panel='admin_tenant_users')

            try:
                # Связанный номер удаляем вместе с аккаунтом (tenant_extensions
                # + зеркало ps_*): номер принадлежал этому сотруднику.
                _unlink_extension(session, tenant_id(), user.id)
                session.delete(user)
                session.commit()
                flash(f'Пользователь [{user.username}] успешно удален.', 'success')
                return redirect_tid('users_bp.show_users', panel='admin_tenant_users')  # Переходим на список пользователей
            except Exception as e:
                session.rollback()
                flash(f'Произошла ошибка при удалении пользователя: [{user.username}], {e}', 'danger')
                logger.error(f'Error deleting user with id={id}: {e}')
    
    return render_template('user_delete_confirm.html', user=user, modules=current_app.config['modules'])


CSV_HEADER = ['ID', 'ФИО', 'Отдел', 'Логин (email)', 'Внешний телефон',
              'Внутренний номер', 'Пароль', 'Админ', 'WebRTC']


@users_bp.route('/users/export_csv')
@login_required
@admin_required
def users_export_csv():
    """Единый CSV «Пользователи»: merge users + tenant_extensions по user_id.

    Колонка «Пароль» всегда пустая — пароли не выгружаем (в users bcrypt,
    в tenant_extensions plaintext; выгрузка хешей/паролей недопустима).
    """
    with get_session() as session:
        tid = tenant_id()
        users = scoped(session.query(User)).all()
        exts = (session.query(TenantExtension)
                .filter(TenantExtension.tenant_id == tid,
                        TenantExtension.is_trunk == 0).all()
                if tid else [])
        ext_by_user = {e.user_id: e for e in exts if e.user_id}

        si = StringIO()
        cw = csv.writer(si)
        cw.writerow(CSV_HEADER)
        for u in users:
            e = ext_by_user.get(u.id)
            cw.writerow([u.id, u.fio, e.department if e else '',
                         u.username, u.phone,
                         e.exten if e else '', '',
                         'да' if u.is_admin else '',
                         'да' if e and e.webrtc_enabled else ''])
        # Номера без аккаунта — тоже строки (логин/телефон пустые).
        user_ids = {u.id for u in users}
        for e in exts:
            if not e.user_id or e.user_id not in user_ids:
                cw.writerow(['', e.fio, e.department, '', '', e.exten, '',
                             '', 'да' if e.webrtc_enabled else ''])

        output = make_response(si.getvalue())
        output.headers["Content-Disposition"] = "attachment; filename=users.csv"
        output.headers["Content-type"] = "text/csv"
        return output

def _upsert_extension_from_csv(session, tid, user, exten, department,
                               password, webrtc):
    """CSV: exten задан -> upsert номера (username=логин, пароль общий)."""
    if not _exten_ok(exten):
        return f'Неверный внутренний номер «{exten}» (3–5 цифр).'
    taken = session.query(TenantExtension).filter(
        TenantExtension.tenant_id == tid,
        TenantExtension.exten == exten).first()
    if taken and taken.user_id not in (None, user.id):
        return f'Внутренний номер {exten} уже занят.'
    own = session.query(TenantExtension).filter(
        TenantExtension.tenant_id == tid,
        TenantExtension.user_id == user.id).first()
    if own and own.exten != exten:
        return (f'У пользователя [{user.username}] уже номер {own.exten}; '
                'в CSV указан другой — номер нельзя сменить.')
    row = taken if taken else TenantExtension(
        tenant_id=tid, exten=exten,
        endpoint_id=f'{tid}-{exten}' if tid else exten,
        callerid=exten, fio=user.fio or '')
    if not taken:
        # Новый номер: пароль обязателен (password NOT NULL в tenant_extensions).
        if not password:
            return (f'Для пользователя [{user.username}] указан новый номер '
                    f'{exten}, но в CSV не задан пароль.')
        used, limit = _limits(session, tid)
        if used >= limit:
            return f'Превышен лимит номеров на тарифе ({limit}).'
        session.add(row)
    row.endpoint_id = f'{tid}-{exten}' if tid else exten
    row.username = user.username
    if password:
        row.password = password
    row.fio = user.fio or ''
    row.department = department
    row.webrtc_enabled = 1 if webrtc else 0
    row.user_id = user.id
    session.flush()
    _mirror_asterisk(session, row.endpoint_id, row.username,
                     row.password or '', tid, bool(row.webrtc_enabled))
    return None


@users_bp.route('/users/upload_csv', methods=['GET', 'POST'])
@login_required
@admin_required
def users_upload_csv():
    """
    Обработчик для загрузки пользователей из CSV-файла.

    Returns:
        Response: Ответ сервера.
    """
    if request.method == 'POST':
        # Проверяем, есть ли файл в запросе
        if 'file' not in request.files:
            flash('Нет файла для загрузки', 'warning')
            return redirect(request.url)
        
        file = request.files['file']

        # Если пользователь не выбрал файл
        if file.filename == '':
            flash('Не выбран файл', 'warning')
            return redirect(request.url)      

        # Проверяем расширение файла
        if not file.filename.lower().endswith('.csv'):
            logger.warning(f'Загружен файл пользователей с неправильным расширением: {file.filename}')
            flash('Поддерживаются только CSV-файлы','warning')
            return redirect(request.url)

        # Получаем путь к временному файлу
        filepath = os.path.join(tempfile.gettempdir(), file.filename)
        file.save(filepath)

        logger.info(f'загружен файл пользователей: {filepath}')

        # Чтение данных из загруженного CSV-файла
        try:
            with get_session() as session:
                with open(filepath, mode='r', encoding='utf-8') as csvfile:
                    reader = csv.reader(csvfile)
                    header = next(reader, [])
                    # Единый формат распознаём по колонке «Внутренний номер»;
                    # старый 5-колоночный (ID;логин;ФИО;телефон;пароль) — как раньше.
                    merged = 'Внутренний номер' in header
                    tid = tenant_id()

                    for row in reader:
                        if not row:
                            continue
                        if merged:
                            # ID;ФИО;Отдел;Логин;Телефон;Номер;Пароль;Админ;WebRTC
                            (_, fio, department, username, phone, exten,
                             password, _is_admin, webrtc) = (row + [''] * 9)[:9]
                            exten = (exten or '').strip()
                            department = (department or '').strip()
                            webrtc = (webrtc or '').strip().lower() in ('да', '1', 'yes', 'true')
                        else:
                            _, username, fio, phone, password = row
                            department = exten = ''
                            webrtc = False
                        username = (username or '').strip()
                        if not username:
                            continue
                        if password:
                            password = password.strip()

                        existing_user = scoped(
                            session.query(User)
                        ).filter(User.username == username).first()

                        if existing_user:
                            # Обновляем данные существующего пользователя
                            existing_user.fio = fio
                            existing_user.phone = phone
                            if current_user.id == existing_user.id:
                                if password:
                                    flash('Вы не можете сменить пароль у самого себя.', 'danger')
                                    password = ''
                            else:
                                # если пароль не задан оставляем прежний
                                if password:
                                    existing_user.set_password(password)
                            user = existing_user
                        else:
                            # Создаем нового пользователя
                            if not password:
                                logger.warning(f'Для нового пользователя не задан пароль: {username}')
                                flash(f'Для нового пользователя не задан пароль: {username}', 'danger')
                                return redirect(request.url)
                            user = User(username=username, fio=fio, phone=phone,
                                        tenant_id=tid)
                            user.set_password(password)
                            session.add(user)
                            session.flush()

                        if merged and exten:
                            err = _upsert_extension_from_csv(
                                session, tid, user, exten, department,
                                password, webrtc)
                            if err:
                                session.rollback()
                                flash(err, 'danger')
                                return redirect(request.url)

                # Сохраняем изменения в базу данных
                session.commit()

                if not merged:
                    # Только старый формат «заменяет список»: чистим тех, кого
                    # нет в файле (кроме admin). Единый формат — аддитивный
                    # upsert: ничего не удаляет.
                    stale = session.query(User).filter(User.updated_at < func.now())
                    if tid:
                        stale = stale.filter(User.tenant_id == tid)
                    else:
                        stale = stale.filter(User.tenant_id.is_(None))

                    admin_user = scoped(
                        session.query(User)
                    ).filter(User.username == current_app.config['MANAGER_USER']).first()
                    if admin_user:
                        stale.filter(User.id != admin_user.id).delete()
                    else:
                        # если не найден админ то удаляем пользователей компании
                        stale.delete()

                    session.commit()

            flash('Данные успешно загружены!', 'success')
            return redirect_tid('users_bp.show_users', panel='admin_tenant_users')

        except Exception as e:
            flash(f'Ошибка при обработке файла: {e}', 'danger')
            logger.error(f'Ошибка при обработке файла: {e}')
            return redirect(request.url)

        finally:
            # Удаляем файл после обработки
            os.remove(filepath)

    else:
        return render_template('users_upload_file.html')
