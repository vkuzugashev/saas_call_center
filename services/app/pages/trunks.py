"""Экран 3 — «Транки» (ТЗ п.7).

Самый узкий экран: четыре поля — провайдер из справочника площадки, логин,
пароль, городской номер. Никаких «хост», «порт», «кодек»: всё это уже задано
в trunk_providers, а клиент, вписавший свой хост, сломал бы себе маршрутизацию
и потребовал бы правки pjsip.conf.

После сохранения — ни одного reload. Проверка идёт другая (п.3 приёмки):
`pjsip show endpoint <id>` immediately показывает context=from-pstn, а
`pjsip show registrations` — Registered, как только провайдер ответит на
REGISTER. Если Registered нет — это проблема мониторинга площадки (/health),
не консоли клиента.
"""

import logging
import os
import re

from flask import (Blueprint, current_app, flash, redirect, render_template,
                   request, url_for)
from flask_login import current_user, login_required
from sqlalchemy import func

from models.model import (get_db, PJSIPAor, PJSIPAuth, PJSIPEndpoint, Tenant,
                          TenantDidMap, TenantExtension, TrunkProvider)
from pages.auth import admin_required, effective_tenant_id, redirect_tid
from pages.notify import maps_changed

logger = logging.getLogger('trunks')
trunks_bp = Blueprint('trunks_bp', __name__,
                      template_folder='../templates/trunks')

TRUNK_TRANSPORT = os.getenv('TRUNK_TRANSPORT', 'transport-udp-nat')


@trunks_bp.route('/trunks/edit/<endpoint_id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_trunk(endpoint_id):
    tid = tenant_id()
    with get_db() as session:
        row = (session.query(TenantExtension)
               .filter(TenantExtension.tenant_id == tid,
                       TenantExtension.endpoint_id == endpoint_id,
                       TenantExtension.is_trunk == 1).first())
        if not row:
            # Чужой endpoint_id или уже удалён — 404, а не «изменено».
            return 404

        providers = (session.query(TrunkProvider)
                     .filter(TrunkProvider.active == 1)
                     .order_by(TrunkProvider.name).all())
        dids = {d.did: d.trunk_endpoint for d in
                session.query(TenantDidMap).filter(TenantDidMap.tenant_id == tid).all()}

        if request.method == 'POST':
            provider_id = request.form.get('provider_id', type=int)
            login = (request.form.get('login') or '').strip()
            password = request.form.get('password') or ''
            did = (request.form.get('did') or '').strip().replace(' ', '')

            errors = []
            if not provider_id:
                errors.append('Выберите провайдера из списка.')
            if not re.match(r'^[A-Za-z0-9@._-]{3,64}$', login):
                errors.append('Логин провайдера — 3-64 символа без пробелов.')
            if password and (len(password) < 6 or len(password) > 64):
                errors.append('Пароль — 6-64 символа (или оставьте пустым, чтобы не менять).')
            if not re.match(r'^\+?\d{7,15}$', did):
                errors.append('Городской номер — только цифры, 7-15 знаков.')

            provider = session.get(TrunkProvider, provider_id) if provider_id else None
            if provider is None or not provider.active:
                errors.append('Такого провайдера в справочнике нет — добавьте его '
                              'заявкой площадке, а не здесь.')

            if not errors:
                # DID глобально уникален, но свой же текущий можно оставить.
                other = (session.query(TenantDidMap)
                         .filter(TenantDidMap.did == did,
                                 TenantDidMap.trunk_endpoint != endpoint_id).first())
                if other:
                    errors.append('Этот городской номер уже закреплён за кем-то.')

            if errors:
                for e in errors:
                    flash(e, 'danger')
                return redirect_tid('trunks_bp.trunks', panel='admin_tenant_trunks')

            provider_name = provider.name
            row.provider_id = provider.id
            row.username = login
            if password:
                row.password = password[:16]
            row.callerid = did
            row.exten = did[-5:]
            row.fio = provider_name

            contact = (f'{provider.scheme}:{login}@{provider.host}'
                       f':{provider.port}')
            session.query(PJSIPAor).filter(PJSIPAor.id == endpoint_id).update(
                {'contact': contact})
            if password:
                session.query(PJSIPAuth).filter(PJSIPAuth.id == endpoint_id).update(
                    {'username': login, 'password': password})
            session.query(PJSIPEndpoint).filter(PJSIPEndpoint.id == endpoint_id).update(
                {'transport': TRUNK_TRANSPORT, 'context': 'from-pstn',
                 'aors': endpoint_id, 'auth': endpoint_id, 'disallow': 'all',
                 'allow': provider.allow, 'direct_media': 'no',
                 'rewrite_contact': 'yes', 'rtp_symmetric': 'yes',
                 'language': 'ru', 'tenantid': tid})
            # DID мог смениться: перепривязываем карту номера к этому endpoint.
            session.query(TenantDidMap).filter(
                TenantDidMap.trunk_endpoint == endpoint_id).delete()
            session.add(TenantDidMap(did=did, tenant_id=tid, trunk_endpoint=endpoint_id))
            session.commit()
            maps_changed('trunk_edit')

            flash('Транк обновлён. Reload не требуется.', 'success')
            return redirect_tid('trunks_bp.trunks', panel='admin_tenant_trunks')

    return render_template('trunks_edit.html', row=row, providers=providers, dids=dids,
                           modules=current_app.config['modules'])


def tenant_id():
    return effective_tenant_id()


@trunks_bp.route('/trunks')
@login_required
@admin_required
def trunks():
    tid = tenant_id()
    with get_db() as session:
        rows = (session.query(TenantExtension, TrunkProvider)
                .join(TrunkProvider,
                      TenantExtension.provider_id == TrunkProvider.id)
                .filter(TenantExtension.tenant_id == tid,
                        TenantExtension.is_trunk == 1).all())
        used = (session.query(func.count()).select_from(TenantExtension)
                .filter(TenantExtension.tenant_id == tid,
                        TenantExtension.is_trunk == 1).scalar() or 0)
        tenant = session.get(Tenant, tid)
        providers = (session.query(TrunkProvider)
                     .filter(TrunkProvider.active == 1)
                     .order_by(TrunkProvider.name).all())
        dids = {d.did: d.trunk_endpoint for d in
                session.query(TenantDidMap)
                .filter(TenantDidMap.tenant_id == tid).all()}

        return render_template('trunks.html', rows=rows, used=used,
                               limit=tenant.max_trunks if tenant else 0,
                               providers=providers, dids=dids,
                               modules=current_app.config['modules'])


@trunks_bp.route('/trunks/add', methods=['POST'])
@login_required
@admin_required
def add_trunk():
    tid = tenant_id()
    provider_id = request.form.get('provider_id', type=int)
    login = (request.form.get('login') or '').strip()
    password = request.form.get('password') or ''
    did = (request.form.get('did') or '').strip().replace(' ', '')

    # Валидатор до INSERT (ТЗ п.5.4): Asterisk кривые данные не отклоняет, он
    # просто не поднимет транк, и искать это придётся в логах, а не в форме.
    errors = []
    if not provider_id:
        errors.append('Выберите провайдера из списка.')
    if not re.match(r'^[A-Za-z0-9@._-]{3,64}$', login):
        errors.append('Логин провайдера — 3-64 символа без пробелов.')
    if len(password) < 6 or len(password) > 64:
        errors.append('Пароль — 6-64 символа.')
    if not re.match(r'^\+?\d{7,15}$', did):
        errors.append('Городской номер — только цифры, 7-15 знаков.')

    with get_db() as session:
        provider = session.get(TrunkProvider, provider_id) if provider_id else None
        if provider is None or not provider.active:
            errors.append('Такого провайдера в справочнике нет — добавьте его '
                          'заявкой площадке, а не здесь.')

        used = (session.query(func.count()).select_from(TenantExtension)
                .filter(TenantExtension.tenant_id == tid,
                        TenantExtension.is_trunk == 1).scalar() or 0)
        tenant = session.get(Tenant, tid)
        limit = tenant.max_trunks if tenant else 0
        if used >= limit:
            errors.append(f'Лимит транков на тарифе исчерпан ({used} из {limit}).')

        if (session.query(TenantDidMap)
                .filter(TenantDidMap.did == did).first()):
            # DID глобально уникален: иначе func_odbc вернёт первую попавшуюся
            # компанию, и чужой звонок попадёт в чужую очередь.
            errors.append('Этот городской номер уже закреплён за кем-то.')

        if errors:
            for e in errors:
                flash(e, 'danger')
            return redirect_tid('trunks_bp.trunks', panel='admin_tenant_trunks')

        endpoint_id = f'trunk-{tid}-{did.lstrip("+")}'
        # Имя провайдера вытаскиваем СЕЙЧАС, а не в flash ниже: commit гасит все
        # атрибуты (expire_on_commit), а к моменту flash сессия уже закрыта, и
        # обращение к provider.name даёт DetachedInstanceError. Транк при этом
        # уже создан, поэтому экран падал 500 post-factum — ровно тот же класс
        # бага, что был в settings._snapshot().
        provider_name = provider.name
        session.add(TenantExtension(
            tenant_id=tid, exten=did[-5:], endpoint_id=endpoint_id,
            username=login, password=password[:16], callerid=did,
            fio=provider.name, department='', webrtc_enabled=0,
            is_trunk=1, provider_id=provider.id))

        # ps_aors.contact — адрес провайдера: исходящие идут туда, а входящие
        # приходят по REGISTER и попадают в context from-pstn endpoint-а.
        contact = (f'{provider.scheme}:{login}@{provider.host}'
                   f':{provider.port}')
        session.add(PJSIPAor(id=endpoint_id, contact=contact,
                             default_expiration=120, max_contacts=1,
                             remove_existing='yes', qualify_frequency=60))
        session.add(PJSIPAuth(id=endpoint_id, auth_type='userpass',
                              username=login, password=password))
        session.add(PJSIPEndpoint(
            id=endpoint_id, transport=TRUNK_TRANSPORT, context='from-pstn',
            aors=endpoint_id, auth=endpoint_id, disallow='all',
            allow=provider.allow, direct_media='no', rewrite_contact='yes',
            rtp_symmetric='yes', language='ru', tenantid=tid))
        session.add(TenantDidMap(did=did, tenant_id=tid,
                                 trunk_endpoint=endpoint_id))
        session.commit()
        maps_changed('trunk_add')

    flash(f'Транк {provider_name} добавлен, номер {did} закреплён за вами. '
          'Reload не требуется.', 'success')
    return redirect_tid('trunks_bp.trunks', panel='admin_tenant_trunks')


@trunks_bp.route('/trunks/delete/<endpoint_id>', methods=['POST'])
@login_required
@admin_required
def delete_trunk(endpoint_id):
    tid = tenant_id()
    with get_db() as session:
        row = (session.query(TenantExtension)
               .filter(TenantExtension.tenant_id == tid,
                       TenantExtension.endpoint_id == endpoint_id,
                       TenantExtension.is_trunk == 1).first())
        if not row:
            # Чужой endpoint_id или уже удалён — 404, а не «удалено».
            return 404
        session.delete(row)
        session.query(PJSIPEndpoint).filter(
            PJSIPEndpoint.id == endpoint_id).delete()
        session.query(PJSIPAuth).filter(
            PJSIPAuth.id == endpoint_id).delete()
        session.query(PJSIPAor).filter(
            PJSIPAor.id == endpoint_id).delete()
        session.query(TenantDidMap).filter(
            TenantDidMap.trunk_endpoint == endpoint_id).delete()
        session.commit()
        maps_changed('trunk_del')
    flash('Транк удалён.', 'success')
    return redirect_tid('trunks_bp.trunks', panel='admin_tenant_trunks')

