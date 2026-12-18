"""Click-to-call из консоли (ТЗ п.7 экран 4, «разрыв 5»).

Консоль НЕ ставит звонок сама и не знает AMI. Она делает две вещи, которые
должны быть именно на консоли: определяет, от чьего имени идёт запрос (сессия),
и ограничивает номер своей компанией. Сама постановка звонка — app_call_out.

Такая граница нужна не для красоты: если бы originate делал app_client, то
право на номер зависело бы от того, не забыли ли проверить сессию в конкретном
маршруте. Здесь у сервиса один вход — из консоли, с токеном, и своя проверка в
бэкенде сервиса.
"""

import logging
import os

import requests
from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from models.model import get_db, TenantExtension

logger = logging.getLogger('callout')
callout_bp = Blueprint('callout_bp', __name__)

CALLOUT_URL = os.getenv('CALLOUT_URL', 'http://app_call_out:5079')
CALL_OUT_SECRET = os.getenv('CALL_OUT_SECRET', '')


def tenant_id():
    return getattr(current_user, 'tenant_id', None)


@callout_bp.route('/callout', methods=['POST'])
@login_required
def callout():
    """POST {exten, number} -> 202, если Asterisk принял звонок."""
    tid = tenant_id()
    if not tid:
        return jsonify({'error': 'у пользователя нет компании'}), 403

    body = request.get_json(silent=True) or {}
    exten = str(body.get('exten') or '').strip()
    number = str(body.get('number') or '').strip()
    if not exten or not number:
        return jsonify({'error': 'нужны номер сотрудника и номер абонента'}), 400

    # Проверка по сессии, а не по тому, что прислал браузер: exten из формы
    # мог быть любым, и без этого запроса оператор набрал бы чужой endpoint.
    # get_db() — генератор, а не контекст-менеджер: `with get_db()` падает
    # TypeError на первом же запросе. Сеанс берут через next(...), как везде.
    with next(get_db()) as session:
        own = session.query(TenantExtension).filter(
            TenantExtension.tenant_id == tid,
            TenantExtension.exten == exten,
            TenantExtension.is_trunk == 0).first()
    if not own:
        logger.info(f'click-to-call: {current_user.username} просил чужой '
                    f'номер {exten}')
        return jsonify({'error': 'такого номера нет в вашей компании'}), 403

    if not CALL_OUT_SECRET:
        return jsonify({'error': 'сервис исходящих звонков не настроен '
                                 '(CALL_OUT_SECRET)'}), 503

    try:
        r = requests.post(CALLOUT_URL + '/originate',
                          json={'tenant_id': tid, 'exten': exten,
                                'number': number},
                          headers={'X-Callout-Token': CALL_OUT_SECRET},
                          timeout=10)
    except requests.RequestException as exc:
        logger.error(f'app_call_out недоступен: {exc}')
        return jsonify({'error': 'сервис звонков не отвечает'}), 503

    try:
        payload = r.json()
    except ValueError:
        payload = {'error': f'непонятный ответ ({r.status_code})'}

    return jsonify(payload), r.status_code
