"""Приёмник-счётчик для приёмки ТЗ п.19 (исходящий webhook): 4 звонка -> 4 POST.

Запуск (хост, порт 9999, путь /hook — тот же URL, что accept_webhook.py):
    python var/webhook_sink.py
Консоль: POST /hook (событие) -> +1, тело в var/webhook_sink.log;
GET /count -> число POST; GET /reset -> сброс. Пустой URL у tenant -> 0 POST
(проверяется кодом app_new_call: _deliver не шлёт в пустоту, см. ТЗ п.9.4).
"""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG = os.path.join(BASE, 'var', 'webhook_sink.log')
COUNT = {'n': 0}
LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path.split('?')[0] == '/hook':
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length).decode('utf-8', 'replace')
            with LOCK:
                COUNT['n'] += 1
                with open(LOG, 'a', encoding='utf-8') as f:
                    f.write(json.dumps({'n': COUNT['n'], 'body': body[:400]}) + '\n')
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'ok')
        else:
            self.send_response(404)
            self.end_headers()

    def do_GET(self):
        if self.path.split('?')[0] == '/count':
            self.send_response(200)
            self.end_headers()
            self.wfile.write(str(COUNT['n']).encode())
        elif self.path.split('?')[0] == '/reset':
            with LOCK:
                COUNT['n'] = 0
                if os.path.exists(LOG):
                    os.remove(LOG)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'0')
        else:
            self.send_response(404)
            self.end_headers()


if __name__ == '__main__':
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    srv = ThreadingHTTPServer(('0.0.0.0', 9999), Handler)
    print('webhook sink on http://0.0.0.0:9999/hook (count=/count reset=/reset)')
    srv.serve_forever()

