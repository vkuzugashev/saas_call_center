"""Приёмник исходящего webhook для живой проверки приёмки п.19.

Пишет каждый POST одной строкой в /tmp/hooks.jsonl и всегда отвечает 200 —
так видно и факт доставки, и тело. Запускается в контейнере на сети стека:

  docker run -d --name scc-hooktest --network scc_default \
    -v <repo>/var/hook_receiver.py:/tmp/h.py --entrypoint python \
    scc-app_new_call /tmp/h.py
"""
from http.server import BaseHTTPRequestHandler, HTTPServer

LOG = '/tmp/hooks.jsonl'


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def do_POST(self):
        n = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(n)
        with open(LOG, 'a') as f:
            f.write(body.decode('utf-8', 'replace') + '\n')
        payload = b'{"ok":true}'
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


HTTPServer(('0.0.0.0', 8099), Handler).serve_forever()
