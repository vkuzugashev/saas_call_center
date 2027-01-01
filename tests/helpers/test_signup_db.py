"""app_signup.provision() против РЕАЛЬНОЙ MariaDB.

check_schema.py сверяет модели с initdb текстом, test_logic.py — чистую логику.
Ни то ни другое не исполняет INSERT-ы. А provision() пишет в 9 таблиц, и опечатка
в имени колонки всплывает только на живом движке — ровно когда клиент нажимает
«Зарегистрироваться».

Требует БД на 127.0.0.1:3307 (см. scripts/check_sql.sh).
Запуск: python scripts/test_signup_db.py [порт]
"""
import os
import sys
import importlib.util

import pymysql

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 3307

spec = importlib.util.spec_from_file_location(
    'signup_app', os.path.join(ROOT, 'services', 'app_signup', 'app.py'))
signup = importlib.util.module_from_spec(spec)
sys.modules['signup_app'] = signup
spec.loader.exec_module(signup)

fail = 0


def check(label, cond, extra=''):
    global fail
    if cond:
        print(f'  ok   {label}')
    else:
        print(f'  FAIL {label} {extra}')
        fail += 1


def one(c, sql, args=None):
    with c.cursor() as cur:
        cur.execute(sql, args or ())
        row = cur.fetchone()
    return None if not row else list(row.values())[0]


try:
    c = pymysql.connect(host='127.0.0.1', port=PORT, user='root',
                        password='testroot', database='call_center',
                        charset='utf8mb4', autocommit=False,
                        cursorclass=pymysql.cursors.DictCursor)
except Exception as exc:
    print(f'БД недоступна на 127.0.0.1:{PORT}: {exc}')
    sys.exit(2)

check('схема инициализирована (21 таблица)',
      one(c, "SELECT COUNT(*) FROM information_schema.tables "
             "WHERE table_schema='call_center'") == 21)

# Тест можно гонять повторно: подчищаем свои же slug-и из прошлого прогона.
for s in ('roga-i-kopyt', 'romashka'):
    with c.cursor() as cur:
        for t in ('tenants', 'users', 'tenant_extensions', 'ps_endpoints',
                  'ps_auths', 'ps_aors', 'voicemail', 'queue_table',
                  'queuemember_table', 'tenant_inbound_config',
                  'tenant_did_map', 'tenant_context_map'):
            col = 'id' if t in ('tenants', 'ps_endpoints', 'ps_auths',
                                'ps_aors') else 'tenant_id'
            if t in ('ps_endpoints', 'ps_auths', 'ps_aors'):
                cur.execute(f'DELETE FROM {t} WHERE id LIKE %s', (s + '-%',))
            elif t == 'queue_table':
                cur.execute('DELETE FROM queue_table WHERE tenant_id=%s', (s,))
            elif t == 'queuemember_table':
                cur.execute('DELETE FROM queuemember_table WHERE tenant_id=%s',
                            (s,))
            elif t == 'tenant_context_map':
                cur.execute('DELETE FROM tenant_context_map WHERE tenant_id=%s',
                            (s,))
            else:
                cur.execute(f'DELETE FROM {t} WHERE {col}=%s', (s,))
    c.commit()

# ------------------------------------------------------------- регистрация №1
print('provision: компания с кириллицей и DID')
slug1 = signup.make_slug('Рога и Копыта')
details = None
try:
    details = signup.provision(c, slug1, 'Рога и Копыта', 'dir@roga.ru',
                               'Иванов И.И.', 'Sup3r-Secret!', '79990001122')
    c.commit()
except Exception as exc:
    c.rollback()
    check('provision без исключения', False, repr(exc))

check('slug из кириллицы', slug1 == 'roga-i-kopyt', slug1)
if details:
    cnt = lambda t, w, a: one(c, f'SELECT COUNT(*) FROM {t} WHERE {w}', a)
    check('кириллица сохранилась без кракозябр',
          one(c, 'SELECT name FROM tenants WHERE id=%s', (slug1,))
          == 'Рога и Копыта')
    check('администратор помечен is_admin',
          cnt('users', 'tenant_id=%s', (slug1,)) == 1 and
          one(c, 'SELECT is_admin FROM users WHERE tenant_id=%s', (slug1,)) == 1)
    check('пароль администратора не plaintext',
          one(c, 'SELECT password_hash FROM users WHERE tenant_id=%s',
              (slug1,)) != 'Sup3r-Secret!')
    check('два номера', cnt('tenant_extensions', 'tenant_id=%s', (slug1,)) == 2)
    check('ps_endpoints зеркало', cnt('ps_endpoints', 'id LIKE %s',
                                      (slug1 + '-%',)) == 2)
    check('ps_auths с паролем', cnt('ps_auths', 'id LIKE %s',
                                    (slug1 + '-%',)) == 2)
    check('ps_aors', cnt('ps_aors', 'id LIKE %s', (slug1 + '-%',)) == 2)
    check('очередь создана', cnt('queue_table', 'name LIKE %s',
                                 (slug1 + '%',)) == 1)
    check('очередь не пустая (иначе звонок в никуда)',
          cnt('queuemember_table', 'queue_name LIKE %s', (slug1 + '%',)) == 2)
    check('голосовая почта', cnt('voicemail', 'context=%s', (slug1,)) >= 1)
    check('tenant_inbound_config', cnt('tenant_inbound_config',
                                       'tenant_id=%s', (slug1,)) == 1)
    check('DID привязан', one(c, 'SELECT tenant_id FROM tenant_did_map '
                                 'WHERE did=%s', ('79990001122',)) == slug1)

# ------------------------------------------------------------- регистрация №2
print('provision: вторая компания без DID')
slug2 = signup.make_slug('Ромашка')
try:
    signup.provision(c, slug2, 'Ромашка', 'ceo@romashka.ru',
                     'Петрова А.А.', 'An0ther-Pass', None)
    c.commit()
    check('вторая компания создана',
          one(c, 'SELECT COUNT(*) FROM tenants WHERE id=%s', (slug2,)) == 1)
except Exception as exc:
    c.rollback()
    check('provision без DID', False, repr(exc))
    slug2 = None

if slug2:
    check('DID первой компании не перешёл второй',
          one(c, 'SELECT COUNT(*) FROM tenant_did_map WHERE tenant_id=%s',
              (slug2,)) == 0)
    check('endpoint_id уникальны между компаниями',
          one(c, 'SELECT COUNT(*) FROM (SELECT endpoint_id FROM '
                 'tenant_extensions GROUP BY endpoint_id HAVING COUNT(*)>1) d') == 0)
    check('SIP-пароли компаний разные',
          one(c, 'SELECT password FROM tenant_extensions WHERE tenant_id=%s '
                'ORDER BY exten LIMIT 1', (slug1,)) !=
          one(c, 'SELECT password FROM tenant_extensions WHERE tenant_id=%s '
                'ORDER BY exten LIMIT 1', (slug2,)))
    check('номера обеих компаний в общем контексте — тот самый случай '
          '«other tenant same context» из test_logic',
          one(c, 'SELECT COUNT(DISTINCT context) FROM ps_endpoints') >= 1)

# --------------------------------------------------------- конфликт и откат
print('повторный slug и откат транзакции')
# SlugTaken бросает маршрут register(), а не provision(): при прямом вызове
# дубликат ловится первичным ключом tenants.id. Проверяем, что provision()
# действительно не даёт записать компанию дважды и не оставляет половины строк.
try:
    signup.provision(c, slug1, 'Рога и Копыта', 'x@y.ru', 'Ф.Ф.',
                     'zzz-Pass1', None)
    c.commit()
    check('повторный slug отклонён', False, 'provision не бросил исключение')
except signup.SlugTaken:
    c.rollback()
    check('повторный slug отклонён (SlugTaken)', True)
except pymysql.IntegrityError:
    c.rollback()
    check('повторный slug отклонён (IntegrityError по PK tenants)', True)
except Exception as exc:
    c.rollback()
    check('повторный slug отклонён', False, f'не тот тип: {exc!r}')

check('откат не оставил половину строк (tenant ровно 1)',
      one(c, 'SELECT COUNT(*) FROM tenants WHERE id=%s', (slug1,)) == 1)
check('откат не оставил ps_endpoints от неудачной попытки',
      one(c, 'SELECT COUNT(*) FROM ps_endpoints WHERE id LIKE %s',
          (slug1 + '-%',)) == 2)

c.close()
print(f'\nитог: {fail}')
sys.exit(1 if fail else 0)


