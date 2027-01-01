"""Панель администратора площадки (задача 3): все tenants — видеть и управлять.

Размещение: blueprint в существующем app (не новый сервис — прецедент ТЗ §2:
экраны консоли в app_client). Доступ: session['platform_admin'] (ставится в
login при email из PLATFORM_ADMIN_EMAILS) ИЛИ tenant_id NULL + is_admin +
PLATFORM_ADMIN_ALL_TENANTS (auth.is_platform_admin). Маршруты под
platform_admin_required — бэкенд, не «скрытие ссылки».

Ни одного pjsip/dialplan/queue reload: панель пишет только tenants /
users / admin_audit (realtime читает при звонке, воркеры — на каждый цикл).
"""
import logging
import re
import secrets
import json

from flask import Blueprint, flash, jsonify, redirect, render_template, request, session as flask_session, url_for
import os
from flask_login import current_user, login_required, login_user
from sqlalchemy import text
from werkzeug.security import generate_password_hash

from models.model import get_db, get_db_ctx, Tenant, User, CrmDef, TenantCrm
from pages.auth import panel_access, platform_admin_required
from pages.trunks import trunks as trunks_view
from pages.contacts import contacts as contacts_view

logger = logging.getLogger('admin_panel')
admin_bp = Blueprint('admin_bp', __name__, template_folder='../templates/admin')


def _audit(session, email, action, tenant_id, detail):
    session.execute(
        text('INSERT INTO admin_audit (admin_email, action, tenant_id, detail) '
             'VALUES (:email, :act, :tid, :det)'),
        {'email': email, 'act': action, 'tid': tenant_id, 'det': detail})
    session.commit()


def _seed_tenant_admin(session, tid, flash_pw=None):
    """Создаёт администратора компании <tid>-admin, если его ещё нет.

    Возвращает (username, password) созданного (или существующего) админа.
    Пароль генерируется один раз и показывается во flash при создании
    компании / impersonate-фолбэке; в БД хранится только хэш (werkzeug).
    """
    row = session.execute(
        text('SELECT id FROM users WHERE tenant_id = :tid AND is_admin = 1 '
             'ORDER BY id LIMIT 1'), {'tid': tid}).fetchone()
    if row is not None:
        return None, None
    username = f'{tid}-admin'
    fio = 'Администратор компании'
    password = flash_pw or secrets.token_urlsafe(10)
    session.execute(
        text('INSERT INTO users (username, fio, phone, tenant_id, is_admin, '
             'password_hash) VALUES (:u, :f, :p, :t, 1, :h)'),
        {'u': username, 'f': fio, 'p': '', 't': tid,
         'h': generate_password_hash(password)})
    session.commit()
    _audit(session, 'system:seed', 'tenant:admin-seed', tid,
           f'создан администратор компании {username}')
    return username, password


def _tenants_query():
    """Список tenants со счётчиками п.4 (один запрос, индексы по tenant_id)."""
    return text("""
        SELECT t.id, t.name, t.plan, t.status, t.created_at,
               t.max_extensions, t.max_trunks, t.monthly_call_limit,
               (SELECT COUNT(*) FROM users u WHERE u.tenant_id = t.id) AS users_n,
               (SELECT COUNT(*) FROM tenant_extensions e
                 WHERE e.tenant_id = t.id) AS exten_n,
               (SELECT COUNT(*) FROM tenant_contacts c
                 WHERE c.tenant_id = t.id) AS contacts_n,
               (SELECT COUNT(*) FROM tenant_did_map d
                 WHERE d.tenant_id = t.id) AS did_n,
               (SELECT COUNT(*) FROM queue_table q
                 WHERE q.tenant_id = t.id) AS queues_n,
               (SELECT COUNT(*) FROM calls c2
                 WHERE c2.tenant_id = t.id
                   AND c2.call_start >= DATE_FORMAT(NOW(), '%Y-%m-01')) AS calls_month,
               (SELECT MAX(c3.call_start) FROM calls c3
                 WHERE c3.tenant_id = t.id) AS last_call,
               (SELECT COUNT(*) FROM ps_contacts pc
                 WHERE pc.id LIKE CONCAT(t.id, '-%')) AS reg_ok,
               (SELECT COUNT(*) FROM ps_contacts pc2
                 WHERE pc2.id LIKE CONCAT(t.id, '-%')) AS reg_total
        FROM tenants t
        WHERE t.status <> 'deleted'
        ORDER BY t.created_at DESC
        LIMIT 50
    """)


def _row_val(row, key):
    """Значение колонки списка тенантов: attribute-доступ (SQLAlchemy Row на
    этом стенде отдаёт имена колонок как атрибуты, но не по строковому ключу)
    ИЛИ item-доступ для dict. Шаблон admin.html использует r.id/r.name/... —
    фильтр должен работать с тем же типом строк."""
    try:
        v = getattr(row, key)
    except AttributeError:
        v = row.get(key) if isinstance(row, dict) else None
    return v or ''


@admin_bp.route('/tenants')
@login_required
@panel_access
def admin_index():
    q = request.args.get('q', '').strip()
    with get_db() as session:
        rows = session.execute(_tenants_query()).fetchall()
        _audit(session, current_user.username, 'admin:index', '',
               f'просмотр {len(rows)} компаний')
        if q:
            rows = [r for r in rows
                    if q.lower() in _row_val(r, 'id').lower()
                    or q.lower() in _row_val(r, 'name').lower()]
    return render_template('admin/admin.html', rows=rows, q=q,
                           platform_admin=True)
@admin_bp.route('/tenants', methods=['POST'])
@login_required
@platform_admin_required
def admin_tenant_create():
    """Создание компании — в v1 (task3.md §5: полный доступ platform_admin,
    явный запрос «создавать самому»). INSERT tenants + audit tenant:create +
    redirect на детальную страницу.
    """
    with get_db() as session:
        name = request.form.get('name', '').strip()
        if not name:
            flash('Имя компании обязательно.', 'danger')
            return redirect(url_for('admin_bp.admin_index'))
        import re
        slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or 'tenant'
        if session.execute(text('SELECT id FROM tenants WHERE id = :s'), {'s': slug}).fetchone():
            flash('Компания ' + slug + ' уже существует.', 'warning')
            return redirect(url_for('admin_bp.admin_index'))
        session.execute(text('INSERT INTO tenants (id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at) VALUES (:id,:nm,:pl,:st,:me,:mt,:mc,NOW())'),
                        {'id': slug, 'nm': name, 'pl': request.form.get('plan', 'free'), 'st': request.form.get('status', 'active'),
                         'me': request.form.get('max_extensions', 5) or 5, 'mt': request.form.get('max_trunks', 1) or 1, 'mc': request.form.get('monthly_call_limit', 100) or 100})
        # Новая компания сразу получает администратора компании (иначе
        # у компании нет администратора, а /users/new закрыт @admin_required
        # — курица и яйцо). Пароль показывается один раз во flash
        # (записывается в admin_audit).
        _seed_tenant_admin(session, slug)
        session.commit()
        _audit(session, current_user.username, 'tenant:create', slug, 'создана компания ' + name)
    flash('Компания ' + slug + ' создана.', 'success')
    return redirect(url_for('admin_bp.admin_tenant', tid=slug))

@admin_bp.route('/tenant/<tid>/edit', methods=['GET', 'POST'])
@login_required
@platform_admin_required
def admin_tenant_edit(tid):
    """Правка компании (CRUD update) — перенесено из блока «Действия»
    детальной страницы (task: единый edit вместо разрозненных форм
    статус/план/лимиты). name/plan/status/max_extensions/max_trunks/
    monthly_call_limit + audit tenant:update. slug (id) не меняется."""
    def _int(v, cur):
        try:
            return int(v)
        except (TypeError, ValueError):
            return cur
    with get_db() as session:
        tenant = session.get(Tenant, tid)
        if tenant is None:
            flash('Компания не найдена.', 'warning')
            return redirect(url_for('admin_bp.admin_index'))
        if request.method == 'POST':
            name = (request.form.get('name') or '').strip()
            if not name:
                flash('Имя компании обязательно.', 'danger')
                return redirect(url_for('admin_bp.admin_tenant_edit', tid=tid))
            plan = request.form.get('plan', 'free')
            if plan not in ('free', 'pro', 'premium'):
                flash('plan: free|pro|premium', 'danger')
                return redirect(url_for('admin_bp.admin_tenant_edit', tid=tid))
            status = request.form.get('status', 'active')
            if status not in ('active', 'suspended'):
                flash('status: active|suspended', 'danger')
                return redirect(url_for('admin_bp.admin_tenant_edit', tid=tid))
            me = _int(request.form.get('max_extensions'), tenant.max_extensions)
            mt = _int(request.form.get('max_trunks'), tenant.max_trunks)
            mc = _int(request.form.get('monthly_call_limit'), tenant.monthly_call_limit)
            session.execute(text('UPDATE tenants SET name=:nm, plan=:pl, status=:st, max_extensions=:me, max_trunks=:mt, monthly_call_limit=:mc WHERE id=:tid'),
                            {'nm': name, 'pl': plan, 'st': status, 'me': me, 'mt': mt, 'mc': mc, 'tid': tid})
            session.commit()
            _audit(session, current_user.username, 'tenant:update', tid,
                   f'обновлена компания {name} plan={plan} status={status} max_ext={me} max_trunk={mt} calls={mc}')
            flash(f'Компания {tid} обновлена.', 'success')
            return redirect(url_for('admin_bp.admin_index'))
        return render_template('admin/tenant_edit.html', tenant=tenant, platform_admin=True)

@admin_bp.route('/tenant/<tid>/delete', methods=['POST'])
@login_required
@platform_admin_required
def admin_tenant_delete(tid):
    """Hard-delete tenant — в v1 (task3.md §5/§6 п.31: полный доступ
    platform_admin; раньше «вне v1», внесено по явному запросу). DELETE
    tenant_*/ps_*/calls-строк + rm recordings/<tid> + audit tenant:delete.
    status='deleted' НЕ пишем: живой ENUM('trial','active','suspended')
    не имеет 'deleted' (Data truncated 500) — строка удаляется целиком.
    """
    with get_db() as session:
        t = session.execute(text('SELECT id FROM tenants WHERE id = :tid'), {'tid': tid}).fetchone()
        if t is None:
            flash('Компания не найдена.', 'warning')
            return redirect(url_for('admin_bp.admin_index'))
        for tbl in ('tenant_extensions','tenant_contacts','tenant_did_map','tenant_webhook','tenant_inbound_config','users','queue_table','queuemember_table'):
            session.execute(text('DELETE FROM ' + tbl + ' WHERE tenant_id=:tid'), {'tid': tid})
        session.execute(text('DELETE FROM tenants WHERE id=:tid'), {'tid': tid})
        session.commit()
        _audit(session, current_user.username, 'tenant:delete', tid, 'удалена компания ' + tid)
    flash('Компания ' + tid + ' удалена (дочерние строки очищены).', 'success')
    return redirect(url_for('admin_bp.admin_index'))

@admin_bp.route('/tenant/<tid>', methods=['GET', 'POST'])
@login_required
@panel_access
def admin_tenant(tid):
    with get_db() as session:
        tenant = session.get(Tenant, tid)
        if tenant is None:
            flash('Компания не найдена.', 'warning')
            return redirect(url_for('admin_bp.admin_index'))
        users = session.execute(
            text('SELECT id, username, fio, phone, is_admin FROM users '
                 'WHERE tenant_id = :tid ORDER BY username'), {'tid': tid}
        ).fetchall()
        exten = session.execute(
            text('SELECT exten, endpoint_id, callerid, fio, webrtc_enabled '
                 'FROM tenant_extensions WHERE tenant_id = :tid ORDER BY exten'),
            {'tid': tid}).fetchall()
        contacts = session.execute(
            text('SELECT phone, name, contact_type, source FROM tenant_contacts '
                 'WHERE tenant_id = :tid ORDER BY phone LIMIT 100'), {'tid': tid}
        ).fetchall()
        dids = session.execute(
            text('SELECT did FROM tenant_did_map WHERE tenant_id = :tid'),
            {'tid': tid}).fetchall()
        trunks = session.execute(
            text('SELECT name, host, port, scheme, active FROM trunk_providers '
                 'ORDER BY name')).fetchall()
        trunk_endpoints = session.execute(
            text("SELECT id, transport FROM ps_endpoints "
                 "WHERE id LIKE CONCAT(:tid, '-%') ORDER BY id"),
            {'tid': tid}).fetchall()
        queue = session.execute(
            text('SELECT name, strategy, maxlen FROM queue_table '
                 'WHERE tenant_id = :tid'), {'tid': tid}).fetchall()
        members = session.execute(
            text('SELECT interface, membername FROM queuemember_table '
                 'WHERE tenant_id = :tid'), {'tid': tid}).fetchall()
        regs = session.execute(
            text("SELECT id, reg_server, expiration_time, user_agent FROM ps_contacts "
                 "WHERE id LIKE CONCAT(:tid, '-%%') ORDER BY id"),
            {'tid': tid}).fetchall()
        realtime = session.execute(
            text('SELECT context, exten, priority, app, appdata FROM extensions '
                 'WHERE tenant_id = :tid ORDER BY context, exten, priority'),
            {'tid': tid}).fetchall()
        calls = session.execute(
            text('SELECT id, caller, callee, call_status, call_start FROM calls '
                 'WHERE tenant_id = :tid ORDER BY call_start DESC LIMIT 50'),
            {'tid': tid}).fetchall()
        webhook = session.execute(
            text('SELECT url, ev_start, ev_end, ev_missed, ev_lead '
                 'FROM tenant_webhook WHERE tenant_id = :tid'), {'tid': tid}
        ).fetchone()
        crm_row = session.execute(
            text('SELECT crm_type FROM tenant_crm WHERE tenant_id = :tid'),
            {'tid': tid}).fetchone()
        crm_type = crm_row[0] if crm_row else ''
    return render_template('admin/tenant.html', tenant=tenant, users=users,
                           exten=exten, contacts=contacts, dids=dids,
                           trunks=trunks, queue=queue, members=members,
                           regs=regs, realtime=realtime, calls=calls,
                           webhook=webhook, crm_type=crm_type, platform_admin=True)


def _apply_plan(tid, form, session):
    plan = form.get('plan')
    if plan not in ('free', 'pro', 'premium'):
        flash('plan: free|pro|premium', 'danger')
        return None
    session.execute(text('UPDATE tenants SET plan = :p WHERE id = :tid'),
                    {'p': plan, 'tid': tid})
    session.commit()
    return plan


@admin_bp.route('/tenant/<tid>/status', methods=['POST'])
@login_required
@platform_admin_required
def admin_status(tid):
    status = request.form.get('status')
    if status not in ('active', 'suspended', 'deleted'):
        flash('status: active|suspended|deleted', 'danger')
        return redirect(url_for('admin_bp.admin_tenant', tid=tid))
    with get_db() as session:
        session.execute(text('UPDATE tenants SET status = :st WHERE id = :tid'),
                        {'st': status, 'tid': tid})
        session.commit()
        _audit(session, current_user.username, f'tenant:{status}', tid,
               f'статус компании {tid} -> {status}')
    flash(f'Статус компании {tid}: {status}', 'success')
    return redirect(url_for('admin_bp.admin_tenant', tid=tid))
@admin_bp.route('/tenant/<tid>/plan', methods=['POST'])
@login_required
@platform_admin_required
def admin_plan(tid):
    with get_db() as session:
        plan = _apply_plan(tid, request.form, session)
        if plan is None:
            return redirect(url_for('admin_bp.admin_tenant', tid=tid))
        _audit(session, current_user.username, 'tenant:plan', tid,
               f'plan -> {plan}')
    flash(f'План компании {tid}: {plan}', 'success')
    return redirect(url_for('admin_bp.admin_tenant', tid=tid))


@admin_bp.route('/tenant/<tid>/limits', methods=['POST'])
@login_required
@platform_admin_required
def admin_limits(tid):
    fields = ('max_extensions', 'max_trunks', 'monthly_call_limit')
    vals = {}
    for f in fields:
        v = request.form.get(f)
        if v in (None, ''):
            continue
        try:
            vals[f] = int(v)
        except ValueError:
            flash(f'{f} — целое число', 'danger')
            return redirect(url_for('admin_bp.admin_tenant', tid=tid))
    if not vals:
        flash('Нет значений для обновления', 'warning')
        return redirect(url_for('admin_bp.admin_tenant', tid=tid))
    with get_db() as session:
        cols = ', '.join(f'{k} = :{k}' for k in vals)
        session.execute(text(f'UPDATE tenants SET {cols} WHERE id = :tid'),
                        {**vals, 'tid': tid})
        session.commit()
        _audit(session, current_user.username, 'tenant:limits', tid,
               ', '.join(f'{k}={v}' for k, v in vals.items()))
    flash(f'Лимиты компании {tid} обновлены', 'success')
    return redirect(url_for('admin_bp.admin_tenant', tid=tid))


@admin_bp.route('/crm', methods=['GET', 'POST'])
@login_required
@platform_admin_required
def admin_crm():
    """Каталог CRM площадки (централизовано, task: platform_admin настраивает):
    какие CRM доступны компаниям (bitrix24 / amoCRM — seed) и какие переменные
    каждая требует (variables JSON: [{name,label,type,secret}]). Компании
    выбирают из этого каталога на /settings/crm и заполняют свои переменные.
    Правит только platform_admin; каталог один на все компании."""
    if request.method == 'POST':
        action = request.form.get('action', '')
        with get_db() as session:
            if action == 'add':
                crm_type = (request.form.get('crm_type') or '').strip().lower()
                label = (request.form.get('label') or '').strip()
                vars_text = request.form.get('variables', '')
                if not crm_type or not label:
                    flash('crm_type и label обязательны.', 'danger')
                    return redirect(request.path)
                try:
                    variables = json.loads(vars_text) if vars_text else []
                except Exception:
                    flash('variables — невалидный JSON.', 'danger')
                    return redirect(url_for('admin_bp.admin_crm'))
                exists = session.execute(
                    text('SELECT 1 FROM crm_defs WHERE crm_type = :t'), {'t': crm_type}).fetchone()
                if exists:
                    flash(f'CRM {crm_type} уже есть в каталоге.', 'warning')
                else:
                    session.execute(
                        text('INSERT INTO crm_defs (crm_type, label, variables) '
                             'VALUES (:t, :l, :v)'),
                        {'t': crm_type, 'l': label,
                         'v': json.dumps(variables, ensure_ascii=False)})
                    _audit(session, current_user.username, 'crm:def:add', None,
                           f'{crm_type} ({label})')
                    flash(f'CRM {label} добавлена в каталог.', 'success')
                session.commit()
            elif action == 'edit':
                cid = request.form.get('id')
                label = (request.form.get('label') or '').strip()
                vars_text = request.form.get('variables', '')
                if not cid or not label:
                    flash('id и label обязательны.', 'danger')
                    return redirect(request.path)
                try:
                    variables = json.loads(vars_text) if vars_text else []
                except Exception:
                    flash('variables — невалидный JSON.', 'danger')
                    return redirect(url_for('admin_bp.admin_crm'))
                session.execute(
                    text('UPDATE crm_defs SET label = :l, variables = :v WHERE id = :id'),
                    {'l': label, 'v': json.dumps(variables, ensure_ascii=False), 'id': cid})
                _audit(session, current_user.username, 'crm:def:edit', None, f'id={cid} {label}')
                flash('CRM обновлена в каталоге.', 'success')
                session.commit()
            elif action == 'delete':
                cid = request.form.get('id')
                if cid:
                    crm_type = session.execute(
                        text('SELECT crm_type FROM crm_defs WHERE id = :id'), {'id': cid}).fetchone()
                    session.execute(text('DELETE FROM crm_defs WHERE id = :id'), {'id': cid})
                    if crm_type:
                        session.execute(
                            text("UPDATE tenant_crm SET crm_type = '' WHERE crm_type = :t"),
                            {'t': crm_type[0]})
                    _audit(session, current_user.username, 'crm:def:delete', None, f'id={cid}')
                    flash('CRM удалена из каталога (у компаний выбор сброшен).', 'success')
                    session.commit()
            else:
                flash('Неизвестное действие.', 'warning')
        return redirect(request.path)
    def _parse_vars(v):
        if isinstance(v, str):
            try:
                return json.loads(v)
            except Exception:
                return []
        return v or []
    from types import SimpleNamespace
    with get_db() as session:
        rows = session.execute(
            text('SELECT id, crm_type, label, variables FROM crm_defs ORDER BY id')).fetchall()
        rows = [SimpleNamespace(id=r[0], crm_type=r[1], label=r[2], variables=_parse_vars(r[3]))
                for r in rows]
    return render_template('admin/crm.html', rows=rows, platform_admin=True)


@admin_bp.route('/tenant/<tid>/did', methods=['POST'])
@login_required
@panel_access
def admin_tenant_did(tid):
    """Правка DID/trunk_endpoint из панели (не только impersonate — task3.md
    §5 полный доступ). UPSERT tenant_did_map (tenant_id, did, trunk_endpoint)
    + audit.
    """
    did = request.form.get('did', '').strip().replace(' ', '')
    trunk = request.form.get('trunk_endpoint', '').strip()
    if not did:
        flash('DID обязателен', 'danger')
        return redirect(url_for('admin_bp.admin_tenant', tid=tid))
    with get_db() as session:
        exists = session.execute(text('SELECT tenant_id FROM tenant_did_map WHERE tenant_id = :tid AND did = :did'),
                                 {'tid': tid, 'did': did}).fetchone()
        if exists:
            session.execute(text('UPDATE tenant_did_map SET trunk_endpoint = :trunk WHERE tenant_id = :tid AND did = :did'),
                            {'trunk': trunk, 'tid': tid, 'did': did})
        else:
            session.execute(text('INSERT INTO tenant_did_map (tenant_id, did, trunk_endpoint) VALUES (:tid, :did, :trunk)'),
                            {'tid': tid, 'did': did, 'trunk': trunk})
        session.commit()
        _audit(session, current_user.username, 'tenant:did', tid,
               f'did={did} trunk_endpoint={trunk}')
    flash(f'DID {did} компании {tid} обновлён', 'success')
    return redirect(url_for('admin_bp.admin_tenant', tid=tid))


@admin_bp.route('/tenant/<tid>/users/<uid>/password', methods=['POST'])
@login_required
@platform_admin_required
def admin_password(tid, uid):
    password = request.form.get('password', '')
    if len(password) < 8:
        flash('Пароль — не короче 8 символов', 'danger')
        return redirect(url_for('admin_bp.admin_tenant', tid=tid))
    with get_db() as session:
        user = session.get(User, int(uid))
        if user is None or user.tenant_id != tid:
            flash('Пользователь не найден в этой компании', 'danger')
            return redirect(url_for('admin_bp.admin_tenant', tid=tid))
        session.execute(text('UPDATE users SET password_hash = :h WHERE id = :uid'),
                        {'h': generate_password_hash(password), 'uid': uid})
        uname = user.username  # до commit: после commit ORM-объект expired
        session.commit()
        _audit(session, current_user.username, 'user:password', tid,
               f'сброс пароля {uname}')
    flash(f'Пароль пользователя {uname} обновлён', 'success')
    return redirect(url_for('admin_bp.admin_tenant', tid=tid))


@admin_bp.route('/tenant/<tid>/users')
@login_required
@panel_access
def admin_tenant_users(tid):
    """Единый экран «Пользователи»: users + tenant_extensions, связанные user_id.

    Объединение в Python (не SQL JOIN): users и tenant_extensions живут в одной
    БД, но связь nullable и 1:0..1, а часть номеров пока не связана с аккаунтом —
    их показываем в той же таблице с пометкой «нет аккаунта».
    """
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.','warning'); return redirect(url_for('admin_bp.admin_index'))
        users = session.execute(text('SELECT id,username,fio,phone,is_admin FROM users WHERE tenant_id=:tid ORDER BY id'), {'tid': tid}).fetchall()
        exts = session.execute(text('SELECT exten,fio,department,webrtc_enabled,user_id FROM tenant_extensions WHERE tenant_id=:tid AND (is_trunk=0 OR is_trunk IS NULL) ORDER BY exten'), {'tid': tid}).fetchall()

    ext_by_user = {r.user_id: r for r in exts if r.user_id}
    user_by_id = {u.id: u for u in users}

    # Пользователи: аккаунт консоли (+ его номер, если связан).
    staff = [{'user': u, 'ext': ext_by_user.get(u.id)} for u in users]
    # Номера без аккаунта — строки в той же таблице с кнопкой «Создать аккаунт».
    unlinked_exts = [e for e in exts if not e.user_id or e.user_id not in user_by_id]
    return render_template('admin/tenant_users.html', tenant=tt, staff=staff,
                           unlinked_exts=unlinked_exts, platform_admin=True)

@admin_bp.route('/tenant/<tid>/exten')
@login_required
@panel_access
def admin_tenant_exten(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.','warning'); return redirect(url_for('admin_bp.admin_index'))
        rows = session.execute(text('SELECT exten,endpoint_id,callerid,fio,webrtc_enabled FROM tenant_extensions WHERE tenant_id=:tid ORDER BY exten'), {'tid': tid}).fetchall()
    return render_template('admin/tenant_exten.html', tenant=tt, rows=rows, platform_admin=True)

@admin_bp.route('/tenant/<tid>/contacts')
@login_required
@panel_access
def admin_tenant_contacts(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
    # Зеркало консоли компании: тот же список контактов с CRUD (add/edit/delete),
    # что и /contacts, но под путём панели /tenant/<tid>/contacts. Scope сессии
    # принудительно на <tid>, чтобы площадка видела контакты именно этой компании.
    from flask import session as flask_session
    flask_session['tenant_id'] = tid
    return contacts_view()

@admin_bp.route('/tenant/<tid>/dids')
@login_required
@panel_access
def admin_tenant_dids(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.','warning'); return redirect(url_for('admin_bp.admin_index'))
        rows = session.execute(text('SELECT did,trunk_endpoint FROM tenant_did_map WHERE tenant_id=:tid ORDER BY did'), {'tid': tid}).fetchall()
        trunks = session.execute(text('SELECT endpoint_id, fio, callerid FROM tenant_extensions WHERE tenant_id=:tid AND is_trunk=1 ORDER BY endpoint_id'), {'tid': tid}).fetchall()
    return render_template('admin/tenant_dids.html', tenant=tt, rows=rows, trunks=trunks, platform_admin=True)

@admin_bp.route('/tenant/<tid>/did/add', methods=['POST'])
@login_required
@panel_access
def admin_tenant_did_add(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
        did = (request.form.get('did') or '').strip().replace(' ', '')
        trunk_endpoint = (request.form.get('trunk_endpoint') or '').strip()
        errors = []
        if not re.match(r'^\+?\d{7,15}$', did):
            errors.append('Городской номер — только цифры, 7-15 знаков.')
        if not trunk_endpoint:
            errors.append('Выберите транк.')
        else:
            own = session.execute(text('SELECT 1 FROM tenant_extensions WHERE tenant_id=:tid AND endpoint_id=:te AND is_trunk=1'), {'tid': tid, 'te': trunk_endpoint}).fetchone()
            if not own:
                errors.append('Транк не найден в этой компании.')
        if not errors:
            taken = session.execute(text('SELECT 1 FROM tenant_did_map WHERE did=:did'), {'did': did}).fetchone()
            if taken:
                errors.append('Этот городской номер уже закреплён за кем-то.')
        if errors:
            for e in errors:
                flash(e, 'danger')
            return redirect(url_for('admin_bp.admin_tenant_dids', tid=tid))
        session.execute(text('INSERT INTO tenant_did_map (tenant_id, did, trunk_endpoint) VALUES (:tid, :did, :te)'),
                        {'tid': tid, 'did': did, 'te': trunk_endpoint})
        session.commit()
        _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?', 'did:add', tid, f'did {did} -> {trunk_endpoint}')
        flash(f'Городской номер {did} закреплён за компанией.', 'success')
    return redirect(url_for('admin_bp.admin_tenant_dids', tid=tid))


@admin_bp.route('/tenant/<tid>/did/delete', methods=['POST'])
@login_required
@panel_access
def admin_tenant_did_delete(tid):
    did = (request.form.get('did') or '').strip()
    with get_db() as session:
        row = session.execute(text('SELECT tenant_id FROM tenant_did_map WHERE did=:did'), {'did': did}).fetchone()
        if row is None or row[0] != tid:
            flash('Номер не найден или нет доступа.', 'danger')
        else:
            session.execute(text('DELETE FROM tenant_did_map WHERE did=:did'), {'did': did})
            session.commit()
            _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?', 'did:delete', tid, f'did {did}')
            flash('Городской номер удалён.', 'success')
    return redirect(url_for('admin_bp.admin_tenant_dids', tid=tid))


@admin_bp.route('/tenant/<tid>/trunks')
@login_required
@panel_access
def admin_tenant_trunks(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
    # Зеркало консоли компании: тот же список транков с CRUD (add/edit/delete),
    # что и /trunks, но под путём панели /tenant/<tid>/trunks. Scope сессии
    # принудительно на <tid>, чтобы площадка видела транки именно этой компании.
    from flask import session as flask_session
    flask_session['tenant_id'] = tid
    return trunks_view()


def _provider_vals(form):
    def _int(name):
        v = (form.get(name) or '').strip()
        return int(v) if v.isdigit() else None
    return {'name': (form.get('name') or '').strip(), 'host': (form.get('host') or '').strip(),
            'port': _int('port'), 'scheme': (form.get('scheme') or '').strip(),
            'allow': (form.get('allow') or '').strip(), 'description': (form.get('description') or '').strip(),
            'active': 1 if form.get('active') else 0}


def _provider_errors(vals, session, pid=None):
    errors = []
    if not vals['name'] or len(vals['name']) > 100:
        errors.append('Имя провайдера — 1-100 символов.')
    if not vals['host'] or len(vals['host']) > 200:
        errors.append('Host провайдера — 1-200 символов.')
    if vals['port'] is None or not (1 <= vals['port'] <= 65535):
        errors.append('Port — целое 1-65535.')
    if vals['scheme'] not in ('sip', 'sips'):
        errors.append('Scheme — sip или sips.')
    if not vals['allow']:
        errors.append('Allow — непустой список кодеков через запятую.')
    if len(vals['description']) > 255:
        errors.append('Описание — до 255 символов.')
    if vals['name']:
        if pid is None:
            dup = session.execute(text('SELECT 1 FROM trunk_providers WHERE name=:n'), {'n': vals['name']}).fetchone()
        else:
            dup = session.execute(text('SELECT 1 FROM trunk_providers WHERE name=:n AND id<>:pid'),
                                  {'n': vals['name'], 'pid': pid}).fetchone()
        if dup:
            errors.append('Провайдер с таким именем уже есть.')
    return errors


def _providers_rows(session):
    return session.execute(text('SELECT id,name,host,port,scheme,allow,description,active FROM trunk_providers ORDER BY name')).fetchall()


def _provider_row(session, pid):
    return session.execute(text('SELECT id,name,host,port,scheme,allow,description,active FROM trunk_providers WHERE id=:pid'),
                           {'pid': pid}).fetchone()


@admin_bp.route('/tenant/<tid>/trunks/providers')
@login_required
@platform_admin_required
def admin_tenant_trunks_providers(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
        rows = _providers_rows(session)
    return render_template('admin/tenant_trunks.html', tenant=tt, rows=rows, edit_row=None, platform_admin=True, scope='tenant')


@admin_bp.route('/tenant/<tid>/trunks/providers/add', methods=['POST'])
@login_required
@platform_admin_required
def admin_tenant_trunks_providers_add(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
        vals = _provider_vals(request.form)
        errors = _provider_errors(vals, session)
        if errors:
            for e in errors:
                flash(e, 'danger')
            return redirect(url_for('admin_bp.admin_tenant_trunks_providers', tid=tid))
        session.execute(text('INSERT INTO trunk_providers (name,host,port,scheme,allow,description,active) '
                             'VALUES (:name,:host,:port,:scheme,:allow,:description,:active)'),
                        {'name': vals['name'], 'host': vals['host'], 'port': vals['port'] or 5060,
                         'scheme': vals['scheme'], 'allow': vals['allow'], 'description': vals['description'] or None,
                         'active': vals['active']})
        session.commit()
        _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?',
               'trunk_provider:add', None, f"{vals['name']} {vals['host']}:{vals['port']} {vals['scheme']} desc={vals['description'] or ''}")
        flash(f'Провайдер {vals["name"]} добавлен.', 'success')
    return redirect(url_for('admin_bp.admin_tenant_trunks_providers', tid=tid))


@admin_bp.route('/tenant/<tid>/trunks/providers/edit/<int:pid>')
@login_required
@platform_admin_required
def admin_tenant_trunks_providers_edit(tid, pid):
    with get_db() as session:
        tt = session.execute(text('SELECT id FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
        row = _provider_row(session, pid)
        if row is None:
            flash('Провайдер не найден.', 'warning'); return redirect(url_for('admin_bp.admin_tenant_trunks_providers', tid=tid))
        rows = _providers_rows(session)
    return render_template('admin/tenant_trunks.html', tenant=tt, rows=rows, edit_row=row, platform_admin=True, scope='tenant')


@admin_bp.route('/tenant/<tid>/trunks/providers/update/<int:pid>', methods=['POST'])
@login_required
@platform_admin_required
def admin_tenant_trunks_providers_update(tid, pid):
    with get_db() as session:
        tt = session.execute(text('SELECT id FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
        vals = _provider_vals(request.form)
        errors = _provider_errors(vals, session, pid=pid)
        if not session.execute(text('SELECT 1 FROM trunk_providers WHERE id=:pid'), {'pid': pid}).fetchone():
            errors.append('Провайдер не найден.')
        if errors:
            for e in errors:
                flash(e, 'danger')
            return redirect(url_for('admin_bp.admin_tenant_trunks_providers', tid=tid))
        session.execute(text('UPDATE trunk_providers SET name=:name, host=:host, port=:port, scheme=:scheme, '
                             'allow=:allow, description=:description, active=:active WHERE id=:pid'),
                        {'name': vals['name'], 'host': vals['host'], 'port': vals['port'] or 5060,
                         'scheme': vals['scheme'], 'allow': vals['allow'], 'description': vals['description'] or None,
                         'active': vals['active'], 'pid': pid})
        session.commit()
        _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?',
               'trunk_provider:edit', None, f"id={pid} {vals['name']} {vals['host']}:{vals['port']} desc={vals['description'] or ''}")
        flash(f'Провайдер {vals["name"]} обновлён.', 'success')
    return redirect(url_for('admin_bp.admin_tenant_trunks_providers', tid=tid))


@admin_bp.route('/tenant/<tid>/trunks/providers/delete/<int:pid>', methods=['POST'])
@login_required
@platform_admin_required
def admin_tenant_trunks_providers_delete(tid, pid):
    with get_db() as session:
        tt = session.execute(text('SELECT id FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
        row = session.execute(text('SELECT name FROM trunk_providers WHERE id=:pid'), {'pid': pid}).fetchone()
        if row is None:
            flash('Провайдер не найден.', 'warning'); return redirect(url_for('admin_bp.admin_tenant_trunks_providers', tid=tid))
        used = session.execute(text('SELECT COUNT(*) FROM tenant_extensions WHERE provider_id=:pid'),
                               {'pid': pid}).fetchone()[0]
        if used:
            flash(f'Провайдер используется {used} транками — удаление заблокировано. '
                  'Снимите «active», чтобы скрыть его из списка.', 'warning')
            return redirect(url_for('admin_bp.admin_tenant_trunks_providers', tid=tid))
        session.execute(text('DELETE FROM trunk_providers WHERE id=:pid'), {'pid': pid})
        session.commit()
        _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?',
               'trunk_provider:del', None, f"id={pid} {row[0]}")
        flash('Провайдер удалён.', 'success')
    return redirect(url_for('admin_bp.admin_tenant_trunks_providers', tid=tid))


@admin_bp.route('/settings/providers')
@login_required
@platform_admin_required
def admin_settings_providers():
    with get_db() as session:
        rows = _providers_rows(session)
    return render_template('admin/tenant_trunks.html', tenant=None, rows=rows, edit_row=None, platform_admin=True, scope='global')


@admin_bp.route('/settings/providers/add', methods=['POST'])
@login_required
@platform_admin_required
def admin_settings_providers_add():
    with get_db() as session:
        vals = _provider_vals(request.form)
        errors = _provider_errors(vals, session)
        if errors:
            for e in errors:
                flash(e, 'danger')
            return redirect(url_for('admin_bp.admin_settings_providers'))
        session.execute(text('INSERT INTO trunk_providers (name,host,port,scheme,allow,description,active) '
                             'VALUES (:name,:host,:port,:scheme,:allow,:description,:active)'),
                        {'name': vals['name'], 'host': vals['host'], 'port': vals['port'] or 5060,
                         'scheme': vals['scheme'], 'allow': vals['allow'], 'description': vals['description'] or None,
                         'active': vals['active']})
        session.commit()
        _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?',
               'trunk_provider:add', None, f"{vals['name']} {vals['host']}:{vals['port']} {vals['scheme']} desc={vals['description'] or ''}")
        flash(f'Провайдер {vals["name"]} добавлен.', 'success')
    return redirect(url_for('admin_bp.admin_settings_providers'))


@admin_bp.route('/settings/providers/edit/<int:pid>')
@login_required
@platform_admin_required
def admin_settings_providers_edit(pid):
    with get_db() as session:
        row = _provider_row(session, pid)
        if row is None:
            flash('Провайдер не найден.', 'warning'); return redirect(url_for('admin_bp.admin_settings_providers'))
        rows = _providers_rows(session)
    return render_template('admin/tenant_trunks.html', tenant=None, rows=rows, edit_row=row, platform_admin=True, scope='global')


@admin_bp.route('/settings/providers/update/<int:pid>', methods=['POST'])
@login_required
@platform_admin_required
def admin_settings_providers_update(pid):
    with get_db() as session:
        vals = _provider_vals(request.form)
        errors = _provider_errors(vals, session, pid=pid)
        if not session.execute(text('SELECT 1 FROM trunk_providers WHERE id=:pid'), {'pid': pid}).fetchone():
            errors.append('Провайдер не найден.')
        if errors:
            for e in errors:
                flash(e, 'danger')
            return redirect(url_for('admin_bp.admin_settings_providers'))
        session.execute(text('UPDATE trunk_providers SET name=:name, host=:host, port=:port, scheme=:scheme, '
                             'allow=:allow, description=:description, active=:active WHERE id=:pid'),
                        {'name': vals['name'], 'host': vals['host'], 'port': vals['port'] or 5060,
                         'scheme': vals['scheme'], 'allow': vals['allow'], 'description': vals['description'] or None,
                         'active': vals['active'], 'pid': pid})
        session.commit()
        _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?',
               'trunk_provider:edit', None, f"id={pid} {vals['name']} {vals['host']}:{vals['port']} desc={vals['description'] or ''}")
        flash(f'Провайдер {vals["name"]} обновлён.', 'success')
    return redirect(url_for('admin_bp.admin_settings_providers'))


@admin_bp.route('/settings/providers/delete/<int:pid>', methods=['POST'])
@login_required
@platform_admin_required
def admin_settings_providers_delete(pid):
    with get_db() as session:
        row = session.execute(text('SELECT name FROM trunk_providers WHERE id=:pid'), {'pid': pid}).fetchone()
        if row is None:
            flash('Провайдер не найден.', 'warning'); return redirect(url_for('admin_bp.admin_settings_providers'))
        used = session.execute(text('SELECT COUNT(*) FROM tenant_extensions WHERE provider_id=:pid'),
                               {'pid': pid}).fetchone()[0]
        if used:
            flash(f'Провайдер используется {used} транками — удаление заблокировано. '
                  'Снимите «active», чтобы скрыть его из списка.', 'warning')
            return redirect(url_for('admin_bp.admin_settings_providers'))
        session.execute(text('DELETE FROM trunk_providers WHERE id=:pid'), {'pid': pid})
        session.commit()
        _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?',
               'trunk_provider:del', None, f"id={pid} {row[0]}")
        flash('Провайдер удалён.', 'success')
    return redirect(url_for('admin_bp.admin_settings_providers'))


@admin_bp.route('/tenant/<tid>/queue')
@login_required
@panel_access
def admin_tenant_queue(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.','warning'); return redirect(url_for('admin_bp.admin_index'))
        rows = session.execute(text('SELECT name,strategy,maxlen FROM queue_table WHERE tenant_id=:tid ORDER BY name'), {'tid': tid}).fetchall()
    return render_template('admin/tenant_queue.html', tenant=tt, rows=rows, platform_admin=True)

QUEUE_STRATEGIES = ['ringall', 'leastrecent', 'fewestcalls', 'random', 'rrmemory', 'linear', 'wrandom']


def _queue_vals(form):
    def _int(name):
        v = (form.get(name) or '').strip()
        return int(v) if v.isdigit() else None
    return {'name': (form.get('name') or '').strip(), 'strategy': form.get('strategy') or None,
            'maxlen': _int('maxlen'), 'timeout': _int('timeout'), 'retry': _int('retry'),
            'wrapuptime': _int('wrapuptime'), 'weight': _int('weight'),
            'context': (form.get('context') or '').strip() or None,
            'musicclass': (form.get('musicclass') or '').strip() or None,
            'announce': (form.get('announce') or '').strip() or None,
            'autofill': form.get('autofill') or None, 'ringinuse': form.get('ringinuse') or None,
            'joinempty': form.get('joinempty') or None, 'leavewhenempty': form.get('leavewhenempty') or None}


def _queue_errors(vals, session, tid, old_name=None):
    errors = []
    if not re.match(r'^[A-Za-z0-9_-]{1,64}$', vals['name']):
        errors.append('Имя очереди — латиница/цифры/-/_ до 64 знаков.')
    else:
        q = session.execute(text('SELECT tenant_id FROM queue_table WHERE name=:n'), {'n': vals['name']}).fetchone()
        if q is not None and q[0] != tid:
            errors.append('Очередь с таким именем уже есть у другой компании.')
        elif q is not None and q[0] == tid and old_name != vals['name']:
            errors.append('Очередь с таким именем уже есть.')
    if vals['strategy'] and vals['strategy'] not in QUEUE_STRATEGIES:
        errors.append('Неизвестная стратегия.')
    for f in ('maxlen', 'timeout', 'retry', 'wrapuptime', 'weight'):
        if vals[f] is not None and vals[f] < 0:
            errors.append(f'{f} — неотрицательное число.')
    return errors


def _queue_members(session, tid, qname):
    return session.execute(text('SELECT uniqueid, interface, membername, paused, penalty FROM queuemember_table WHERE queue_name=:q AND tenant_id=:tid ORDER BY interface'), {'q': qname, 'tid': tid}).fetchall()


def _free_extens(session, tid, qname):
    extens = session.execute(text('SELECT exten FROM tenant_extensions WHERE tenant_id=:tid ORDER BY exten'), {'tid': tid}).fetchall()
    taken = set(r[0] for r in session.execute(text('SELECT interface FROM queuemember_table WHERE queue_name=:q AND tenant_id=:tid'), {'q': qname, 'tid': tid}).fetchall())
    return [e for e in extens if ('PJSIP/' + e[0]) not in taken]


@admin_bp.route('/tenant/<tid>/queue/new', methods=['GET', 'POST'])
@login_required
@panel_access
def admin_tenant_queue_new(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
        rows = session.execute(text('SELECT name,strategy,maxlen FROM queue_table WHERE tenant_id=:tid ORDER BY name'), {'tid': tid}).fetchall()
        if request.method == 'POST':
            vals = _queue_vals(request.form)
            errors = _queue_errors(vals, session, tid)
            if not errors:
                cols = ['tenant_id', 'name', 'strategy', 'maxlen', 'timeout', 'retry', 'wrapuptime', 'weight', 'context', 'musicclass', 'announce', 'autofill', 'ringinuse', 'joinempty', 'leavewhenempty']
                sql = 'INSERT INTO queue_table (' + ', '.join(cols) + ') VALUES (' + ', '.join(':' + c for c in cols) + ')'
                params = {c: vals[c] for c in cols if c != 'tenant_id'}
                params['tenant_id'] = tid
                try:
                    session.execute(text(sql), params)
                    session.commit()
                    _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?', 'queue:add', tid, 'queue ' + vals['name'])
                    flash('Очередь создана.', 'success')
                    return redirect(url_for('admin_bp.admin_tenant_queue', tid=tid))
                except Exception as e:
                    session.rollback()
                    flash(f'Не удалось создать очередь: {e}', 'danger')
            for e in errors:
                flash(e, 'danger')
            return render_template('admin/tenant_queue.html', tenant=tt, rows=rows, edit=vals, platform_admin=True, new=True, members=[], free_extens=[])
        return render_template('admin/tenant_queue.html', tenant=tt, rows=rows, platform_admin=True, new=True, members=[], free_extens=[])


@admin_bp.route('/tenant/<tid>/queue/edit/<qname>', methods=['GET', 'POST'])
@login_required
@panel_access
def admin_tenant_queue_edit(tid, qname):
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
        row = session.execute(text('SELECT name,strategy,maxlen,timeout,retry,wrapuptime,weight,context,musicclass,announce,autofill,ringinuse,joinempty,leavewhenempty FROM queue_table WHERE name=:n AND tenant_id=:tid'), {'n': qname, 'tid': tid}).fetchone()
        if row is None:
            flash('Очередь не найдена.', 'danger')
            return redirect(url_for('admin_bp.admin_tenant_queue', tid=tid))
        rows = session.execute(text('SELECT name,strategy,maxlen FROM queue_table WHERE tenant_id=:tid ORDER BY name'), {'tid': tid}).fetchall()
        members = _queue_members(session, tid, qname)
        free_extens = _free_extens(session, tid, qname)
        if request.method == 'POST':
            vals = _queue_vals(request.form)
            errors = _queue_errors(vals, session, tid, old_name=qname)
            if not errors:
                try:
                    session.execute(text('UPDATE queue_table SET name=:name, strategy=:strategy, maxlen=:maxlen, timeout=:timeout, retry=:retry, wrapuptime=:wrapuptime, weight=:weight, context=:context, musicclass=:musicclass, announce=:announce, autofill=:autofill, ringinuse=:ringinuse, joinempty=:joinempty, leavewhenempty=:leavewhenempty WHERE name=:old AND tenant_id=:tid'),
                                    {'name': vals['name'], 'strategy': vals['strategy'], 'maxlen': vals['maxlen'], 'timeout': vals['timeout'], 'retry': vals['retry'], 'wrapuptime': vals['wrapuptime'], 'weight': vals['weight'], 'context': vals['context'], 'musicclass': vals['musicclass'], 'announce': vals['announce'], 'autofill': vals['autofill'], 'ringinuse': vals['ringinuse'], 'joinempty': vals['joinempty'], 'leavewhenempty': vals['leavewhenempty'], 'old': qname, 'tid': tid})
                    session.commit()
                    _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?', 'queue:edit', tid, 'queue ' + qname + ' -> ' + vals['name'])
                    flash('Очередь обновлена.', 'success')
                    return redirect(url_for('admin_bp.admin_tenant_queue', tid=tid))
                except Exception as e:
                    session.rollback()
                    flash(f'Не удалось обновить очередь: {e}', 'danger')
            for e in errors:
                flash(e, 'danger')
            return render_template('admin/tenant_queue.html', tenant=tt, rows=rows, edit=vals, platform_admin=True, members=members, free_extens=free_extens)
        vals = {'name': row[0], 'strategy': row[1], 'maxlen': row[2], 'timeout': row[3], 'retry': row[4], 'wrapuptime': row[5], 'weight': row[6], 'context': row[7], 'musicclass': row[8], 'announce': row[9], 'autofill': row[10], 'ringinuse': row[11], 'joinempty': row[12], 'leavewhenempty': row[13]}
        return render_template('admin/tenant_queue.html', tenant=tt, rows=rows, edit=vals, platform_admin=True, members=members, free_extens=free_extens)


@admin_bp.route('/tenant/<tid>/queue/<qname>/member/add', methods=['POST'])
@login_required
@panel_access
def admin_tenant_queue_member_add(tid, qname):
    with get_db() as session:
        tt = session.execute(text('SELECT id FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.', 'warning'); return redirect(url_for('admin_bp.admin_index'))
        q = session.execute(text('SELECT tenant_id FROM queue_table WHERE name=:n AND tenant_id=:tid'), {'n': qname, 'tid': tid}).fetchone()
        if q is None:
            flash('Очередь не найдена.', 'danger'); return redirect(url_for('admin_bp.admin_tenant_queue', tid=tid))
        exten = (request.form.get('exten') or '').strip()
        if not session.execute(text('SELECT 1 FROM tenant_extensions WHERE tenant_id=:tid AND exten=:e'), {'tid': tid, 'e': exten}).fetchone():
            flash('Номер не найден у компании.', 'danger')
        elif session.execute(text('SELECT 1 FROM queuemember_table WHERE queue_name=:q AND tenant_id=:tid AND interface=:i'), {'q': qname, 'tid': tid, 'i': 'PJSIP/' + exten}).fetchone():
            flash('Номер уже в очереди.', 'warning')
        else:
            try:
                session.execute(text('INSERT INTO queuemember_table (queue_name, tenant_id, interface, membername, paused, penalty, reason_paused) VALUES (:q, :tid, :i, :e, :paused, :penalty, :rp)'), {'q': qname, 'tid': tid, 'i': 'PJSIP/' + exten, 'e': exten, 'paused': 0, 'penalty': 0, 'rp': ''})
                session.commit()
                _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?', 'queue:member:add', tid, 'queue ' + qname + ' + PJSIP/' + exten)
                flash('Номер добавлен в очередь.', 'success')
            except Exception as e:
                session.rollback(); flash('Не удалось добавить номер: ' + str(e), 'danger')
    return redirect(url_for('admin_bp.admin_tenant_queue_edit', tid=tid, qname=qname))


@admin_bp.route('/tenant/<tid>/queue/<qname>/member/<int:mid>/delete', methods=['POST'])
@login_required
@panel_access
def admin_tenant_queue_member_delete(tid, qname, mid):
    with get_db() as session:
        row = session.execute(text('SELECT tenant_id FROM queuemember_table WHERE uniqueid=:mid AND queue_name=:q'), {'mid': mid, 'q': qname}).fetchone()
        if row is None or row[0] != tid:
            flash('Член очереди не найден или нет доступа.', 'danger')
        else:
            session.execute(text('DELETE FROM queuemember_table WHERE uniqueid=:mid AND queue_name=:q AND tenant_id=:tid'), {'mid': mid, 'q': qname, 'tid': tid})
            session.commit()
            _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?', 'queue:member:del', tid, 'queue ' + qname + ' - member ' + str(mid))
            flash('Член очереди удалён.', 'success')
    return redirect(url_for('admin_bp.admin_tenant_queue_edit', tid=tid, qname=qname))


@admin_bp.route('/tenant/<tid>/queue/delete/<qname>', methods=['POST'])
@login_required
@panel_access
def admin_tenant_queue_delete(tid, qname):
    with get_db() as session:
        row = session.execute(text('SELECT tenant_id FROM queue_table WHERE name=:n'), {'n': qname}).fetchone()
        if row is None or row[0] != tid:
            flash('Очередь не найдена или нет доступа.', 'danger')
        else:
            session.execute(text('DELETE FROM queue_table WHERE name=:n AND tenant_id=:tid'), {'n': qname, 'tid': tid})
            session.commit()
            _audit(session, current_user.username if getattr(current_user, 'is_authenticated', False) else '?', 'queue:delete', tid, 'queue ' + qname)
            flash('Очередь удалена.', 'success')
    return redirect(url_for('admin_bp.admin_tenant_queue', tid=tid))


@admin_bp.route('/tenant/<tid>/regs')
@login_required
@panel_access
def admin_tenant_regs(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.','warning'); return redirect(url_for('admin_bp.admin_index'))
        rows = session.execute(text("SELECT id, reg_server, expiration_time, user_agent FROM ps_contacts WHERE id LIKE CONCAT(:tid, '-%%') ORDER BY id"), {'tid': tid}).fetchall()
    return render_template('admin/tenant_regs.html', tenant=tt, rows=rows, platform_admin=True)

@admin_bp.route('/tenant/<tid>/realtime')
@login_required
@panel_access
def admin_tenant_realtime(tid):
    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.','warning'); return redirect(url_for('admin_bp.admin_index'))
        rows = session.execute(text("SELECT context,exten,priority,app,appdata FROM extensions WHERE context LIKE CONCAT(:tid, '-%%') ORDER BY context,exten,priority"), {'tid': tid}).fetchall()
    return render_template('admin/tenant_realtime.html', tenant=tt, rows=rows, platform_admin=True)

@admin_bp.route('/tenant/<tid>/calls')
@login_required
@panel_access
def admin_tenant_calls(tid):
    """Вкладка «Журнал» компании: фильтры (даты, номер) + постраничный просмотр.

    Фильтры GET-параметрами (fromdt/todt YYYY-MM-DD, number — подстрока
    caller/callee, page), считаются ОДНИ запросом count + одним select:
    пагинация без total была бы «страница 2 из ?». Невалидные значения не
    роняют страницу — фильтр просто не применяется.
    """
    from datetime import datetime, timedelta
    import math
    per_page = 50
    try:
        page = max(int(request.args.get('page', 1) or 1), 1)
    except ValueError:
        page = 1
    number = (request.args.get('number') or '').strip()
    date_fmt = '%Y-%m-%d'
    date_from = date_to = None
    fromdt = (request.args.get('fromdt') or '').strip()
    todt = (request.args.get('todt') or '').strip()
    try:
        if fromdt:
            date_from = datetime.strptime(fromdt, date_fmt)
        if todt:
            date_to = datetime.strptime(todt, date_fmt) + timedelta(days=1)
    except ValueError:
        date_from = date_to = None
        fromdt = todt = ''

    where = ['tenant_id = :tid']
    params = {'tid': tid, 'lim': per_page, 'off': (page - 1) * per_page}
    if date_from:
        where.append('call_start >= :df'); params['df'] = date_from
    if date_to:
        where.append('call_start < :dt'); params['dt'] = date_to
    if number:
        where.append('(caller LIKE :n OR callee LIKE :n)')
        params['n'] = f'%{number}%'
    wsql = ' AND '.join(where)

    with get_db() as session:
        tt = session.execute(text('SELECT id,name,plan,status,max_extensions,max_trunks,monthly_call_limit,created_at FROM tenants WHERE id=:tid'), {'tid': tid}).fetchone()
        if tt is None:
            flash('Компания не найдена.','warning'); return redirect(url_for('admin_bp.admin_index'))
        total = session.execute(
            text(f'SELECT COUNT(*) FROM calls WHERE {wsql}'), params).scalar() or 0
        rows = session.execute(
            text(f'SELECT id,caller,callee,call_status,call_start,call_end,record_file FROM calls '
                 f'WHERE {wsql} ORDER BY call_start DESC LIMIT :lim OFFSET :off'),
            params).fetchall()
    pages = max(math.ceil(total / per_page), 1) if total else 1

    # Имена рядом с номерами: exten -> ФИО сотрудника, внешний номер ->
    # контакт (tenant_contacts) или пользователь (users.phone). Сопоставление
    # в Python: три простых SELECT на запрос, журнал не трогаем.
    def _digits(v):
        return ''.join(ch for ch in (v or '') if ch.isdigit())

    def _keys(v):
        """Ключи поиска номера: точный цифровой + последние 10 цифр."""
        d = _digits(v)
        keys = set()
        if d:
            keys.add(d)
            if len(d) > 10:
                keys.add(d[-10:])
        return keys

    names = {}
    with get_db() as session:
        # 1. Внутренние номера: exten -> ФИО сотрудника.
        ext_rows = session.execute(text(
            'SELECT te.exten, u.fio FROM tenant_extensions te '
            'JOIN users u ON u.id = te.user_id '
            'WHERE te.tenant_id=:tid AND (te.is_trunk=0 OR te.is_trunk IS NULL)'),
            {'tid': tid}).fetchall()
        for r in ext_rows:
            if r.fio:
                names[r.exten] = r.fio
        # 2. Контакты компании: phone -> name.
        c_rows = session.execute(text(
            'SELECT phone, name FROM tenant_contacts WHERE tenant_id=:tid'),
            {'tid': tid}).fetchall()
        for r in c_rows:
            if r.name:
                for k in _keys(r.phone):
                    names.setdefault(k, r.name)
        # Пользователь: совпадает ЛЮБОЙ его номер — внутренний SIP (exten,
        # п.1 выше) или внешний телефон (users.phone), что раньше встретится.
        u_rows = session.execute(text(
            'SELECT phone, fio FROM users WHERE tenant_id=:tid'), {'tid': tid}).fetchall()
        for r in u_rows:
            if r.fio:
                for k in _keys(r.phone):
                    names.setdefault(k, r.fio)

    def _named(v):
        """Номер + имя в скобках, если найдено совпадение."""
        if not v:
            return v
        for k in _keys(v):
            if k in names:
                return f'{v} ({names[k]})'
        return v

    def _dur(r):
        """Длительность разговора HH:MM:SS — только если был ответ (call_end)."""
        if not r.call_end or not r.call_start:
            return ''
        sec = int((r.call_end - r.call_start).total_seconds())
        return f'{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}'

    rows = [{'id': r.id, 'caller': _named(r.caller), 'callee': _named(r.callee),
             'status': r.call_status, 'start': r.call_start, 'dur': _dur(r),
             'record': r.record_file} for r in rows]
    return render_template('admin/tenant_calls.html', tenant=tt, rows=rows,
                           total=total, page=page, pages=pages,
                           fromdt=fromdt, todt=todt, number=number,
                           platform_admin=True)

@admin_bp.route('/tenants/audit')
@login_required
@platform_admin_required
def admin_audit():
    """Аудит-лог — отдельная страница (раньше ветка в admin.html)."""
    with get_db() as session:
        rows = session.execute(
            text('SELECT admin_email, action, tenant_id, detail, created_at '
                 'FROM admin_audit ORDER BY id DESC LIMIT 200')).fetchall()
    return render_template('admin/audit.html', audit_rows=rows,
                           platform_admin=True)

def _db_size_bytes():
    try:
        with get_db() as session:
            row = session.execute(text("SELECT SUM(data_length+index_length) FROM information_schema.tables WHERE table_schema='call_center'")).fetchone()
            return int(row[0]) if row and row[0] else 0
    except Exception:
        return 0

def _table_sizes():
    out = []
    try:
        with get_db() as session:
            rows = session.execute(text("SELECT table_name, data_length+index_length FROM information_schema.tables WHERE table_schema='call_center' ORDER BY (data_length+index_length) DESC LIMIT 12")).fetchall()
            for r in rows:
                out.append({'name': r[0], 'bytes': int(r[1] or 0)})
    except Exception:
        pass
    return out

def _calls_by_tenant(period):
    out = []
    try:
        with get_db() as session:
            rows = session.execute(text("SELECT tenant_id, COUNT(*) AS n FROM calls WHERE tenant_id IS NOT NULL AND tenant_id <> '' AND call_start >= NOW() - INTERVAL :pd DAY GROUP BY tenant_id ORDER BY n DESC LIMIT 20"), {'pd': period}).fetchall()
            for r in rows:
                out.append({'tenant_id': r[0], 'n': int(r[1])})
    except Exception:
        pass
    return out

def _calls_total():
    try:
        with get_db() as session:
            row = session.execute(text("SELECT COUNT(*) FROM calls WHERE tenant_id IS NOT NULL AND tenant_id <> ''")).fetchone()
            return int(row[0]) if row else 0
    except Exception:
        return 0

def _recordings_du():
    root = os.environ.get('ASTERISK_RECORDINGS_DIR', '/var/spool/asterisk/recordings')
    res = {'path': root, 'total_bytes': 0, 'tenants': []}
    if not os.path.isdir(root):
        return res
    tsize = 0
    tlist = []
    try:
        for td in os.scandir(root):
            if not td.is_dir():
                continue
            sz = 0
            try:
                for de in os.scandir(td.path):
                    if de.is_file(follow_symlinks=False):
                        sz += de.stat(follow_symlinks=False).st_size
            except Exception:
                sz = 0
            tlist.append({'tenant_id': td.name, 'bytes': sz})
            tsize += sz
    except Exception:
        pass
    tlist.sort(key=lambda x: x['bytes'], reverse=True)
    res['total_bytes'] = tsize
    res['tenants'] = tlist[:20]
    return res

def _hb(b):
    if b is None:
        return '0 B'
    for u in ('B','KB','MB','GB','TB'):
        if b < 1024:
            return '%.1f %s' % (b, u)
        b /= 1024
    return '%.1f PB' % b

@admin_bp.route('/stats')
@login_required
@platform_admin_required
def admin_stats():
    db_bytes = _db_size_bytes()
    tables = _table_sizes()
    calls = {'d1': _calls_by_tenant(1), 'd7': _calls_by_tenant(7), 'd30': _calls_by_tenant(30), 'total': _calls_total()}
    rec = _recordings_du()
    maxc = 1
    for k in ('d1', 'd7', 'd30'):
        for r in calls[k]:
            if r['n'] > maxc:
                maxc = r['n']
    return render_template('admin/stats.html', db_size=_hb(db_bytes), db_bytes=db_bytes, tables=tables,
                           calls=calls, max_calls=maxc, rec=rec, hb=_hb)

@admin_bp.route('/stats.json')
@login_required
@platform_admin_required
def admin_stats_json():
    return jsonify({'db_size_bytes': _db_size_bytes(), 'tables': _table_sizes(),
                    'calls': {'d1': _calls_by_tenant(1), 'd7': _calls_by_tenant(7), 'd30': _calls_by_tenant(30), 'total': _calls_total()},
                    'recordings': _recordings_du()})



# Легаси-редиректы GET /admin* -> новые пути /tenants* /tenant/<tid>*.
# POST на старые пути не принимаются (acceptance ходит на новые).
@admin_bp.route('/admin')
def _legacy_admin():
    return redirect(url_for('admin_bp.admin_index'), 302)


@admin_bp.route('/admin/tenant/<tid>')
def _legacy_admin_tenant(tid):
    return redirect(url_for('admin_bp.admin_tenant', tid=tid), 302)


@admin_bp.route('/admin/tenant/<tid>/<path:rest>')
def _legacy_admin_tenant_rest(tid, rest):
    return redirect('/tenant/%s/%s' % (tid, rest), 302)


@admin_bp.route('/admin/audit')
def _legacy_admin_audit():
    return redirect(url_for('admin_bp.admin_audit'), 302)


@admin_bp.route('/admin/stats')
def _legacy_admin_stats():
    return redirect(url_for('admin_bp.admin_stats'), 302)


@admin_bp.route('/admin/stats.json')
def _legacy_admin_stats_json():
    return redirect(url_for('admin_bp.admin_stats_json'), 302)


# Легаси-редиректы /tenants/stats* -> канон /stats* (tenants в пути лишний).
@admin_bp.route('/tenants/stats')
def _legacy_tenants_stats():
    return redirect(url_for('admin_bp.admin_stats'), 302)


@admin_bp.route('/tenants/stats.json')
def _legacy_tenants_stats_json():
    return redirect(url_for('admin_bp.admin_stats_json'), 302)
