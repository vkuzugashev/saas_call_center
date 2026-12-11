
from flask import Blueprint, render_template, current_app
from flask_login import login_required

settings_bp = Blueprint('settings_bp', __name__, template_folder='../templates/settings')

from pages.health import build_status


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
   payload = build_status()
   services = payload.get('services', {})

   context = {
      'modules':  current_app.config['modules'],
      'services': services,
      'overall':  payload.get('status'),
   }
   return render_template('settings.html', **context)

