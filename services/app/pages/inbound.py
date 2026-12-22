"""Экран 2 — «Входящий звонок» (ТЗ п.7).

Три поля, и ни одного слова «экстеншен» или «диалплан»: клиент выбирает
приветствие, номера, которые должны звонить, и таймаут до голосовой почты.

Раньше ТЗ предполагал, что ради этого в realtime extensions пишется строка
(s,1 Playback, s,2 Queue). По варианту «наполняет» (ТЗ п.10) строки нет:
[tenant-in] в extensions.conf один на все компании и читает эти поля через
func_odbc в момент звонка. Отсюда следует главное — после сохранения не нужно
НИ ОДНОГО reload, и проверка «звонок играет новое приветствие через 10 секунд»
(п.4 приёмки) проходит сама.

Файл приветствия кладётся в каталог звуков Asterisk на том же томе, что и
контейнер asterisk (см. compose: ./asterisk/sounds/ru). Запись в БД — путь
БЕЗ расширения: Asterisk сам выберет доступный формат.
"""

import logging
import os
import re
import shutil

from flask import (Blueprint, current_app, flash, redirect, render_template,
                   request, url_for)
from flask_login import login_required

from models.model import (get_db, Queue, QueueMember, Tenant,
                          TenantExtension, TenantInboundConfig)
from pages.auth import admin_required
from pages.notify import maps_changed
from sqlalchemy import text

logger = logging.getLogger('inbound')
inbound_bp = Blueprint('inbound_bp', __name__,
                       template_folder='../templates/inbound')

# Каталог звуков Asterisk. Внутри — tenant/<tenant_id>/greeting.<ext>
SOUNDS_DIR = os.getenv('ASTERISK_SOUNDS_DIR', '/var/lib/asterisk/sounds')
ALLOWED_EXT = {'wav', 'mp3'}
MAX_GREETING_BYTES = 4 * 1024 * 1024
TIMEOUT_CHOICES = {30, 60, 120}


def tenant_id():
    from flask_login import current_user
    return getattr(current_user, 'tenant_id', None)


@inbound_bp.route('/inbound', methods=['GET', 'POST'])
@login_required
@admin_required
def inbound():
    tid = tenant_id()
    if not tid:
        flash('Пользователь не привязан к компании — настройка недоступна.',
              'danger')
        return redirect(url_for('index'))

    with next(get_db()) as session:
        cfg = session.get(TenantInboundConfig, tid)
        if cfg is None:
            # Компанию создала не регистрация (legacy-данные) — заводим
            # дефолт на месте, иначе экран показывал бы пустую форму вразрез
            # с тем, что реально играет диалплан.
            tenant = session.get(Tenant, tid)
            cfg = TenantInboundConfig(
                tenant_id=tid,
                queue_name=f'{tid}-queue',
                greeting_file='',
                timeout_seconds=60,
                voicemail_exten=None,
                recording=1)
            session.add(cfg)
            if tenant is not None:
                session.commit()

        # Номера своей компании и только они (ТЗ п.7: «чужих не видит»).
        extensions = (session.query(TenantExtension)
                      .filter(TenantExtension.tenant_id == tid,
                              TenantExtension.is_trunk == 0)
                      .order_by(TenantExtension.exten).all())

        members = set()
        queue = session.query(Queue).filter(Queue.name == cfg.queue_name).first()
        if queue:
            members = {row.interface.split('/')[-1].split('-')[-1]
                       for row in session.query(QueueMember)
                       .filter(QueueMember.queue_name == cfg.queue_name).all()}

        if request.method == 'POST':
            return _save(session, cfg, tid, extensions, queue)

        return render_template(
            'inbound.html', cfg=cfg, extensions=extensions,
            members=members, queue=queue,
            sounds_ok=os.access(SOUNDS_DIR, os.W_OK),
            modules=current_app.config['modules'])


def _save(session, cfg, tid, extensions, queue):
    own = {e.exten: e for e in extensions}

    # --- приветствие -----------------------------------------------------
    file = request.files.get('greeting')
    remove_file = request.form.get('remove_greeting') == '1'
    new_path = cfg.greeting_file

    if remove_file:
        _unlink_greeting(tid, cfg.greeting_file)
        new_path = ''
    elif file and file.filename:
        ext = (file.filename.rsplit('.', 1)[-1] or '').lower()
        if ext not in ALLOWED_EXT:
            flash(f'Формат «.{ext}» не поддерживается: нужен wav или mp3.',
                  'danger')
            return redirect(url_for('inbound_bp.inbound'))
        file.seek(0, os.SEEK_END)
        size = file.tell()
        file.seek(0)
        if size > MAX_GREETING_BYTES:
            flash(f'Файл {size // 1024} КБ — больше '
                  f'{MAX_GREETING_BYTES // 1024 // 1024} МБ.', 'danger')
            return redirect(url_for('inbound_bp.inbound'))
        if size == 0:
            flash('Файл пустой.', 'danger')
            return redirect(url_for('inbound_bp.inbound'))

        new_path = _write_greeting(tid, file, ext)
        if new_path is None:
            flash('Каталог звуков Asterisk недоступен для записи — проверьте '
                  f'ASTERISK_SOUNDS_DIR ({SOUNDS_DIR}) в compose.', 'danger')
            return redirect(url_for('inbound_bp.inbound'))

    # --- таймаут ---------------------------------------------------------
    try:
        timeout = int(request.form.get('timeout', '60'))
    except ValueError:
        timeout = -1
    if timeout not in TIMEOUT_CHOICES:
        flash('Таймаут до голосовой почты — 30, 60 или 120 секунд.', 'danger')
        return redirect(url_for('inbound_bp.inbound'))

    # --- куда звонить ----------------------------------------------------
    chosen = [e for e in request.form.getlist('target') if e in own]
    if not chosen:
        flash('Выберите хотя бы один номер, который будет отвечать.', 'danger')
        return redirect(url_for('inbound_bp.inbound'))

    cfg.greeting_file = new_path
    cfg.timeout_seconds = timeout
    cfg.recording = 1 if request.form.get('recording') == '1' else 0
    # Голосовая почта — на первый выбранный номер: [tenant-in] зовёт
    # VoiceMail(${VM_EXTEN}@${TENANT_ID}), контекст ящика равен slug-у.
    cfg.voicemail_exten = sorted(chosen)[0]

    if queue is None:
        queue = Queue(name=cfg.queue_name, tenant_id=tid,
                      context='tenant-in', musicclass='default',
                      strategy='ringall', timeout=30, retry=5,
                      wrapuptime=5, maxlen=20,
                      description=f'Очередь {tid}')
        session.add(queue)

    # Очередь наполняется, а не создаётся (ТЗ п.7): удаляем членов, которых
    # сняли, добавляем выбранных. Интерфейс — PJSIP/<endpoint_id>, имя
    # endpoint-а уникально за счёт префикса компании.
    existing = {row.interface: row for row in session.query(QueueMember)
                .filter(QueueMember.queue_name == cfg.queue_name).all()}
    wanted = {f'PJSIP/{own[e].endpoint_id}' for e in chosen}
    for iface, row in existing.items():
        if iface not in wanted:
            session.delete(row)
    for iface in sorted(wanted - set(existing)):
        exten = iface.rsplit('-', 1)[-1]
        session.add(QueueMember(
            queue_name=cfg.queue_name, tenant_id=tid, interface=iface,
            membername=own[exten].fio or exten,
            state_interface=f'Agent/{own[exten].endpoint_id}',
            paused=0, penalty=0))

    session.commit()
    # ТЗ п.5.1/6.1: экран «Входящий звонок» пишет realtime-строки диалплана
    # (контекст <tenant>-inbound, s,1 Playback / s,2 Queue) — не файл, reload
    # не нужен: маршрутизацию исполняет [tenant-in] через func_odbc, строки —
    # запись факта + материал для switch => Realtime/extensions, если добавят.
    session.execute(
        text('INSERT INTO extensions (tenant_id, context, exten, priority, '
             'app, appdata) VALUES (:tid, :ctx, :ext, :prio, :app, :data) '
             'ON DUPLICATE KEY UPDATE app = VALUES(app), '
             'appdata = VALUES(appdata)'),
        [{'tid': tid, 'ctx': f'{tid}-inbound', 'ext': 's', 'prio': 1,
          'app': 'Playback', 'data': cfg.greeting_file or ''},
         {'tid': tid, 'ctx': f'{tid}-inbound', 'ext': 's', 'prio': 2,
          'app': 'Queue', 'data': cfg.queue_name}])
    session.commit()
    # Диалплан читает inbound-настройки напрямую через func_odbc — инвалидация
    # не нужна. Нужна она только для карт, которые кэширует app_ami.
    flash('Настройки входящего звонка сохранены. Перезагрузка Asterisk не '
          'требуется: маршрут читается в момент звонка.', 'success')
    maps_changed('inbound')
    return redirect(url_for('inbound_bp.inbound'))


def _greeting_dir(tid):
    # tid попадает сюда из session, а не из формы, но slug обязан быть
    # безопасным: он становится частью пути.
    if not re.match(r'^[a-z0-9-]{1,32}$', tid or ''):
        return None
    return os.path.join(SOUNDS_DIR, 'tenant', tid)


def _write_greeting(tid, file, ext):
    directory = _greeting_dir(tid)
    if directory is None:
        logger.error(f'некорректный tenant_id для пути звуков: {tid!r}')
        return None
    try:
        os.makedirs(directory, exist_ok=True)
        # Имя фиксированное: диалплан играет tenant/<tid>/greeting, и смена
        # файла не должна требовать правки строки в БД «вразнобой» с загрузкой.
        target = os.path.join(directory, f'greeting.{ext}')
        # Прежний файл в другом формате остаётся — Asterisk выберет сам.
        with open(target, 'wb') as out:
            shutil.copyfileobj(file, out, length=64 * 1024)
    except OSError as exc:
        logger.error(f'не удалось записать приветствие: {exc}')
        return None
    return f'tenant/{tid}/greeting'


def _unlink_greeting(tid, path):
    if not path:
        return
    directory = _greeting_dir(tid)
    if directory is None:
        return
    for ext in ALLOWED_EXT:
        candidate = os.path.join(directory, f'{os.path.basename(path)}.{ext}')
        if os.path.isfile(candidate):
            try:
                os.remove(candidate)
            except OSError as exc:
                logger.warning(f'не удалось удалить {candidate}: {exc}')

