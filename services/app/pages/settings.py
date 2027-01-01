
from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
import json
from flask_login import current_user, login_required
from sqlalchemy import text

settings_bp = Blueprint('settings_bp', __name__, template_folder='../templates/settings')

from models.model import Tenant, TenantWebhook, CrmDef, TenantCrm, get_db
from pages.api import JWT_SECRET, issue_api_token
from pages.auth import admin_required, effective_tenant_id
from pages.health import build_status


def tenant_id():
    """Компания текущего запроса (для консоли и зеркала панели: ?tid= / path
    <tid> / current_user.tenant_id). None — платформенный админ без scope."""
    return effective_tenant_id()


def _snapshot(session, tid):
    """Снимок настроек компании ОБЫЧНЫМИ словарями.

    get_db() закрывает сессию в finally, а render_template вызывается уже после
    выхода из with. Отдать шаблону ORM-объект значило бы DetachedInstanceError
    на первом же обращении к полю — поэтому наружу уходят только значения.
    """
    tenant = {'has_token': False, 'created_at': None}
    webhook = {'url': '', 'ev_start': 1, 'ev_end': 1, 'ev_missed': 1,
               'ev_lead': 1}
    if not tid:
        return tenant, webhook

    row = session.query(Tenant.api_token_hash, Tenant.api_token_created_at)\
        .filter(Tenant.id == tid).first()
    if row:
        tenant = {'has_token': bool(row[0]),
                  'created_at': row[1].strftime('%d.%m.%Y %H:%M') if row[1] else None}

    hook = session.query(TenantWebhook).filter(
        TenantWebhook.tenant_id == tid).first()
    if hook:
        webhook = {'url': hook.url or '', 'ev_start': hook.ev_start,
                   'ev_end': hook.ev_end, 'ev_missed': hook.ev_missed,
                   'ev_lead': hook.ev_lead}
    return tenant, webhook


def _page(new_token=None):
    """Один контекст для GET и для ответа после перевыпуска токена."""
    tenant, webhook = ({'has_token': False, 'created_at': None},
                       {'url': '', 'ev_start': 1, 'ev_end': 1, 'ev_missed': 1,
                        'ev_lead': 1})
    with get_db() as session:
        tenant, webhook = _snapshot(session, tenant_id())

    return render_template('settings.html',
                           modules=current_app.config['modules'],
                           services=build_status().get('services', {}),
                           overall=build_status().get('status'),
                           tenant=tenant,
                           webhook=webhook,
                           new_token=new_token,
                           is_admin=bool(getattr(current_user, 'is_admin', 0)),
                           jwt_ready=bool(JWT_SECRET))


@settings_bp.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
   """
   Обработчик для отображения настроек и состояния сервисов.

   Раньше список «Up/Exited» приходил с MANAGEMENT_CONSOLE_URL — то есть из
   app_pm, который опрашивал докер-сокет. app_pm удалён: он умел отвечать
   только «запущен ли процесс», а compose поднимает процесс сам, поэтому к
   моменту ответа он всегда был запущен. Теперь состояние приходит от самих
   сервисов (heartbeat в Redis) — см. pages/health.py.
   """
   return _page()


@settings_bp.route('/settings/api_token', methods=['POST'])
@login_required
@admin_required
def rotate_api_token():
    """Кнопка «Сгенерировать новый» (ТЗ п.6.1, приёмка п.20).

    Отвечаем render_template, а не redirect: секрет не должен попадать ни в
    session-куку, ни в flash — и там, и там он осел бы строкой, которую видно
    повторно. Здесь токен живёт ровно один ответ: перезагрузка страницы — это
    GET, на нём токена уже нет, и это единственная честная реализация
    «показывается один раз».

    Повторная отправка формы перевыпустит токен ещё раз. Это не дыра: старый
    становится невалидным сразу, а «один валидный токен в момент» (ТЗ п.20)
    выполняется перезаписью хэша.
    """
    tid = tenant_id()
    if not tid:
        flash('Токен выпускается для компании. У этого пользователя компании '
              'нет — войдите администратором компании.', 'warning')
        return redirect(url_for('settings_bp.settings'))

    with get_db() as session:
        token, error = issue_api_token(session, tid)
        if error:
            session.rollback()
            flash(f'Не удалось выпустить токен: {error}', 'danger')
            return redirect(url_for('settings_bp.settings'))
        session.commit()

    flash('Новый токен выпущен. Старший больше не принимает ни одна ручка.',
          'success')
    return _page(new_token=token)


@settings_bp.route('/settings/webhook', methods=['POST'])
@login_required
@admin_required
def save_webhook():
    """«Webhook URL» + 4 галочки (ТЗ п.9.4).

    Пустой URL сохраняется как пустая строка, а не удаляется: app_new_call по
    пустому URL не шлёт ни одного POST (гейка проверена в test_logic), и это и
    есть способ «выключить», не теряя отметки событий.
    """
    tid = tenant_id()
    if not tid:
        flash('Webhook настраивается для компании.', 'warning')
        return redirect(url_for('settings_bp.settings'))

    url = (request.form.get('url') or '').strip()[:500]
    if url and not url.lower().startswith(('http://', 'https://')):
        flash('URL должен начинаться с http:// или https://', 'danger')
        return redirect(url_for('settings_bp.settings'))

    flags = {name: int(bool(request.form.get(name)))
             for name in ('ev_start', 'ev_end', 'ev_missed', 'ev_lead')}

    with get_db() as session:
        row = session.query(TenantWebhook).filter(
            TenantWebhook.tenant_id == tid).first()
        if row is None:
            row = TenantWebhook(tenant_id=tid)
            session.add(row)
        row.url = url
        for name, value in flags.items():
            setattr(row, name, value)
        session.commit()

    flash('Настройки webhook сохранены. Отправка начнётся в течение минуты: '
          'app_new_call держит настройку в кэше 30 секунд.'
          if url else 'Webhook выключен: ни одного POST не уйдёт.', 'success')
    return redirect(url_for('settings_bp.settings'))


@settings_bp.route('/settings/crm', methods=['GET', 'POST'])
@login_required
@admin_required
def settings_crm():
    """Выбор CRM компании (из каталога площадки) + переменные выбранной CRM.

    Каталог (crm_defs) правит platform_admin централизовано — компания только
    выбирает crm_type из списка и заполняет СВОИ переменные (whitelist: только
    переменные выбранной CRM из каталога; чужие поля из формы игнорируются).
    crm_type='' — выключено (строка tenant_crm удаляется). Для bitrix24
    compose_url собирает https://{domain}/rest/{user_id}/{webhook_code}/ в
    tenant_webhook.url — существующий dispatch (app_new_call) работает сразу;
    OAuth-поток amoCRM и реальная отправка — вне скоупа (конфиг)."""
    tid = tenant_id()
    if not tid:
        # Платформенный админ без scope: «CRM-каталог» — страница управления
        # каталогом CRM (тот же контент, что /crm); адрес остаётся /settings/crm.
        from pages.admin import admin_crm
        return admin_crm()

    catalog = []
    tenant_crm_type = ''
    tenant_cfg = {}

    def _parse_vars(v):
        if isinstance(v, str):
            try:
                return json.loads(v)
            except Exception:
                return []
        return v or []

    with get_db() as session:
        catalog = session.execute(
            text('SELECT crm_type, label, variables FROM crm_defs ORDER BY id')).fetchall()
        catalog = [(r[0], r[1], _parse_vars(r[2])) for r in catalog]
        row = session.execute(
            text('SELECT crm_type, cfg FROM tenant_crm WHERE tenant_id = :tid'),
            {'tid': tid}).fetchone()
        if row:
            tenant_crm_type = row[0] or ''
            cfg_val = row[1]
            if isinstance(cfg_val, str):
                try:
                    tenant_cfg = json.loads(cfg_val)
                except Exception:
                    tenant_cfg = {}
            elif isinstance(cfg_val, dict):
                tenant_cfg = cfg_val

    if request.method == 'POST':
        crm_type = (request.form.get('crm_type') or '').strip()
        compose_url = int(bool(request.form.get('compose_url')))
        defs = {r[0]: r[2] for r in catalog if r[2]}
        allowed = {v['name'] for v in (defs.get(crm_type) or []) if isinstance(v, dict)}
        # смена CRM → cfg строится с нуля (старые переменные другой CRM не тянутся);
        # тот же crm_type → наследуем cfg, чтобы пустая отправка секрета не стирала значение
        cfg = dict(tenant_cfg) if crm_type == tenant_crm_type else {}
        for name in allowed:
            val = request.form.get(name)
            if val is None:
                continue
            val = val.strip()[:500]
            # пустое значение секрета оставляет текущее (не стирает случайно)
            if val == '' and name in cfg and cfg[name]:
                def _v_is_secret():
                    for v in defs.get(crm_type) or []:
                        if v.get('name') == name and v.get('secret'):
                            return True
                    return False
                if _v_is_secret():
                    continue
                cfg[name] = ''
            else:
                cfg[name] = val
        if crm_type and crm_type not in defs:
            flash('Неизвестная CRM.', 'danger')
            return redirect(request.url)
        with get_db() as session:
            if not crm_type:
                session.execute(text('DELETE FROM tenant_crm WHERE tenant_id = :tid'), {'tid': tid})
                flash('CRM выключена.', 'success')
            else:
                session.execute(
                    text('INSERT INTO tenant_crm (tenant_id, crm_type, cfg) VALUES (:tid, :ct, :cfg) '
                         'ON DUPLICATE KEY UPDATE crm_type = VALUES(crm_type), cfg = VALUES(cfg)'),
                    {'tid': tid, 'ct': crm_type, 'cfg': json.dumps(cfg, ensure_ascii=False)})
                if crm_type == 'bitrix24' and compose_url and cfg.get('domain') \
                        and cfg.get('user_id') and cfg.get('webhook_code'):
                    url = f"https://{cfg['domain'].strip()}/rest/{cfg['user_id'].strip()}/{cfg['webhook_code'].strip()}/"
                    hook = session.execute(
                        text('SELECT tenant_id FROM tenant_webhook WHERE tenant_id = :tid'),
                        {'tid': tid}).fetchone()
                    if hook:
                        session.execute(
                            text('UPDATE tenant_webhook SET url = :u WHERE tenant_id = :tid'),
                            {'u': url[:500], 'tid': tid})
                    else:
                        session.execute(
                            text('INSERT INTO tenant_webhook (tenant_id, url) VALUES (:tid, :u)'),
                            {'tid': tid, 'u': url[:500]})
                    flash('CRM сохранена; webhook URL собран из переменных.', 'success')
                else:
                    flash('Настройки CRM сохранены.', 'success')
            session.commit()
        return redirect(request.url)

    return render_template('settings/crm.html', catalog=catalog, crm_type=tenant_crm_type,
                           cfg=tenant_cfg, is_admin=bool(getattr(current_user, 'is_admin', 0)))
