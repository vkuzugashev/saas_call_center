"""Сырой AMI: получает ли Asterisk-менеджер события вообще.

Нужно отличить «app_ami не слушает» от «Asterisk не шлёт»: heartbeat app_ami
показывает ami_connected=true, но last_event=0.0 при реально прошедшем звонке.
"""
import socket
import subprocess
import threading
import time

HOST, PORT = 'localhost', 5038
USER, SECRET = 'managerami', 'mysecret'


def originate():
    time.sleep(3)
    subprocess.run(['docker', 'exec', 'scc-asterisk', 'asterisk', '-rx',
                    'channel originate PJSIP/live-93bd63-2001 extension '
                    '79991234567 in tenant-internal'],
                   capture_output=True, text=True)
    print('   originate отправлен')


s = socket.create_connection((HOST, PORT), timeout=10)
buf = b''
t0 = time.time()
welcome = s.recv(4096)
print('приветствие:', welcome.decode(errors='replace').strip())
s.sendall(f'Action: Login\r\nUsername: {USER}\r\nSecret: {SECRET}\r\n'
          f'Events: on\r\n\r\n'.encode())
time.sleep(1)
print('ответ на login:', s.recv(65536).decode(errors='replace').strip()[:200])

threading.Thread(target=originate, daemon=True).start()

seen = []
s.settimeout(20)
while time.time() - t0 < 25:
    try:
        buf += s.recv(65536)
    except socket.timeout:
        break
    while b'\r\n\r\n' in buf:
        msg, buf = buf.split(b'\r\n\r\n', 1)
        head = [l for l in msg.decode(errors='replace').split('\r\n')
                if l.lower().startswith('event:')]
        if head:
            seen.append(head[0].split(':', 1)[1].strip())
            print('   СОБЫТИЕ:', head[0].strip())

print(f'--- итого событий: {len(seen)} ---')
print('   уникальные:', sorted(set(seen)))
