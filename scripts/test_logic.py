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


def load(name, relpath):
    """Оба сервиса называются app.py — обычный import вернул бы один из них."""
    spec = importlib.util.spec_from_file_location(name,
                                                  os.path.join(ROOT, relpath))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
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

print(f'\nПРОБЛЕМ: {fail}')
sys.exit(1 if fail else 0)
