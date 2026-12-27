"""РџР°РЅРµР»СЊ Р°РґРјРёРЅРёСЃС‚СЂР°С‚РѕСЂР° РїР»РѕС‰Р°РґРєРё (Р·Р°РґР°С‡Р° 3): РІСЃРµ tenants вЂ” РІРёРґРµС‚СЊ Рё СѓРїСЂР°РІР»СЏС‚СЊ.

Р Р°Р·РјРµС‰РµРЅРёРµ: blueprint РІ СЃСѓС‰РµСЃС‚РІСѓСЋС‰РµРј app (РЅРµ РЅРѕРІС‹Р№ СЃРµСЂРІРёСЃ вЂ” РїСЂРµС†РµРґРµРЅС‚ РўР— В§2:
СЌРєСЂР°РЅС‹ РєРѕРЅСЃРѕР»Рё РІ app_client). Р”РѕСЃС‚СѓРї: session['platform_admin'] (СЃС‚Р°РІРёС‚СЃСЏ РІ
login РїСЂРё email РёР· PLATFORM_ADMIN_EMAILS) РР›Р tenant_id NULL + is_admin +
PLATFORM_ADMIN_ALL_TENANTS (auth.is_platform_admin). РњР°СЂС€СЂСѓС‚С‹ РїРѕРґ
platform_admin_required вЂ” Р±СЌРєРµРЅРґ, РЅРµ В«СЃРєСЂС‹С‚РёРµ СЃСЃС‹Р»РєРёВ».

РќРё РѕРґРЅРѕРіРѕ pjsip/dialplan/queue reload: РїР°РЅРµР»СЊ РїРёС€РµС‚ С‚РѕР»СЊРєРѕ tenants /
users / admin_audit (realtime С‡РёС‚Р°РµС‚ РїСЂРё Р·РІРѕРЅРєРµ, РІРѕСЂРєРµСЂС‹ вЂ” РЅР° РєР°Р¶РґС‹Р№ С†РёРєР»).
"""
import logging

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user
from sqlalchemy import text
from werkzeug.security import generate_password_hash

from models.model import get_db, get_db_ctx, Tenant, User
from pages.auth import platform_admin_required

logger = logging.getLogger('admin_panel')
admin_bp = Blueprint('admin_bp', __name__, template_folder='../templates/admin')


def _audit(session, email, action, tenant_id, detail):
    session.execute(
        text('INSERT INTO admin_audit (admin_email, action, tenant_id, detail) '
             'VALUES (:email, :act, :tid, :det)'),
        {'email': email, 'act': action, 'tid': tenant_id, 'det': detail})
    session.commit()


def _tenants_query():
    """РЎРїРёСЃРѕРє tenants СЃРѕ СЃС‡С‘С‚С‡РёРєР°РјРё Рї.4 (РѕРґРёРЅ Р·Р°РїСЂРѕСЃ, РёРЅРґРµРєСЃС‹ РїРѕ tenant_id)."""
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
               (SELECT COUNT(*) FROM tenant_trunks tr
                 WHERE tr.tenant_id = t.id) AS trunks_n,
               (SELECT COUNT(*) FROM queue_table q
                 WHERE q.tenant_id = t.id) AS queues_n,
               (SELECT COUNT(*) FROM calls c2
                 WHERE c2.tenant_id = t.id
                   AND c2.call_start >= DATE_FORMAT(NOW(), '%Y-%m-01')) AS calls_month,
               (SELECT MAX(c3.call_start) FROM calls c3
                 WHERE c3.tenant_id = t.id) AS last_call,
               0 AS reg_ok,
               0 AS reg_total
        FROM tenants t
        ORDER BY t.created_at DESC
        LIMIT 50
    """)


@admin_bp.route('/admin')
@login_required
@platform_admin_required
def admin_index():
    q = request.args.get('q', '').strip()
    with get_db_ctx() as session:
        rows = session.execute(_tenants_query()).fetchall()
        if q:
            rows = [r for r in rows
                    if q.lower() in (r['id'] or '').lower()
                    or q.lower() in (r['name'] or '').lower()]
    return render_template('admin/admin.html', rows=rows, q=q,
                           platform_admin=True)
@admin_bp.route('/admin/tenant/<tid>')
@login_required
@platform_admin_required
def admin_tenant(tid):
    with get_db_ctx() as session:
        tenant = session.get(Tenant, tid)
        if tenant is None:
            flash('РљРѕРјРїР°РЅРёСЏ РЅРµ РЅР°Р№РґРµРЅР°.', 'warning')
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
            text('SELECT provider, login, did FROM tenant_trunks '
                 'WHERE tenant_id = :tid'), {'tid': tid}).fetchall()
        queue = session.execute(
            text('SELECT name, strategy, maxlen FROM queue_table '
                 'WHERE tenant_id = :tid'), {'tid': tid}).fetchall()
        members = session.execute(
            text('SELECT interface, membername FROM queuemember_table '
                 'WHERE tenant_id = :tid'), {'tid': tid}).fetchall()
        regs = session.execute(
            text("SELECT id, reg_state, updated_at FROM ps_contacts "
                 "WHERE id LIKE CONCAT(:tid, '-%') ORDER BY id"),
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
            text('SELECT url, ev_start, ev_end, ev_missed, ev_lead, token '
                 'FROM tenant_webhook WHERE tenant_id = :tid'), {'tid': tid}
        ).fetchone()
    return render_template('admin/admin.html', tenant=tenant, users=users,
                           exten=exten, contacts=contacts, dids=dids,
                           trunks=trunks, queue=queue, members=members,
                           regs=regs, realtime=realtime, calls=calls,
                           webhook=webhook, platform_admin=True)


def _apply_plan(tid, form, session):
    plan = form.get('plan')
    if plan not in ('free', 'pro', 'premium'):
        flash('plan: free|pro|premium', 'danger')
        return None
    session.execute(text('UPDATE tenants SET plan = :p WHERE id = :tid'),
                    {'p': plan, 'tid': tid})
    session.commit()
    return plan


@admin_bp.route('/admin/tenant/<tid>/status', methods=['POST'])
@login_required
@platform_admin_required
def admin_status(tid):
    status = request.form.get('status')
    if status not in ('active', 'suspended'):
        flash('status: active|suspended', 'danger')
        return redirect(url_for('admin_bp.admin_tenant', tid=tid))
    with get_db_ctx() as session:
        session.execute(text('UPDATE tenants SET status = :st WHERE id = :tid'),
                        {'st': status, 'tid': tid})
        session.commit()
        _audit(session, current_user.username, f'tenant:{status}', tid,
               f'СЃС‚Р°С‚СѓСЃ РєРѕРјРїР°РЅРёРё {tid} -> {status}')
    flash(f'РЎС‚Р°С‚СѓСЃ РєРѕРјРїР°РЅРёРё {tid}: {status}', 'success')
    return redirect(url_for('admin_bp.admin_tenant', tid=tid))
@admin_bp.route('/admin/tenant/<tid>/plan', methods=['POST'])
@login_required
@platform_admin_required
def admin_plan(tid):
    with get_db_ctx() as session:
        plan = _apply_plan(tid, request.form, session)
        if plan is None:
            return redirect(url_for('admin_bp.admin_tenant', tid=tid))
        _audit(session, current_user.username, 'tenant:plan', tid,
               f'plan -> {plan}')
    flash(f'РџР»Р°РЅ РєРѕРјРїР°РЅРёРё {tid}: {plan}', 'success')
    return redirect(url_for('admin_bp.admin_tenant', tid=tid))


@admin_bp.route('/admin/tenant/<tid>/limits', methods=['POST'])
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
            flash(f'{f} вЂ” С†РµР»РѕРµ С‡РёСЃР»Рѕ', 'danger')
            return redirect(url_for('admin_bp.admin_tenant', tid=tid))
    if not vals:
        flash('РќРµС‚ Р·РЅР°С‡РµРЅРёР№ РґР»СЏ РѕР±РЅРѕРІР»РµРЅРёСЏ', 'warning')
        return redirect(url_for('admin_bp.admin_tenant', tid=tid))
    with get_db_ctx() as session:
        cols = ', '.join(f'{k} = :{k}' for k in vals)
        session.execute(text(f'UPDATE tenants SET {cols} WHERE id = :tid'),
                        {**vals, 'tid': tid})
        session.commit()
        _audit(session, current_user.username, 'tenant:limits', tid,
               ', '.join(f'{k}={v}' for k, v in vals.items()))
    flash(f'Р›РёРјРёС‚С‹ РєРѕРјРїР°РЅРёРё {tid} РѕР±РЅРѕРІР»РµРЅС‹', 'success')
    return redirect(url_for('admin_bp.admin_tenant', tid=tid))


@admin_bp.route('/admin/tenant/<tid>/users/<uid>/password', methods=['POST'])
@login_required
@platform_admin_required
def admin_password(tid, uid):
    password = request.form.get('password', '')
    if len(password) < 8:
        flash('РџР°СЂРѕР»СЊ вЂ” РЅРµ РєРѕСЂРѕС‡Рµ 8 СЃРёРјРІРѕР»РѕРІ', 'danger')
        return redirect(url_for('admin_bp.admin_tenant', tid=tid))
    with get_db_ctx() as session:
        user = session.get(User, int(uid))
        if user is None or user.tenant_id != tid:
            flash('РџРѕР»СЊР·РѕРІР°С‚РµР»СЊ РЅРµ РЅР°Р№РґРµРЅ РІ СЌС‚РѕР№ РєРѕРјРїР°РЅРёРё', 'danger')
            return redirect(url_for('admin_bp.admin_tenant', tid=tid))
        session.execute(text('UPDATE users SET password_hash = :h WHERE id = :uid'),
                        {'h': generate_password_hash(password), 'uid': uid})
        session.commit()
        _audit(session, current_user.username, 'user:password', tid,
               f'СЃР±СЂРѕСЃ РїР°СЂРѕР»СЏ {user.username}')
    flash(f'РџР°СЂРѕР»СЊ РїРѕР»СЊР·РѕРІР°С‚РµР»СЏ {user.username} РѕР±РЅРѕРІР»С‘РЅ', 'success')
    return redirect(url_for('admin_bp.admin_tenant', tid=tid))


@admin_bp.route('/admin/tenant/<tid>/impersonate', methods=['POST'])
@login_required
@platform_admin_required
def admin_impersonate(tid):
    with get_db_ctx() as session:
        row = session.execute(
            text('SELECT id, username FROM users WHERE tenant_id = :tid '
                 'AND is_admin = 1 ORDER BY id LIMIT 1'), {'tid': tid}
        ).fetchone()
        if row is None:
            flash('Р’ РєРѕРјРїР°РЅРёРё РЅРµС‚ Р°РґРјРёРЅРёСЃС‚СЂР°С‚РѕСЂР° РґР»СЏ РІС…РѕРґР°', 'warning')
            return redirect(url_for('admin_bp.admin_tenant', tid=tid))
        target = session.get(User, int(row['id']))
        login_user(target)
        session.pop('platform_admin', None)
        _audit(session, current_user.username, 'impersonate', tid,
               f'РІС…РѕРґ РєР°Рє {target.username} (tenant {tid})')
    flash(f'Р’С…РѕРґ РєР°Рє {target.username} (РєРѕРјРїР°РЅРёСЏ {tid}). Р’С‹С…РѕРґ вЂ” РѕР±С‹С‡РЅС‹Р№ /logout.',
          'success')
    return redirect(url_for('index'))


@admin_bp.route('/admin/audit')
@login_required
@platform_admin_required
def admin_audit():
    with get_db_ctx() as session:
        rows = session.execute(
            text('SELECT admin_email, action, tenant_id, detail, created_at '
                 'FROM admin_audit ORDER BY id DESC LIMIT 200')).fetchall()
    return render_template('admin/admin.html', audit_rows=rows,
                           platform_admin=True)