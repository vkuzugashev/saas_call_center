"""Экран «Веб-телефон» (ТЗ п.6.2) — звонок из браузера, без софтфона.

Три вещи, без которых браузер не зазвонит, проверяются здесь же и показываются
прямо на странице, а не «когда-нибудь потом»:

  1. WSS-адрес должен резолвиться с машины клиента. `asterisk` из compose не
     резолвится — поэтому адрес приходит из WSS_URL, а страница предупреждает,
     если он выглядит как внутреннее имя.
  2. Сертификат. Самоподписанный Chrome отклонит без предупреждения в логе
     SIP, и debugging уйдёт на дни. Проверка — GET /webphone/wss_probe.
  3. direct_media=no и rtcp_mux на endpoint-е — уже заданы в шаблоне
     (ps_endpoints), иначе медиа рвётся через 30-60 сек.

Учётка берётся из tenant_extensions — то есть из app_signup / экрана «Номера»,
а не из users.conf (которого больше нет). Отдаётся только номер своего tenant-а
и только администратору: оператору чужой SIP-пароль не нужен.
"""

import logging
import os
import re
import socket

from flask import (Blueprint, current_app, flash, jsonify, redirect,
                   render_template, request, url_for)
from flask_login import current_user, login_required

from models.model import get_db, TenantExtension

logger = logging.getLogger('webphone')
webphone_bp = Blueprint('webphone_bp', __name__,
                        template_folder='../templates/webphone')

WSS_URL = os.getenv('WSS_URL', 'wss://asterisk:8089/ws')

# Имена из docker-сети: с ноутбука в браузере они не разрешатся.
INTERNAL_NAMES = re.compile(r'^(asterisk|scc-[\w-]+|[\w-]+\.internal)$')


def tenant_id():
    return getattr(current_user, 'tenant_id', None)


@webphone_bp.route('/webphone')
@login_required
def webphone():
    tid = tenant_id()
    if not tid:
        flash('Пользователь не привязан к компании — веб-телефон недоступен.',
              'danger')
        return redirect(url_for('index'))
    with get_db() as session:
        rows = (session.query(TenantExtension)
                .filter(TenantExtension.tenant_id == tid,
                        TenantExtension.is_trunk == 0,
                        TenantExtension.webrtc_enabled == 1)
                .order_by(TenantExtension.exten).all())
        # Оператору пароль не показываем и не отдаём: он звонит через тот же
        # интерфейс, но право на выгрузку учётки — у администратора компании.
        can_reveal = bool(getattr(current_user, 'is_admin', 0))

    host = re.match(r'^wss?://([^:/]+)', WSS_URL)
    hostname = host.group(1) if host else WSS_URL
    resolvable = True
    try:
        socket.getaddrinfo(hostname, None)
    except OSError:
        resolvable = False

    return render_template('webphone.html', extensions=rows, wss_url=WSS_URL,
                           can_reveal=can_reveal, hostname=hostname,
                           internal=bool(INTERNAL_NAMES.match(hostname)),
                           resolvable=resolvable,
                           modules=current_app.config['modules'])


@webphone_bp.route('/webphone/credentials/<exten>')
@login_required
def credentials(exten):
    """SIP-учётка выбранного номера. Тело ответа идёт в JsSIP в браузере."""
    tid = tenant_id()
    if not tid:
        return jsonify({'error': 'нет компании'}), 403
    if not bool(getattr(current_user, 'is_admin', 0)):
        return jsonify({'error': 'учётку показывает только администратор'}), 403

    with get_db() as session:
        # Фильтр по tenant_id в запросе, а не в JS (ТЗ п.7): иначе подбором
        # exten можно было бы выгрузить пароль чужой компании.
        row = (session.query(TenantExtension)
               .filter(TenantExtension.tenant_id == tid,
                       TenantExtension.exten == exten,
                       TenantExtension.is_trunk == 0).first())
        if not row:
            return jsonify({'error': 'номер не найден'}), 404

        return jsonify({'extension': row.endpoint_id,
                        'password': row.password,
                        'caller_id': row.fio or row.endpoint_id,
                        'ws_uri': WSS_URL,
                        'tenant_id': tid})
