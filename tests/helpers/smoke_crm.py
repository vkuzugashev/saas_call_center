"""Smoke: parse+render шаблонов CRM-фичи (admin/crm.html, settings/crm.html,
settings/settings.html после h1→h2) + статические якоря nav (base.html/admin.html).
Как var/smoke_admin_style.py — parse+render без живого app. Служебный.

Запуск: py -3 var/smoke_crm.py
"""
import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'services', 'app'))

from jinja2 import Environment, FileSystemLoader, select_autoescape  # noqa: E402

TPL = os.path.join(ROOT, 'services', 'app', 'templates')
env = Environment(loader=FileSystemLoader(TPL), autoescape=select_autoescape(['html', 'xml']))
env.globals['url_for'] = lambda ep, **kw: f"/{ep}"
env.globals['panel_for'] = lambda ep, **kw: f"/panel/{ep}"
env.globals['current_user'] = SimpleNamespace(is_authenticated=True, is_admin=1, tenant_id='demo')
env.globals['platform_admin'] = True
env.globals['modules'] = {'MOD_STATISTIC': True}
env.globals['get_flashed_messages'] = lambda *a, **k: []
env.globals['request'] = SimpleNamespace(args=SimpleNamespace(get=lambda *a, **k: None),
                                         form=SimpleNamespace(get=lambda *a, **k: None),
                                         url_root='http://localhost/')


def render(name, ctx):
    return env.get_template(name).render(**ctx)


fails = []

def check(name, ctx):
    try:
        out = render(name, ctx)
        print('OK  ', name, len(out))
        return out
    except Exception as e:
        fails.append(name)
        print('FAIL', name, '->', repr(e))
        return ''


# admin/crm.html — пустой каталог и каталог с seed-дефами
check('admin/crm.html', dict(rows=[], platform_admin=True))
seed_defs = [
    SimpleNamespace(id=1, crm_type='bitrix24', label='Bitrix24', variables=[
        {'name': 'domain', 'label': 'Домен', 'type': 'text', 'secret': 0},
        {'name': 'user_id', 'label': 'ID пользователя', 'type': 'text', 'secret': 0},
        {'name': 'webhook_code', 'label': 'Код вебхука', 'type': 'text', 'secret': 1}]),
    SimpleNamespace(id=2, crm_type='amoCRM', label='amoCRM', variables=[
        {'name': 'subdomain', 'label': 'Поддомен', 'type': 'text', 'secret': 0},
        {'name': 'client_id', 'label': 'Client ID', 'type': 'text', 'secret': 0},
        {'name': 'client_secret', 'label': 'Client Secret', 'type': 'text', 'secret': 1},
        {'name': 'redirect_uri', 'label': 'Redirect URI', 'type': 'text', 'secret': 0}]),
]
seed_tuples = [
    ('bitrix24', 'Bitrix24', [
        {'name': 'domain', 'label': 'Домен', 'type': 'text', 'secret': 0},
        {'name': 'user_id', 'label': 'ID пользователя', 'type': 'text', 'secret': 0},
        {'name': 'webhook_code', 'label': 'Код вебхука', 'type': 'text', 'secret': 1}]),
    ('amoCRM', 'amoCRM', [
        {'name': 'subdomain', 'label': 'Поддомен', 'type': 'text', 'secret': 0},
        {'name': 'client_id', 'label': 'Client ID', 'type': 'text', 'secret': 0},
        {'name': 'client_secret', 'label': 'Client Secret', 'type': 'text', 'secret': 1},
        {'name': 'redirect_uri', 'label': 'Redirect URI', 'type': 'text', 'secret': 0}]),
]
out_crm_admin = check('admin/crm.html', dict(rows=seed_defs, platform_admin=True))
assert 'bitrix24' in out_crm_admin and 'webhook_code' in out_crm_admin and 'Удалить' in out_crm_admin, 'admin/crm.html content'

# settings/crm.html — выбор bitrix24 с cfg, пустой выбор, не-админ
out1 = check('settings/crm.html', dict(catalog=seed_tuples, crm_type='bitrix24',
                                      cfg={'domain': 'b24-xxx.bitrix24.ru', 'user_id': '1', 'webhook_code': 'abc'},
                                      is_admin=True))
assert 'bitrix24' in out1 and 'webhook_code' in out1 and 'собрать webhook URL' in out1, 'settings/crm.html bitrix24'
out2 = check('settings/crm.html', dict(catalog=seed_tuples, crm_type='', cfg={}, is_admin=True))
assert 'выключено' in out2, 'settings/crm.html off'
out3 = check('settings/crm.html', dict(catalog=seed_tuples, crm_type='amoCRM',
                                      cfg={'client_id': 'cid'}, is_admin=False))
assert 'Настраивать CRM может только администратор' in out3, 'settings/crm.html non-admin'

# settings/settings.html после h1→h2
out_s = check('settings/settings.html', dict(modules={}, services={}, overall='ok',
              tenant={'has_token': False, 'created_at': None},
              webhook={'url': '', 'ev_start': 1, 'ev_end': 1, 'ev_missed': 1, 'ev_lead': 1},
              new_token=None, is_admin=True, jwt_ready=True))
assert '<h2>Настройки системы</h2>' in out_s, 'settings.html h2'
assert 'Исходящий webhook' in out_s, 'settings.html webhook section'

# статические якоря nav
base = open(os.path.join(TPL, 'base.html'), encoding='utf-8').read()
assert "url_for('settings_bp.settings_crm')" in base, 'base.html CRM nav link'
assert "url_for('admin_bp.admin_crm')" not in base, 'base.html CRM nav: не зеркало /crm'
admin_html = open(os.path.join(TPL, 'admin', 'admin.html'), encoding='utf-8').read()
assert "admin_bp.admin_crm" in admin_html, 'admin.html CRM-каталог link'
assert 'Создать компанию' in admin_html, 'admin.html create form intact'

print('RESULT:', 'ALL OK' if not fails else 'FAIL ' + str(fails))
sys.exit(1 if fails else 0)
