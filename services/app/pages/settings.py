
from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

settings_bp = Blueprint('settings_bp', __name__, template_folder='../templates/settings')

from models.model import Tenant, TenantWebhook, get_db
from pages.api import JWT_SECRET, issue_api_token
from pages.auth import admin_required
from pages.health import build_status


def tenant_id():
    return getattr(current_user, 'tenant_id', None)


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
    with next(get_db()) as session:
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

    with next(get_db()) as session:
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

    with next(get_db()) as session:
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
