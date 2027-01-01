"""Проверка чистой логики app_signup и app_ami — без БД, Redis и Asterisk.

Зачем этот файл нужен. ТЗ п.12 называет риск «изоляция сломана молча», и
главный его источник — резолв tenant. В варианте «наполняет» у всех компаний
ОДИН контекст tenant-internal, поэтому наивный Context -> tenant_id даёт одну
компанию для всех: тестовый прогон «две компании, звонок у одной» на живом
стеке выглядит успешно до той поры, пока вторая компания не зарегистрирована.
Здесь эта проверка стоит дёшево и без Docker.

Запуск: make test   (или python scripts/test_logic.py)
"""
import os
import sys
import importlib.util

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load(name, relpath, package=False):
    """Оба сервиса называются app.py — обычный import вернул бы один из них.

    package=True — для сервисов с собственным пакетом models/ (app_new_call,
    app_db): каталог сервиса добавляется в sys.path, иначе их
    `from models.model import ...` падает с ModuleNotFoundError. Путь и кэш
    модулей возвращаются как были: без этого второй load() подхватил бы models
    первого сервиса и молча тестировал не ту схему.
    """
    path = os.path.join(ROOT, relpath)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    if not package:
        spec.loader.exec_module(mod)
        return mod

    def _model_keys():
        return [k for k in sys.modules if k == 'models' or k.startswith('models.')]

    svc_dir = os.path.dirname(path)
    saved_path = list(sys.path)
    saved_models = {k: sys.modules[k] for k in _model_keys()}
    for k in saved_models:
        del sys.modules[k]
    sys.path.insert(0, svc_dir)
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path[:] = saved_path
        for k in _model_keys():
            del sys.modules[k]
        sys.modules.update(saved_models)
    return mod


signup = load('signup_app', os.path.join('services', 'app_signup', 'app.py'))
ami = load('ami_app', os.path.join('services', 'app_ami', 'app.py'))

fail = 0



def eq(label, got, want):
    global fail
    if got != want:
        print(f'  FAIL {label}: got {got!r} want {want!r}')
        fail += 1
    else:
        print(f'  ok   {label}: {got!r}')


print('make_slug:')
eq('Рога и Копыта', signup.make_slug('Рога и Копыта'), 'roga-i-kopyt')
eq('Acme', signup.make_slug('Acme'), 'acme')
eq('ООО Ромашка', signup.make_slug('  ООО Ромашка  '), 'ooo-romashka')
eq('ООО "Ы Ъ"', signup.make_slug('ООО Ъ'), 'ooo')
eq('system reserved', signup.make_slug('system'), 'system-co')
eq('A-B Co.', signup.make_slug('A-B Co.'), 'a-b-co')

print('gen_sip_password:')
p = signup.gen_sip_password()
eq('len', len(p), 16)
eq('charset', all(c.isalnum() for c in p), True)
eq('unique', len({signup.gen_sip_password() for _ in range(50)}), 50)

print('validate:')
good = {'fio': 'Иванов И.И.', 'email': 'a@b.ru', 'company': 'Acme',
        'password': '12345678', 'did': '+74951234567'}
eq('all good', signup.validate(good), [])
eq('short pwd', bool(signup.validate({**good, 'password': '123'})), True)
eq('bad email', bool(signup.validate({**good, 'email': 'nope'})), True)
eq('bad did', bool(signup.validate({**good, 'did': 'abc'})), True)
eq('empty did ok', signup.validate({**good, 'did': ''}), [])
eq('cyrillic-only company',
   bool(signup.validate({**good, 'company': '!!!'})), True)

print('channel_endpoint (app_ami):')
eq('PJSIP with suffix', ami.channel_endpoint('PJSIP/acme-2001-00000009'),
   'acme-2001')
eq('PJSIP dashed slug', ami.channel_endpoint('PJSIP/roga-i-2001-000000ab'),
   'roga-i-2001')
eq('no suffix', ami.channel_endpoint('PJSIP/acme-2001'), 'acme-2001')
eq('Local channel', ami.channel_endpoint('Local/2001@tenant-in;1'), None)
eq('None', ami.channel_endpoint(None), None)

print('resolve_tenant:')
ami._maps.update({'ctx': {'internal': 'system'},
                  'did': {'74951234567': 'acme'},
                  'ep': {'acme-2001': 'acme', 'beta-2001': 'beta'},
                  'expires_at': 9e18})
eq('internal by endpoint',
   ami.resolve_tenant({'Context': 'tenant-internal', 'Exten': '2002',
                       'Channel': 'PJSIP/acme-2001-00000009'}), 'acme')
eq('other tenant same context',
   ami.resolve_tenant({'Context': 'tenant-internal', 'Exten': '2002',
                       'Channel': 'PJSIP/beta-2001-0000000a'}), 'beta')
eq('pstn by did',
   ami.resolve_tenant({'Context': 'from-pstn', 'Exten': '74951234567',
                       'Channel': 'PJSIP/mango-0000000b'}), 'acme')
eq('pstn unknown did -> ep fallback',
   ami.resolve_tenant({'Context': 'from-pstn', 'Exten': '79999999999',
                       'Channel': 'PJSIP/acme-2001-0000000c'}), 'acme')
eq('legacy context',
   ami.resolve_tenant({'Context': 'internal', 'Exten': '2001',
                       'Channel': 'SIP/foo-0000000d'}), 'system')
eq('nothing matches',
   ami.resolve_tenant({'Context': 'tenant-internal', 'Exten': '2002',
                       'Channel': 'PJSIP/unknown-9'}), None)
eq('counters unresolved grew', ami._counters['unresolved'] >= 1, True)

# ---------------------------------------------------------------- app_call
# Зачем этот блок. Два дефекта недели 3 не видны ни в схеме, ни в шаблонах:
# запись звонка клалась по Uniqueid второй ноги, а искалась по Linkedid первой
# (record_file не заполнялся никогда), и звонок терялся при исключении в
# обработчике из-за auto_ack. Здесь проигрывается РЕАЛЬНЫЙ порядок событий:
# MixMonitor включается Gosub(sub_record) до Dial(), поэтому VarSet приходит
# раньше DialBegin — запись обязана создаваться любым событием.
import json

print('app_call: ключ звонка, порядок событий, дедуп публикации')
call = load('call_app', os.path.join('services', 'app_call', 'app.py'))

eq('ключ = Linkedid, а не Uniqueid',
   call.call_key({'Uniqueid': 'acme-2001-00000002', 'Linkedid': '100.1'}), '100.1')
eq('ключ = Uniqueid, если Linkedid нет',
   call.call_key({'Uniqueid': '100.1'}), '100.1')
eq('uniqueid без 10 цифр не роняет обработчик',
   call.uniqueid_to_timestamp('0xdeadbeefcafe'), None)
eq('uniqueid старого формата читается',
   call.uniqueid_to_timestamp('1733923200.15'), 1733923200)

_store, _published = {}, []
call.redis_get = lambda k: _store.get(k)
call.redis_set = lambda k, v: _store.__setitem__(k, v)
call.redis_delete = lambda k: _store.pop(k, None)
call.store_to_queue = lambda c, **kw: _published.append(dict(c))


def ev(name, **params):
    call.event_parse_and_route(json.dumps({'event': name, 'params': params}))


ev('VarSet', Uniqueid='100.1', Linkedid='100.1',
   Variable='MIXMONITOR_FILENAME_SOX',
   Value='/var/spool/asterisk/recordings/acme/100.1.wav', tenant_id='acme')
ev('DialBegin', Uniqueid='100.2', Linkedid='100.1',
   CallerIDNum='79990001122', DialString='PJSIP/acme-2001',
   ChannelStateDesc='RINGING', Context='tenant-internal', tenant_id='acme')
ev('DialEnd', Uniqueid='100.2', Linkedid='100.1', DialStatus='ANSWER')
ev('Hangup', Uniqueid='100.2', Linkedid='100.1')
ev('Hangup', Uniqueid='100.1', Linkedid='100.1')

eq('опубликован ровно один звонок (два Hangup на цепочке)', len(_published), 1)
row = _published[0] if _published else {}
eq('record_file заполнен', bool(row.get('record_file')), True)
eq('record_file относительный, внутри каталога компании',
   (row.get('record_file') or '').startswith('/recordings/acme/'), True)
eq('tenant_id дошёл до calls', row.get('tenant_id'), 'acme')
eq('callee без префикса канала', row.get('callee'), 'acme-2001')
eq('call_start заполнен (NOT NULL, колонка партиции)', bool(row.get('start')), True)
eq('статус дошёл', row.get('call_status'), 'ANSWER')
eq('ключ снят из Redis после публикации', '100.1' in _store, False)

# Звонок, не дошедший до Dial (сбросили, пока играло приветствие): записи по
# этому ключу нет, второй Hangup не должен выдумать строку без tenant_id.
ev('Hangup', Uniqueid='999.9', Linkedid='999.9')
eq('висячий Hangup не породил второго звонка', len(_published), 1)

# ---------------------------------------------------------------- Правка В
# Пропущенный входящий: ТЗ п.9.2 требует ровно call_status='missed', а для
# исходящего важна ПРИЧИНА (NOANSWER/BUSY/CANCEL) — оператору надо видеть,
# почему не дозвонились. Разные semantics у одного поля, и проверяется именно
# граница между ними.
print('app_call: пропущенный входящий vs причина неудозвона исходящего')

_store.clear()
_published.clear()
ev('DialBegin', Uniqueid='200.1', Linkedid='200.1', CallerIDNum='79990003344',
   DialString='PJSIP/acme-2001', ChannelStateDesc='RINGING',
   Context='from-pstn', tenant_id='acme')
ev('DialEnd', Uniqueid='200.1', Linkedid='200.1', DialStatus='NOANSWER')
ev('Hangup', Uniqueid='200.1', Linkedid='200.1')
eq('входящий определён по контексту from-pstn',
   _published and _published[0].get('direction'), 'inbound')
eq('входящий без ответа -> missed',
   _published and _published[0].get('call_status'), 'missed')

_store.clear()
_published.clear()
ev('DialBegin', Uniqueid='300.1', Linkedid='300.1', CallerIDNum='100',
   DialString='PJSIP/79990005566', ChannelStateDesc='RINGING',
   Context='tenant-internal', tenant_id='acme')
ev('DialEnd', Uniqueid='300.1', Linkedid='300.1', DialStatus='BUSY')
ev('Hangup', Uniqueid='300.1', Linkedid='300.1')
eq('исходящий остаётся исходящим',
   _published and _published[0].get('direction'), 'outbound')
eq('исходящий сохраняет причину, а не missed',
   _published and _published[0].get('call_status'), 'BUSY')

# ---------------------------------------------------------------- Правка Г
print('app_new_call: исходящий webhook (URL пустой -> ни одного POST)')
import asyncio
import time as _time

nc = load('nc_app', os.path.join('services', 'app_new_call', 'app.py'),
          package=True)

_posts = []


def _fake_post(url, payload):
    _posts.append((url, payload))
    return 200


nc._post = _fake_post
# Настройки заводятся в кэше напрямую: _deliver читает их через
# _load_webhook_config, а гонять ради теста настоящую БД не нужно.
_fresh = _time.time() + 600
_all_on = {'ev_start': 1, 'ev_end': 1, 'ev_missed': 1, 'ev_lead': 1}
nc._webhook_cache['on'] = (dict(url='http://crm/hook', **_all_on), _fresh)
nc._webhook_cache['nourl'] = (dict(url='', **_all_on), _fresh)
nc._webhook_cache['off'] = (dict(url='http://crm/hook', ev_start=0, ev_end=0,
                                 ev_missed=0, ev_lead=0), _fresh)

asyncio.run(nc._deliver(('on', 'call_start', {'caller': '79990003344'})))
eq('настроенный URL -> POST ушёл', len(_posts), 1)
eq('event и tenant_id в теле',
   (_posts[0][1].get('event'), _posts[0][1].get('tenant_id')),
   ('call_start', 'on'))
eq('счётчик webhook_sent вырос', nc._counters['webhook_sent'], 1)

asyncio.run(nc._deliver(('nourl', 'call_start', {})))
eq('пустой URL -> ни одного POST (ТЗ п.9.4)', len(_posts), 1)

asyncio.run(nc._deliver(('off', 'missed', {})))
eq('выключенная галочка события -> POST не слан', len(_posts), 1)

# Значение None в кэше = «строки в tenant_webhook нет» (кэш хранит и отсутствие
# настройки). Без этого кейс лез бы в настоящую БД и ждал таймаут соединения.
nc._webhook_cache['none'] = (None, _fresh)
asyncio.run(nc._deliver(('none', 'call_start', {})))
eq('tenant без строки в tenant_webhook -> POST не слан', len(_posts), 1)

# ------------------------------------------------ статические грабли (не логика)
# Два класса багов, которые живый стек НЕ ловит, потому что для них нужно
# открыть именно эту страницу либо вызвать именно эту ручку:
#
#   1) Импорт, затенённый определением того же имени. Так /calls/log и /report
#      падали в 500: `def tenant_filter(query)` переопределял импортированный
#      `tenant_filter(query, column)`, и тело звало саму себя с двумя
#      аргументами -> TypeError. Таблица в базе при этом цела и журнал есть.
#
#   2) Колонка есть в схеме, но нет в модели. Так весь API п.9.5 отвечал 500:
#      mysql_insert(Contact).values(...) падает на «Unconsumed column names:
#      created_at», хотя CREATE TABLE её объявляет.
#
# Проверка дешёвая и не требует ни Docker, ни БД.
import ast
import re


def _module_names(tree):
    """(импортированные имена, имена объявленные на уровне модуля)."""
    imported, defined = set(), set()
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                imported.add(a.asname or a.name.split('.')[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                               ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    defined.add(t.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defined.add(node.target.id)
    return imported, defined


def _service_sources():
    base = os.path.join(ROOT, 'services')
    for svc in sorted(os.listdir(base)):
        svc_dir = os.path.join(base, svc)
        if not os.path.isdir(svc_dir):
            continue
        for sub in ('', 'pages', 'models'):
            d = os.path.join(svc_dir, sub)
            if not os.path.isdir(d):
                continue
            for fn in sorted(os.listdir(d)):
                if fn.endswith('.py'):
                    fp = os.path.join(d, fn)
                    yield os.path.relpath(fp, ROOT), open(
                        fp, encoding='utf-8').read()


shadowed = []
for rel, src in _service_sources():
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        shadowed.append(f'{rel} не разбирается: {exc}')
        continue
    for name in sorted(_module_names(tree)[0] & _module_names(tree)[1]):
        shadowed.append(f'{rel}: {name}')
eq('нет импорта, затенённого своим def/class/присваиванием', shadowed, [])

# get_db() был генератором без @contextmanager — `with get_db() as session:`
# падало TypeError на первом обращении (экраны «Транки», «Входящий звонок»,
# «Веб-телефон» отвечали 500). Теперь get_db в models/model.py оформлен как
# @contextmanager и `with get_db()` легален, поэтому гейт перевёрнут: он
# следит, чтобы декоратор не потерялся (иначе все `with get_db()` снова 500).
_model_src = open(os.path.join('services', 'app', 'models', 'model.py'),
                  encoding='utf-8').read()
_m = re.search(r'@contextmanager\s*\ndef get_db\(\)', _model_src)
eq('models.model.get_db оформлен как @contextmanager (иначе with get_db() 500)',
   [1] if _m else [], [1])

# 1c) Обращение к атрибуту ORM-объекта вне блока его сессии.
#     Session.close() выбрасывает экземпляры из сессии. Дальнейшее чтение
#     погасшего после commit атрибута — DetachedInstanceError (так падал
#     /trunks/add), а запись в detach-нутый объект и commit — молчаливая потеря
#     данных: экран рапортовал «успешно отредактировано», показывая новое имя из
#     памяти процесса, пока в базе оставалось старое (проверено живьём на
#     /call_categories/edit). Ни 500, ни исключения — только потери.
detached = []
for rel, src in _service_sources():
    if not rel.startswith(os.path.join('services', 'app', 'pages')):
        continue
    tree = ast.parse(src)
    for fn in [n for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        scopes = []
        for node in ast.walk(fn):
            if not isinstance(node, ast.With):
                continue
            for item in node.items:
                if isinstance(item.optional_vars, ast.Name):
                    name = item.optional_vars.id
                    body = ast.dump(ast.Module(body=node.body, type_ignores=[]))
                    if f"id='{name}'" in body:
                        scopes.append((name, node.body[0].lineno,
                                       node.body[-1].end_lineno))
        orm = set()
        for node in ast.walk(fn):
            if not getattr(node, 'lineno', 0) or not scopes:
                continue
            if not any(a <= node.lineno <= b for _, a, b in scopes):
                continue
            if isinstance(node, ast.Assign):
                src_dump = ast.dump(node.value)
                if any(f"id='{n}'" in src_dump for n, _, _ in scopes) and any(
                        c in src_dump for c in
                        ("attr='query'", "attr='get'", "attr='scalar'",
                         "attr='first'", "attr='all'")):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            orm.add(t.id)
            if isinstance(node, ast.For) and isinstance(node.target, ast.Name):
                if any(f"id='{n}'" in ast.dump(node.iter) for n, _, _ in scopes):
                    orm.add(node.target.id)
        # Переменные, полученные ИЗ orm-списка, наследуют его природу: `for e in
        # exts` и `[e.exten for e in exts]` дают тот же detach-нутый объект. Без
        # этого гейт не видит обращений в comprehension — а именно так читается
        # список номеров для click-to-call.
        changed = True
        while changed:
            changed = False
            for node in ast.walk(fn):
                tgt = it = None
                if isinstance(node, ast.For) and isinstance(node.target, ast.Name):
                    tgt, it = node.target.id, node.iter
                elif (isinstance(node, ast.comprehension)
                        and isinstance(node.target, ast.Name)):
                    tgt, it = node.target.id, node.iter
                if (tgt and tgt not in orm and isinstance(it, ast.Name)
                        and it.id in orm):
                    orm.add(tgt)
                    changed = True
        # commit гасит все атрибуты (expire_on_commit=True), и чтение после
        # закрытия блока даёт DetachedInstanceError. Без commit значения остаются
        # загруженными в объекте, и чтение снаружи безопасно — помечать такое
        # ошибкой означало бы завалить приёмку ложняками. Запись же опасна всегда:
        # detach-нутый объект не состоит в сессии, commit его не увидит, и
        # правка потеряется молча (так и было с категориями).
        has_commit = any(
            isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == 'commit' and isinstance(n.func.value, ast.Name)
            and n.func.value.id in [s[0] for s in scopes]
            and any(a <= n.lineno <= b for _, a, b in scopes)
            for n in ast.walk(fn))
        for node in ast.walk(fn):
            if (isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id in orm
                    and not any(a <= node.lineno <= b for _, a, b in scopes)):
                if isinstance(node.ctx, ast.Store):
                    detached.append(f'{rel}:{node.lineno} ЗАПИСЬ в '
                                    f'{node.value.id}.{node.attr} вне сессии')
                elif has_commit:
                    detached.append(f'{rel}:{node.lineno} чтение '
                                    f'{node.value.id}.{node.attr} после commit '
                                    f'вне сессии')
eq('нет обращений к ORM-объектам вне блока их сессии', detached, [])

# Самопроверка детектора. Проверка, которая не умеет краснеть, и есть ложная
# зелёность, поэтому детектор прогоняется на заведомо сломанном образце.
# Образец синтетический, а не «возьми из истории»: тот же HEAD через час после
# фикса уже ничего не содержит, и проверка молча стала бы вечной ложью.
_BROKEN = '''
from pages.auth import tenant_filter


def tenant_filter(query):
    return tenant_filter(query, Call.tenant_id)
'''
eq('детектор находит затенение на заведомо сломанном образце',
   _module_names(ast.parse(_BROKEN))[0] & _module_names(ast.parse(_BROKEN))[1],
   {'tenant_filter'})


def _sql_columns(sql, table):
    m = re.search(rf'CREATE TABLE {re.escape(table)} \((.*?)\n\)', sql, re.S)
    if not m:
        return None
    skip = ('PRIMARY', 'UNIQUE', 'KEY', 'INDEX', 'CONSTRAINT', 'FOREIGN', 'CHECK')
    cols = []
    for line in m.group(1).splitlines():
        line = line.strip().rstrip(',')
        if not line or line.startswith('--'):
            continue
        first = line.split()[0].strip('`').upper()
        if first in skip:
            continue
        cols.append(line.split()[0].strip('`'))
    return cols


def _class_columns(tree, cls):
    """Имена колонок класса + колонок базового класса, только если он Base.

    AsteriskBase и LogBase updated_at не дают: у ps_* её нет в схеме, и
    раздавать её «на всякий случай» означало бы пропускать опечатку в этом имени.
    """
    cols = set()
    bases = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            bases = {getattr(b, 'id', None) for b in node.bases}
            for st in node.body:
                if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                    cols.add(st.target.id)
    if 'Base' in bases:
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == 'Base':
                for st in node.body:
                    if (isinstance(st, ast.AnnAssign)
                            and isinstance(st.target, ast.Name)):
                        cols.add(st.target.id)
    return cols


def _tablename(tree, cls):
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for st in node.body:
                if (isinstance(st, ast.Assign)
                        and isinstance(st.targets[0], ast.Name)
                        and st.targets[0].id == '__tablename__'
                        and isinstance(st.value, ast.Constant)):
                    return st.value.value
    return None


_model_src = open(os.path.join(ROOT, 'services', 'app', 'models',
                               'model.py'), encoding='utf-8').read()
_model_tree = ast.parse(_model_src)
_model_classes = [n.name for n in _model_tree.body if isinstance(n, ast.ClassDef)
                  and _tablename(_model_tree, n.name)]

# 1) Страница обращается к Contact.<что-то>, чего в модели нет. Ровно так и
#    выглядела поломка: csvout и api читали c.created_at, а колонки в классе не
#    было. Проверяется по всем страницам сразу, а не списком «на глаз»: список
#    устарел бы в тот день, когда кто-то добавит поле.
used = {}
for rel, src in _service_sources():
    if not rel.startswith(os.path.join('services', 'app', 'pages')):
        continue
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id in _model_classes
                and not node.attr.startswith('_')):
            used.setdefault(node.value.id, set()).add(node.attr)

dangling = []
for cls, attrs in sorted(used.items()):
    cols = _class_columns(_model_tree, cls)
    for attr in sorted(attrs - cols):
        dangling.append(f'{cls}.{attr}')
eq('страницы не обращаются к колонке, которой нет в модели', dangling, [])

# 1b) Конструктор модели с именованным аргументом, которого в модели нет.
#     Так падал экран «Транки»: PJSIPAor(default_expiration=120) — колонка есть
#     в схеме Asterisk и её пишет app_signup, но в классе её не объявили, и
#     SQLAlchemy кидает TypeError ещё до обращения к базе. Атрибуты класса
#     проверялись выше, а конструктор — нет.
ctor_bad = []
for rel, src in _service_sources():
    if not rel.startswith(os.path.join('services', 'app', 'pages')):
        continue
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in _model_classes):
            cols = _class_columns(_model_tree, node.func.id)
            for kw in node.keywords:
                if kw.arg and kw.arg not in cols:
                    ctor_bad.append(f'{rel}:{node.lineno} {node.func.id}({kw.arg})')
eq('конструкторы моделей не используют не объявленных колонок', ctor_bad, [])

# 2) Обратное: всё, что модель объявляет, обязано быть в схеме. Опечатка в
#    имени колонки иначе всплывёт как 500 на первом же запросе к таблице.
#    updated_at из исключения убрана: её даёт только Base, а AsteriskBase и
#    LogBase — нет, так что ложных срабатываний ждать неоткуда.
_saas = open(os.path.join(ROOT, 'services', 'mariadb', 'initdb',
                          '02-saas.sql'), encoding='utf-8').read()
invented = []
for cls in _model_classes:
    table = _tablename(_model_tree, cls)
    schema = _sql_columns(_saas, table)
    if schema is None:
        continue      # таблица не из 02-saas.sql: схема Asterisk, users и т.п.
    for col in sorted(_class_columns(_model_tree, cls) - set(schema)):
        invented.append(f'{table}.{col}')
eq('модель не выдумывает колонок, которых нет в схеме', invented, [])

# 3) Шаблоны. Ошибка Jinja — это 500 на экране, а не ошибка сборки: контейнер
#    соберётся, сервис станет healthy, а страница упадёт при первом открытии.
#    Разбираем все шаблоны консоли и проверяем, что extends ссылается на файл,
#    который действительно лежит в template-каталоге.
from jinja2 import Environment, FileSystemLoader

_tpl_root = os.path.join(ROOT, 'services', 'app', 'templates')
_env = Environment(loader=FileSystemLoader(_tpl_root))
broken_tpl, missing_parent = [], []
for dirpath, _dirs, filenames in os.walk(_tpl_root):
    for fn in sorted(filenames):
        if not fn.endswith('.html'):
            continue
        fp = os.path.join(dirpath, fn)
        rel = os.path.relpath(fp, _tpl_root).replace(os.sep, '/')
        src = open(fp, encoding='utf-8').read()
        try:
            _env.parse(src, filename=rel)
        except Exception as exc:
            broken_tpl.append(f'{rel}: {exc}')
            continue
        parent = re.search(r"{%\s*extends\s+['\"]([^'\"]+)['\"]", src)
        if parent and not os.path.exists(
                os.path.join(_tpl_root, parent.group(1))):
            missing_parent.append(f'{rel} -> {parent.group(1)}')

eq('все шаблоны консоли разбираются', broken_tpl, [])
eq('extends ссылается на существующий шаблон', missing_parent, [])

print(f'\nПРОБЛЕМ: {fail}')
sys.exit(1 if fail else 0)

