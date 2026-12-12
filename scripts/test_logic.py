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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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

print(f'\nПРОБЛЕМ: {fail}')
sys.exit(1 if fail else 0)
