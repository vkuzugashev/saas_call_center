"""Запуск консоли на хосте (без docker) против проброшенных mariadb/redis.

docker-compose использует services/.env как есть (DB_HOST=mariadb - имя в
docker-сети, на хосте не резолвится). Этот лаунчер грузит тот же .env, но
перебивает хостовые адреса (127.0.0.1:3306 / localhost:6379) и стартует app -
ровно тот приём, что доказан _debug_admin_tenant.py (DB: OK на 127.0.0.1:3306).

Запуск:  cd c:/workspace/saas_call_center/services/app
         python run_host.py            [--debug] [--no-db-init]

--debug        включить werkzeug reloader (по умолчанию выключен: 2 процесса,
               ~14% CPU на стенде при APP_FLASK_DEBUG=true по умолчанию).
--no-db-init   пропустить init_db() (если схема уже создана).
"""
import argparse
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Хостовые оверрайды ДО load_dotenv: .env (DB_HOST=mariadb - docker-имя) не
# должен перебить адреса проброшенных на хост контейнеров.
for _k, _v in {
    'DB_HOST': '127.0.0.1',
    'DB_PORT': '3306',
    'REDIS_HOST': 'localhost',
    'REDIS_PORT': '6379',
    'ASTERISK_HOST': '127.0.0.1',
}.items():
    os.environ[_k] = _v

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.env'), override=False)

if 'APP_FLASK_DEBUG' not in os.environ:
    os.environ['APP_FLASK_DEBUG'] = 'false'

from app import app  # noqa: E402
from models.model import init_db  # noqa: E402
from app import _heartbeat_loop  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--debug', action='store_true', help='включить werkzeug reloader')
    p.add_argument('--no-db-init', action='store_true', help='не выполнять init_db() на старте')
    args = p.parse_args()
    if args.debug:
        os.environ['APP_FLASK_DEBUG'] = 'true'
    debug = os.environ['APP_FLASK_DEBUG'].lower() in ('true', '1', 't', 'y', 'yes')
    print('run_host: DB_HOST=%s REDIS_HOST=%s APP_FLASK_DEBUG=%s' % (os.environ.get('DB_HOST'), os.environ.get('REDIS_HOST'), debug))
    if not args.no_db_init:
        init_db()
    threading.Thread(target=_heartbeat_loop, daemon=True).start()
    app.run(host=os.getenv('APP_LISTEN_HOST'), port=5000, debug=debug)


if __name__ == '__main__':
    main()