"""Проба AMI-клиента той же библиотекой, которой пользуется app_ami.

Нужно разделить «Asterisk не шлёт» (уже опровергнуто сырым сокетом) и
«asterisk-ami не доставляет колбэку».
"""
import subprocess
import sys
import threading
import time

from asterisk.ami import AMIClient, AutoReconnect

host = sys.argv[1] if len(sys.argv) > 1 else 'asterisk'
user = sys.argv[2] if len(sys.argv) > 2 else 'managerami'
pwd = sys.argv[3] if len(sys.argv) > 3 else 'mysecret'
WHITELIST = ['Newchannel', 'DialBegin', 'DialEnd', 'Hangup', 'VarSet', 'Reload']
seen = []
raw = []


def on_filtered(event, **kw):
    seen.append(event.name)
    print('БЕЛЫЙ СПИСОК:', event.name, flush=True)


def on_all(event, **kw):
    raw.append(event.name)


def noise():
    # Генерируем события, пока слушатель уже висит.
    time.sleep(2)
    for _ in range(3):
        subprocess.run(['docker', 'exec', 'scc-asterisk', 'asterisk', '-rx',
                        'channel originate PJSIP/live-93bd63-2001 extension '
                        '79991234567 in tenant-internal'],
                       capture_output=True, text=True)
        print('   originate отправлен', flush=True)
        time.sleep(4)


c = AMIClient(address=host, port=5038, timeout=30, encoding='ascii')
AutoReconnect(c)
c.add_event_listener(on_all)
c.add_event_listener(on_filtered, white_list=WHITELIST)
fut = c.login(username=user, secret=pwd)
print('login:', fut.response, flush=True)
threading.Thread(target=noise, daemon=True).start()
time.sleep(18)
print('без фильтра:', raw, flush=True)
print('с белым списком:', seen, flush=True)
sys.exit(0)

