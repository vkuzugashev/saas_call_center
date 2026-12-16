"""API v3.0 (ТЗ п.9.5): три ручки под одним JWT-middleware.

Не «auth-сервис» и не «API-под»: ровно blueprint в app_client, как и требует
ТЗ п.9.5. Один токен на компанию, sub = tenant_id, и ВСЕ выборки фильтруются
по нему — изоляция недели 1 держится токеном, а не сессией браузера.

Порядок проверок в _authenticate выбран специально:

    заголовок -> подпись/срок JWT -> хэш в БД -> запрос с WHERE tenant_id

Первые два шага не трогают базу вообще. Это и есть «401 до SQL» из ТЗ п.10:
без заголовка запрос не должен дойти ни до одного SELECT, иначе анонимный
клиент платит ресурсами площадки за каждый свой выстрел. Отдельно важно, что
«нет компании» здесь никогда не означает «нет фильтра»: пустой sub отклоняется
до обращения к БД, а не превращается в WHERE tenant_id IS NULL.
"""

import hashlib
import hmac
import logging
import os
import time
from datetime import datetime, timezone
from functools import wraps

import jwt
from flask import Blueprint, g, jsonify, make_response, request
from sqlalchemy.dialects.mysql import insert as mysql_insert

from models.model import Call, Contact, Tenant, get_db
from pages.csvout import calls_csv, calls_select, contacts_csv

logger = logging.getLogger('api')
api_bp = Blueprint('api_bp', __name__)

JWT_SECRET = os.getenv('JWT_SECRET', '')
JWT_ALG = 'HS256'
JWT_TTL_SECONDS = int(os.getenv('JWT_TTL_SECONDS', str(365 * 86400)))
# Размер внутренней пачки. Клиент может прислать и 10 000 записей одним
# массивом (ТЗ п.20), но в БД они уходят кусками по 500: один огромный
# INSERT держит транзакцию и блокирует дедуп-индекс заметно дольше, чем нужно.
API_CHUNK = int(os.getenv('API_CHUNK', '500'))
# Потолок на один запрос. Не «чтобы клиент страдал», а чтобы случайный
# мегабайтный массив не съедал память процесса консоли.
API_MAX_ROWS = int(os.getenv('API_MAX_ROWS', '20000'))

CONTACT_TYPES = ('lead', 'contact', 'counterparty')
CONTACT_SOURCES = ('csv', 'manual', 'auto')


def token_hash(token):
    """Хэш, который лежит в tenants.api_token_hash.

    ТЗ п.6.1: токен показывается один раз и восстанавливается только
    перевыпуском — значит в БД обязан лежать необратимый слепок. sha256, а не
    bcrypt: сверка идёт на каждый запрос, и намеренно медленный хэш здесь
    превратил бы API в тормоз, не добавив стойкости (токен 43+ символов,
    перебирать его нечего).
    """
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def issue_api_token(session, tenant_id):
    """Выпускает либо ПЕРЕВЫПУСКАЕТ токен компании. -> (token, ошибка).

    Одна функция на «Настройки → API-токен» и на кнопку ротации намеренно:
    вторая копия рано или поздно стала бы подписывать другим алгоритмом, и
    свежий токен перестал бы приниматься тем же приложением, которое его выдало.

    Перезапись хэша и есть отзыв старого токена: старый остаётся
    криптографически правильным JWT, но его хэш больше не лежит в tenants, и
    _authenticate отклоняет его до всякого запроса к данным (ТЗ п.20).
    """
    if not JWT_SECRET:
        return None, ('не задан JWT_SECRET: выпускать токены нечем '
                      '(см. services/.env)')
    now = int(time.time())
    payload = {'sub': tenant_id, 'iat': now, 'exp': now + JWT_TTL_SECONDS,
               'iss': 'app_client'}
    token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)
    session.query(Tenant).filter(Tenant.id == tenant_id).update(
        {'api_token_hash': token_hash(token),
         'api_token_created_at': datetime.now(timezone.utc).replace(tzinfo=None)},
        synchronize_session=False)
    return token, None


def _denied(reason, code=401):
    """Ответ об отказе. Причина короткая и без деталей разбора: сопоставление
    «аlog не тот» / «подпись не та» помогает подбирать токен."""
    return jsonify({'error': reason}), code


def _authenticate():
    """-> (tenant_id, None) либо (None, ответ). Никакого SQL до проверки заголовка."""
    header = request.headers.get('Authorization', '')
    if not header.strip():
        return None, _denied('требуется Authorization: Bearer <токен>')

    scheme, _, raw = header.partition(' ')
    token = raw.strip()
    if scheme.lower() != 'bearer' or not token:
        return None, _denied('ожидается Authorization: Bearer <токен>')

    if not JWT_SECRET:
        # Не задан секрет — выпускать и проверять токены нечем. Это поломка
        # конфигурации, а не вина клиента: 503, чтобы ротация токена не
        # выглядела способом починки.
        logger.error('JWT_SECRET пуст: API недоступен')
        return None, (jsonify({'error': 'API не настроен (JWT_SECRET)'}), 503)

    try:
        # algorithms списком: без этого PyJWT взял бы алгоритм из самого
        # токена, и подделка с alg=none прошла бы проверку.
        claims = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG],
                            options={'require': ['sub', 'exp']})
    except jwt.ExpiredSignatureError:
        return None, _denied('токен просрочен')
    except jwt.InvalidTokenError:
        return None, _denied('токен не прошёл проверку')

    tenant_id = (claims.get('sub') or '').strip()
    if not tenant_id:
        return None, _denied('в токене нет компании')

    with next(get_db()) as session:
        row = session.query(Tenant.api_token_hash).filter(
            Tenant.id == tenant_id).first()

    stored = row[0] if row else None
    if not stored or not hmac.compare_digest(stored, token_hash(token)):
        # Сюда же попадает ротация: старый токен остаётся криптографически
        # валидным, но его хэш больше не лежит в tenants — и он отклонён.
        # Именно так выполняется «один валидный токен в момент» (ТЗ п.20).
        return None, _denied('токен отозван или перевыпущен')

    return tenant_id, None


def require_jwt(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        tenant_id, err = _authenticate()
        if err is not None:
            return err
        g.api_tenant_id = tenant_id
        return view(*args, **kwargs)
    return wrapped


def _csv_response(text, filename):
    resp = make_response(text)
    resp.headers['Content-Type'] = 'text/csv; charset=utf-8'
    resp.headers['Content-Disposition'] = f'attachment; filename={filename}'
    return resp


def _wants_csv():
    """Accept: text/csv -> выгрузка, иначе JSON. Явно, а не через best_match:
    браузеры шлют «*/*», и без разбора заголовка человек получал бы JSON
    вместо файла, кликнув «Выгрузить CSV»."""
    accept = request.headers.get('Accept', '')
    if 'text/csv' in accept:
        return True
    if 'application/json' in accept:
        return False
    return request.args.get('format', '').lower() == 'csv'


def _clean_contact(raw, tenant_id, now):
    """Строка входящего массива -> значения для INSERT, либо None.

    Строки с битым телефоном отбрасываются, а не прерывают загрузку: приём
    10 000 контактов из чужой CRM, где 12 строк с мусором, не должен
    заканчиваться ничем. Именно поэтому в ответе есть skipped — одно число, а
    не «отчёт по строкам», который ТЗ п.14 прямо вычеркнул.
    """
    if not isinstance(raw, dict):
        return None
    phone = str(raw.get('phone') or '').strip()
    if not phone or len(phone) > 24 or not all(
            ch.isdigit() or ch in '+*#-.() ' for ch in phone):
        return None
    name = str(raw.get('name') or '').strip()[:200]
    ctype = str(raw.get('contact_type') or 'contact').strip()
    ctype = ctype if ctype in CONTACT_TYPES else 'contact'
    source = str(raw.get('source') or 'csv').strip()
    source = source if source in CONTACT_SOURCES else 'csv'
    owner = raw.get('owner_user_id')
    try:
        owner = int(owner) if owner not in (None, '') else None
    except (TypeError, ValueError):
        owner = None
    return {
        'tenant_id': tenant_id,
        'phone': phone,
        'name': name or phone,
        'email': (str(raw.get('email')).strip()[:200]
                  if raw.get('email') else None),
        'tags': (str(raw.get('tags')).strip()[:255]
                 if raw.get('tags') else None),
        'contact_type': ctype,
        'owner_user_id': owner,
        'source': source,
        'created_at': now,
        'updated_at': now,
    }


@api_bp.route('/api/v1/contacts', methods=['POST'])
@require_jwt
def api_contacts_import():
    """Загрузка контактов массивом JSON. Дедуп по (tenant_id, phone).

    UPSERT, а не «вставили сколько смогли»: повторный импорт того же файла не
    должен удваивать строки, иначе через месяц справочник клиента непригоден.
    """
    tenant_id = g.api_tenant_id
    body = request.get_json(silent=True)
    if body is None:
        return jsonify({'error': 'ожидается JSON-массив'}), 400
    if isinstance(body, dict):
        # Разрешаем и {"contacts": [...]}: многие выгружаются именно так.
        body = body.get('contacts')
    if not isinstance(body, list):
        return jsonify({'error': 'ожидается JSON-массив'}), 400
    if not body:
        return jsonify({'inserted': 0, 'updated': 0, 'skipped': 0}), 200
    if len(body) > API_MAX_ROWS:
        return jsonify({'error': f'слишком большой массив: {len(body)} '
                                 f'(максимум {API_MAX_ROWS})'}), 413

    now = datetime.now().replace(microsecond=0)
    rows, skipped = [], 0
    for raw in body:
        row = _clean_contact(raw, tenant_id, now)
        if row is None:
            skipped += 1
        else:
            rows.append(row)

    if not rows:
        return jsonify({'inserted': 0, 'updated': 0, 'skipped': skipped}), 200

    with next(get_db()) as session:
        inserted = _upsert_contacts(session, rows)
        session.commit()
    updated = len(rows) - inserted
    logger.info(f'API contacts tenant={tenant_id}: новых {inserted}, '
                f'обновлено {updated}, пропущено {skipped}')
    return jsonify({'inserted': inserted, 'updated': updated,
                    'skipped': skipped}), 200



def _upsert_contacts(session, rows):
    """Пачками по API_CHUNK. Возвращает число НОВЫХ строк — точное.

    Считать новых по rowcount нельзя. На INSERT ... ON DUPLICATE KEY UPDATE
    MariaDB отдаёт 1 для вставки, 2 для изменения и 0 для строки, которая не
    изменилась вовсе. Формула вида «2*len - rowcount» на повторной загрузке
    того же файла выдала бы вдвое больше новых контактов, чем появилось, и
    клиент, сверяющий ответ с COUNT(*), три дня искал бы, где потерялись строки.

    Поэтому существующие номера выбираются отдельно. Запрос идёт покрывающим
    индексом uq_tc_tenant_phone (tenant_id, phone) и стоит один проход по чанку,
    чего с запасом хватает под «10 000 контактов < 30 сек» (ТЗ п.20).

    Дубликаты внутри одного запроса считаются один раз: если в присланном
    массиве номер встречается дважды, новым он является один раз.
    """
    inserted = 0
    for start in range(0, len(rows), API_CHUNK):
        chunk = rows[start:start + API_CHUNK]
        tenant_id = chunk[0]['tenant_id']
        phones = [r['phone'] for r in chunk]
        known = {p for (p,) in session.query(Contact.phone).filter(
            Contact.tenant_id == tenant_id,
            Contact.phone.in_(phones)).all()}

        stmt = mysql_insert(Contact).values(chunk)
        stmt = stmt.on_duplicate_key_update(
            name=stmt.inserted.name,
            email=stmt.inserted.email,
            tags=stmt.inserted.tags,
            contact_type=stmt.inserted.contact_type,
            owner_user_id=stmt.inserted.owner_user_id,
            source=stmt.inserted.source,
            updated_at=stmt.inserted.updated_at,
        )
        session.execute(stmt)
        inserted += len({p for p in phones if p not in known})
    return inserted


@api_bp.route('/api/v1/contacts', methods=['GET'])
@require_jwt
def api_contacts_export():
    """Выгрузка контактов. Accept: text/csv -> CSV с contact_type, иначе JSON."""
    tenant_id = g.api_tenant_id
    ctype = request.args.get('contact_type') or None
    search = request.args.get('search') or None
    as_csv = _wants_csv()

    with next(get_db()) as session:
        if as_csv:
            text, count = contacts_csv(session, tenant_id,
                                       contact_type=ctype, search=search)
        else:
            q = session.query(Contact).filter(Contact.tenant_id == tenant_id)
            if ctype:
                q = q.filter(Contact.contact_type == ctype)
            if search:
                like = f'%{search}%'
                q = q.filter((Contact.phone.like(like)) |
                             (Contact.name.like(like)))
            data = [{'id': c.id, 'phone': c.phone, 'name': c.name,
                     'email': c.email, 'tags': c.tags,
                     'contact_type': c.contact_type, 'source': c.source,
                     'owner_user_id': c.owner_user_id,
                     'created_at': c.created_at.isoformat() if c.created_at else None}
                    for c in q.order_by(Contact.id).all()]
            count = len(data)

    if as_csv:
        return _csv_response(text, 'contacts.csv')
    return jsonify({'contacts': data, 'count': count}), 200


@api_bp.route('/api/v1/calls', methods=['GET'])
@require_jwt
def api_calls_export():
    """Журнал звонков компании. Те же колонки, что у кнопки «Выгрузить CSV»."""
    tenant_id = g.api_tenant_id
    filters = {
        'status': request.args.get('status') or None,
        'missed_only': request.args.get('missed', '').lower() in ('1', 'true', 'yes'),
        'contact_id': None,
    }
    raw_contact = request.args.get('contact_id')
    if raw_contact:
        try:
            filters['contact_id'] = int(raw_contact)
        except ValueError:
            return jsonify({'error': 'contact_id должен быть числом'}), 400
    as_csv = _wants_csv()

    with next(get_db()) as session:
        if as_csv:
            text, count = calls_csv(session, tenant_id, **filters)
        else:
            try:
                limit = min(max(int(request.args.get('limit', 50)), 1), 1000)
                offset = max(int(request.args.get('offset', 0)), 0)
            except ValueError:
                return jsonify({'error': 'limit/offset должны быть числами'}), 400
            rows = (calls_select(session, tenant_id, **filters)
                    .order_by(Call.call_start.desc()).limit(limit).offset(offset)
                    .all())
            data = []
            for call, cname, ctype, category, summary, _text in rows:
                data.append({
                    'id': call.id,
                    'call_start': call.call_start.isoformat() if call.call_start else None,
                    'call_end': call.call_end.isoformat() if call.call_end else None,
                    'duration': (int((call.call_end - call.call_start).total_seconds())
                                 if call.call_start and call.call_end else None),
                    'caller': call.caller,
                    'callee': call.callee,
                    'contact_id': call.contact_id,
                    'contact_name': cname,
                    'contact_type': ctype,
                    'status': call.call_status,
                    'category': category,
                    'summary': summary,
                    'record_file': call.record_file,
                    'transcription_status': call.transcription_status,
                })
            count = len(data)

    if as_csv:
        return _csv_response(text, 'calls.csv')
    return jsonify({'calls': data, 'count': count}), 200

