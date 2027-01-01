"""Экран «Номера» (ТЗ п.6.3, экран 1).

Раньше страница писала department/fio прямо в ps_endpoints. Это не работало по
двум причинам:

  * таких колонок в схеме Asterisk нет (см. initdb/01), то есть INSERT падал
    с «Unknown column», а до миграции — создавал колонки, которых Asterisk не
    понимает;
  * ps_endpoints — таблица Asterisk, человекочитаемые поля живут в
    tenant_extensions.

Здесь: пишем tenant_extensions, и только потом зеркалим ps_aors / ps_auths /
ps_endpoints по шаблону tenant-base. Ни одного `pjsip reload`: realtime
читается при первом обращении к объекту.
"""

import csv
import logging
import os
import tempfile
from io import StringIO

from flask import (Blueprint, current_app, flash, make_response, redirect,
                   render_template, request, url_for)
from flask_login import current_user, login_required
from sqlalchemy import func

from models.model import (get_db, PJSIPAor, PJSIPAuth, PJSIPEndpoint,
                          Tenant, TenantExtension, User)
from pages.auth import tenant_filter
from pages.auth import admin_required, effective_tenant_id, tenant_filter, redirect_tid
from pages.notify import maps_changed

logger = logging.getLogger("extens")
extens_bp = Blueprint('extens_bp', __name__,
                      template_folder='../templates/extens')

# Шаблон tenant-base (ТЗ п.6.1): поля endpoint-а клиент не видит вовсе.
ENDPOINT_TEMPLATE = {
    'transport': 'transport-wss',
    'context': 'tenant-internal',
    'disallow': 'all',
    'allow': 'opus,alaw,ulaw',
    'direct_media': 'no',
    'rewrite_contact': 'yes',
    'rtp_symmetric': 'yes',
    'media_address': os.getenv('ASTERISK_HOST', 'asterisk'),
    'dtls_auto_generate_cert': 'yes',
    'webrtc': 'yes',
    'language': 'ru',
}
AOR_TEMPLATE = {'max_contacts': 1, 'remove_existing': 'yes',
                'qualify_frequency': 60}


def get_session():
    return get_db()


def tenant_id():
    return effective_tenant_id()


def scoped(query):
    return tenant_filter(query, TenantExtension.tenant_id)


def _limits(session, tid):
    """Валидатор ДО INSERT (ТЗ п.5.4), а не сообщение от Asterisk после.

    Возвращает (занято, лимит). При превышении вызывающий обязан показать 403
    в консоли, а не отдать запись в БД.
    """
    count = session.query(func.count()).select_from(TenantExtension)
    if tid:
        count = count.filter(TenantExtension.tenant_id == tid)
    used = count.scalar() or 0

    max_ext = 5
    if tid:
        tenant = session.query(Tenant).filter(Tenant.id == tid).first()
        max_ext = tenant.max_extensions if tenant else 0
    return used, max_ext



def _mirror_asterisk(session, endpoint_id, username, password, tenant, webrtc):
    """INSERT в ps_aors / ps_auths / ps_endpoints. Без reload."""
    aor = session.get(PJSIPAor, endpoint_id) or PJSIPAor(id=endpoint_id)
    for k, v in AOR_TEMPLATE.items():
        setattr(aor, k, v)
    session.add(aor)

    auth = session.get(PJSIPAuth, endpoint_id) or PJSIPAuth(id=endpoint_id)
    auth.username = username
    auth.auth_type = 'userpass'
    auth.password = password
    session.add(auth)

    ep = session.get(PJSIPEndpoint, endpoint_id) or PJSIPEndpoint(id=endpoint_id)
    for k, v in ENDPOINT_TEMPLATE.items():
        setattr(ep, k, v)
    ep.aors = endpoint_id
    ep.auth = endpoint_id
    ep.tenantid = tenant
    if not webrtc:
        # Softphone по UDP/TURN: WebRTC-настройки ломают медиа.
        ep.webrtc = 'no'
        ep.transport = 'transport-udp-nat'
    session.add(ep)


def _drop_asterisk(session, endpoint_id):
    session.query(PJSIPEndpoint).filter(PJSIPEndpoint.id == endpoint_id).delete()
    session.query(PJSIPAuth).filter(PJSIPAuth.id == endpoint_id).delete()
    session.query(PJSIPAor).filter(PJSIPAor.id == endpoint_id).delete()


@extens_bp.route('/extens')
@login_required
@admin_required
def show_extens():
    with get_session() as session:
        query = scoped(session.query(TenantExtension)).filter(
            TenantExtension.is_trunk == 0)

        selected_department = request.args.get('department')
        if selected_department:
            query = query.filter(TenantExtension.department == selected_department)

        extens = query.order_by(TenantExtension.exten).all()
        departments = scoped(session.query(TenantExtension.department)
                             .distinct()).all()

        return render_template('extens.html',
                               extens=extens,
                               departments=departments,
                               selected_department=selected_department,
                               modules=current_app.config['modules'])


@extens_bp.route('/extens/new', methods=['GET', 'POST'])
@login_required
@admin_required
def create_exten():
    """«Добавить» -> INSERT в tenant_extensions + зеркало в ps_* (ТЗ п.6.3).

    Ни одного поля конфига на экране: только номер, ФИО, отдел, логин, пароль.
    """
    tid = tenant_id()
    with get_session() as session:
        departments = scoped(session.query(TenantExtension.department)
                             .distinct()).all()
        # Аккаунты консоли компании — для селекта «Сотрудник»: номер связывается
        # с пользователем (users.id), чтобы один человек не заводился дважды.
        tenant_users = (session.query(User)
                        .filter(User.tenant_id == tid)
                        .order_by(User.fio).all() if tid else [])

        if request.method == 'POST':
            exten = request.form['exten'].strip()
            department = request.form.get('department', '').strip()
            fio = request.form.get('fio', '').strip()
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip()
            user_id = request.form.get('user_id') or None
            if user_id:
                try:
                    user_id = int(user_id)
                except ValueError:
                    user_id = None
            # Сотрудник должен принадлежать этой же компании (scoped-валидация).
            if user_id and tid:
                linked = (session.query(User)
                          .filter(User.id == user_id, User.tenant_id == tid)
                          .first())
                if not linked:
                    user_id = None
                elif not fio:
                    # Подтягиваем ФИО из аккаунта, если поле оставили пустым.
                    fio = linked.fio or ''

            if not exten.isdigit() or not (3 <= len(exten) <= 5):
                flash('Номер — от 3 до 5 цифр.', 'danger')
                return render_template('exten_create.html',
                                       departments=departments,
                                       tenant_users=tenant_users,
                                       modules=current_app.config['modules'])
            if not all([username, password]):
                flash('Логин и пароль обязательны.', 'danger')
                return render_template('exten_create.html',
                                       departments=departments,
                                       tenant_users=tenant_users,
                                       modules=current_app.config['modules'])

            used, limit = _limits(session, tid)
            if used >= limit:
                flash(f'Превышен лимит номеров на тарифе ({limit}).', 'danger')
                return render_template('exten_create.html',
                                       departments=departments,
                                       tenant_users=tenant_users,
                                       modules=current_app.config['modules']), 403

            endpoint_id = f'{tid}-{exten}' if tid else exten
            exists = scoped(session.query(TenantExtension)).filter(
                TenantExtension.exten == exten).first()
            if exists:
                flash(f'Номер {exten} уже занят.', 'danger')
                return redirect_tid('extens_bp.show_extens', panel='admin_tenant_exten')

            try:
                row = TenantExtension(
                    tenant_id=tid, exten=exten, endpoint_id=endpoint_id,
                    username=username, password=password, callerid=exten,
                    fio=fio, department=department, user_id=user_id,
                )
                session.add(row)
                session.flush()
                _mirror_asterisk(session, endpoint_id, username, password,
                                 tid, webrtc=True)
                session.commit()
                maps_changed("extens")
                flash(f'Номер {exten} создан. Reload не требуется.', 'success')
                return redirect_tid('extens_bp.show_extens', panel='admin_tenant_exten')
            except Exception as exc:
                session.rollback()
                logger.error(f'Не удалось создать номер {exten}: {exc}')
                flash(f'Ошибка при создании: {exc}', 'danger')

        return render_template('exten_create.html',
                               departments=departments,
                               tenant_users=tenant_users,
                               modules=current_app.config['modules'])


@extens_bp.route('/extens/edit/<exten>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_exten(exten):
    tid = tenant_id()
    with get_session() as session:
        row = scoped(session.query(TenantExtension)).filter(
            TenantExtension.exten == exten).first()
        if not row:
            flash('Абонент не найден.', 'danger')
            return redirect_tid('extens_bp.show_extens', panel='admin_tenant_exten')

        departments = scoped(session.query(TenantExtension.department)
                             .distinct()).all()
        tenant_users = (session.query(User)
                        .filter(User.tenant_id == tid)
                        .order_by(User.fio).all() if tid else [])

        if request.method == 'POST':
            row.fio = request.form.get('fio', '').strip()
            row.department = request.form.get('department', '').strip()
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip()
            if username:
                row.username = username
            if password:
                row.password = password
            # Связь с аккаунтом консоли: «— без аккаунта —» приходит пустой
            # строкой и снимает связь; иначе валидируем принадлежность компании.
            new_user_id = request.form.get('user_id') or None
            if new_user_id:
                try:
                    new_user_id = int(new_user_id)
                except ValueError:
                    new_user_id = None
            if new_user_id and tid:
                linked = (session.query(User)
                          .filter(User.id == new_user_id, User.tenant_id == tid)
                          .first())
                if not linked:
                    new_user_id = None
                elif not row.fio:
                    row.fio = linked.fio or ''
            row.user_id = new_user_id

            try:
                _mirror_asterisk(session, row.endpoint_id, row.username,
                                 row.password, tid,
                                 webrtc=bool(row.webrtc_enabled))
                session.commit()
                maps_changed("extens")
                flash(f'Номер {exten} обновлён.', 'success')
                return redirect_tid('extens_bp.show_extens', panel='admin_tenant_exten')
            except Exception as exc:
                session.rollback()
                logger.error(f'Не удалось обновить {exten}: {exc}')
                flash(f'Ошибка: {exc}', 'danger')

        return render_template('exten_edit.html', ep=row,
                               departments=departments,
                               tenant_users=tenant_users,
                               username=row.username,
                               modules=current_app.config['modules'])


@extens_bp.route('/extens/delete/<exten>', methods=['GET', 'POST'])
@login_required
@admin_required
def delete_exten(exten):
    with get_session() as session:
        row = scoped(session.query(TenantExtension)).filter(
            TenantExtension.exten == exten).first()
        if not row:
            flash('Абонент не найден.', 'danger')
            return redirect_tid('extens_bp.show_extens', panel='admin_tenant_exten')

        if request.method == 'POST':
            endpoint_id = row.endpoint_id
            try:
                session.delete(row)
                _drop_asterisk(session, endpoint_id)
                session.commit()
                maps_changed("extens")
                flash(f'Номер {exten} удалён.', 'success')
            except Exception as exc:
                session.rollback()
                logger.error(f'Не удалось удалить {exten}: {exc}')
                flash(f'Ошибка при удалении: {exc}', 'danger')
            return redirect_tid('extens_bp.show_extens', panel='admin_tenant_exten')

        return render_template('exten_delete_confirm.html', exten=row,
                               modules=current_app.config['modules'])


@extens_bp.route('/extens/export_csv')
@login_required
@admin_required
def extens_export_csv():
    with get_session() as session:
        rows = scoped(session.query(TenantExtension)).all()

        si = StringIO()
        cw = csv.writer(si)
        cw.writerow(['Номер', 'Отдел', 'Логин', 'ФИО', 'Очередь', 'Пароль'])
        for ep in rows:
            cw.writerow([ep.exten, ep.department, ep.username, ep.fio,
                         None, None])

        output = make_response(si.getvalue())
        output.headers["Content-Disposition"] = "attachment; filename=extens.csv"
        output.headers["Content-type"] = "text/csv"
        return output


@extens_bp.route('/extens/upload_csv', methods=['GET', 'POST'])
@login_required
@admin_required
def extens_upload_csv():
    if request.method != 'POST':
        return render_template('extens_upload_file.html',
                               modules=current_app.config['modules'])

    if 'file' not in request.files:
        flash('Нет файла для загрузки', 'warning')
        return redirect(request.url)

    file = request.files['file']
    if file.filename == '' or not file.filename.lower().endswith('.csv'):
        flash('Поддерживаются только CSV-файлы', 'warning')
        return redirect(request.url)

    tid = tenant_id()
    if not tid:
        flash('Загрузка номеров доступна пользователю компании.', 'warning')
        return redirect_tid('extens_bp.show_extens', panel='admin_tenant_exten')

    filepath = os.path.join(tempfile.gettempdir(), file.filename)
    file.save(filepath)
    logger.info(f'загружен файл абонентов: {filepath}')

    try:
        with get_session() as session:
            used, limit = _limits(session, tid)
            with open(filepath, mode='r', encoding='utf-8') as csvfile:
                reader = csv.reader(csvfile)
                next(reader)
                for row in reader:
                    try:
                        exten, department, username, fio, _, password = row
                    except ValueError:
                        continue

                    exten = exten.strip()
                    password = password.strip()
                    if not exten.isdigit() or not password:
                        logger.warning(f'Пропущена строка без номера/пароля: {row}')
                        continue

                    if used >= limit:
                        flash(f'Лимит номеров на тарифе ({limit}) достигнут, '
                              f'остальные строки пропущены.', 'warning')
                        break

                    endpoint_id = f'{tid}-{exten}'
                    existing = session.query(TenantExtension).filter(
                        TenantExtension.tenant_id == tid,
                        TenantExtension.exten == exten).first()
                    if existing:
                        existing.department = department
                        existing.fio = fio
                        existing.username = username
                        existing.password = password
                    else:
                        session.add(TenantExtension(
                            tenant_id=tid, exten=exten,
                            endpoint_id=endpoint_id, username=username,
                            password=password, callerid=exten,
                            fio=fio, department=department))
                        used += 1
                    session.flush()
                    _mirror_asterisk(session, endpoint_id, username, password,
                                     tid, webrtc=True)
            session.commit()
            maps_changed("extens")
        flash('Данные успешно загружены!', 'success')
        return redirect_tid('extens_bp.show_extens', panel='admin_tenant_exten')
    except Exception as exc:
        logger.error(f'Ошибка при обработке файла абонентов: {exc}')
        flash(f'Ошибка при обработке файла: {exc}', 'danger')
        return redirect(request.url)
    finally:
        if os.path.exists(filepath):
            os.remove(filepath)



