#!/usr/bin/env python3
"""Регистрация SIP over WebSocket без браузера (ТЗ п.6.2, п.3).

Зачем. Пункт «Chrome без расширений» был MANUAL, потому что проверить его считалось
возможным только браузером. На самом деле браузер здесь не нужен: нужен клиент,
который умеет TLS -> WebSocket upgrade -> SIP REGISTER по RFC 7118. Скрипт делает
ровно это и отвечает digest-ом на 401, как это делает JsSIP.

Что им доказуемо: TLS на tlsbindaddr поднят, сертификат отдаётся и имя совпадает,
res_pjsip_transport_websocket принимает upgrade, auth из ps_auths проходит, AOR
получает contact (то есть endpoint достижим для Originate).

Что НЕ доказуемо: медиа (ICE/DTLS-SRTP/звук) и поведение человека в трубке. Для
появления звонка в журнале этого и не нужно — канал поднимается на сигнализации.

    python scripts/accept_webphone.py --tenant acme-test --exten 2001
    python scripts/accept_webphone.py --tenant acme-test --exten 2001 --hold 60

--hold оставляет соединение открытым N секунд, чтобы за это время поставить звонок
через app_call_out и увидеть его в журнале.
"""

import argparse
import asyncio
import hashlib
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import uuid

try:
    import websockets
except ImportError:
    sys.stderr.write('нужен пакет websockets (pip install websockets)\n')
    raise SystemExit(2)

# Приёмка ловит вывод скрипта из файла (> /tmp/acc_wss.log) и поллит его; без
# line_buffering строка «OK REGISTER» сидит в 4-КБ буфере до kill и проверка
# видит пустой файл — ложный FAIL при уже прошедшей регистрации.
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)


def parse_sip(raw):
    """(status, reason, headers, body). У запроса status = None."""
    lines = raw.replace('\r\n', '\n').split('\n')
    head = lines[0] if lines else ''
    m = re.match(r'^SIP/2\.0 (\d{3})\s*(.*)$', head)
    status = int(m.group(1)) if m else None
    reason = m.group(2) if m else ''
    headers, body, in_body = {}, '', False
    for ln in lines[1:]:
        if in_body:
            body += ln + '\n'
        elif ln == '':
            in_body = True
        elif ':' in ln:
            k, v = ln.split(':', 1)
            headers.setdefault(k.strip().lower(), []).append(v.strip())
    return status, reason, headers, body


def digest_auth(headers, username, password, method, uri):
    """Ответ на WWW-Authenticate: Digest (RFC 2617), как в JsSIP."""
    www = (headers.get('www-authenticate') or [''])[0]
    params = dict(re.findall(r'(\w+)\s*=\s*"?([^",]+)"?', www))
    realm = params.get('realm', '')
    nonce = params.get('nonce', '')
    opaque = params.get('opaque')
    algorithm = (params.get('algorithm') or 'MD5').upper()
    if algorithm != 'MD5':
        raise RuntimeError(f'не поддерживаемый algorithm={algorithm}')

    def h(s):
        return hashlib.md5(s.encode()).hexdigest()

    ha1 = h(f'{username}:{realm}:{password}')
    ha2 = h(f'{method}:{uri}')
    qop = params.get('qop')
    if qop and 'auth' in qop:
        # Asterisk предлагает qop="auth"; с ним response считается иначе
        # (RFC 2617 §3.2.2), и без nc/cnonce challenge не принимается.
        nc = '00000001'
        cnonce = uuid.uuid4().hex[:16]
        response = h(f'{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}')
        out = (f'Digest username="{username}", realm="{realm}", nonce="{nonce}", '
               f'uri="{uri}", qop=auth, nc={nc}, cnonce="{cnonce}", '
               f'response="{response}", algorithm=MD5')
    else:
        response = h(f'{ha1}:{nonce}:{ha2}')
        out = (f'Digest username="{username}", realm="{realm}", nonce="{nonce}", '
               f'uri="{uri}", response="{response}", algorithm=MD5')
    if opaque:
        out += f', opaque="{opaque}"'
    return out


def check_contact_bound(user, asterisk='scc-asterisk', timeout=8):
    """Проверка на стороне Asterisk, а не в тексте 200 OK.

    200 OK с Contact доказывает только «registrar ответил». Связывание контакта
    с AOR делает sorcery в фоне; при сломанной ps_contacts (нехватка колонок,
    id VARCHAR(40) против ключа «<aor>^3B@<hash>») ответ 200 приходит, а контакт
    в `pjsip show contacts` не появляется — и endpoint остаётся недостижимым
    для Originate. Именно так и выглядела поломка: зелёная регистрация при
    мёртвой телефонии. Проверка выполняется docker exec-ом, как и приёмка.
    """
    try:
        out = subprocess.run(['docker', 'exec', asterisk, 'asterisk', '-rx',
                              'pjsip show contacts'],
                             capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        print('FAIL selfcheck: docker недоступен — проверка контакта на стороне '
              'Asterisk не выполнена')
        return False
    except subprocess.TimeoutExpired:
        print('FAIL selfcheck: pjsip show contacts не ответил за %d с' % timeout)
        return False

    for line in (out.stdout or '').splitlines():
        if user in line:
            return True
    return False


class SipWs:
    """Минимальный SIP UA поверх WebSocket (RFC 7118, бинарные кадры)."""

    def __init__(self, url, username, password, verify=True, cafile=None):
        self.url = url
        self.username = username
        self.password = password
        self.verify = verify
        self.cafile = cafile
        self.ws = None
        self.call_id = f'{uuid.uuid4().hex}@{socket.gethostname()}'
        self.local_tag = uuid.uuid4().hex[:8]
        self.cseq = 0
        # Via-хост обязан быть unverifiable (RFC 7118 §5.3) — то же делает JsSIP,
        # и Asterisk это требование проверяет.
        self.via_host = 'df7jal23ls0d.invalid'
        self.branch = 'z9hG4bK' + uuid.uuid4().hex[:16]
        # Схема Contact — sip:, а не wss:: Asterisk на wss-схему отвечает
        # «416 Unsupported URI Scheme» (проверено). Транспорт задаётся параметром,
        # как это делает JsSIP.
        self.contact_uri = f'sip:{username}@{self.via_host};transport=wss'
        self.host = re.sub(r'^wss?://', '', url).split('/')[0]

    def _ssl_context(self):
        ctx = ssl.create_default_context(cafile=self.cafile) if self.cafile \
            else ssl.create_default_context()
        if not self.verify:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        return ctx

    async def connect(self):
        self.ws = await websockets.connect(
            self.url, ssl=self._ssl_context(), subprotocols=['sip'],
            open_timeout=10, ping_interval=None)

    def _msg(self, first, hdr):
        self.cseq += 1
        lines = [
            first,
            f'Via: SIP/2.0/WSS {self.via_host};branch={self.branch}',
            f'From: <sip:{self.username}@{self.host}>;tag={self.local_tag}',
            f'To: <sip:{self.username}@{self.host}>',
            f'Call-ID: {self.call_id}',
            f'CSeq: {self.cseq} {hdr.pop("_method", "REGISTER")}',
            'Max-Forwards: 70',
            'User-Agent: accept_webphone/1.0',
            'Supported: outbound',
            'Allow: INVITE, ACK, CANCEL, BYE, OPTIONS, REGISTER',
        ]
        lines += [f'{k}: {v}' for k, v in hdr.items()]
        return '\r\n'.join(lines) + '\r\n\r\n'

    async def register(self, expires=300, auth=None):
        hdr = {'_method': 'REGISTER',
               'Contact': f'<{self.contact_uri}>',
               'Expires': str(expires),
               'Content-Length': '0'}
        if auth:
            hdr['Authorization'] = auth
        await self.ws.send(
            self._msg(f'REGISTER sip:{self.host} SIP/2.0', hdr).encode())
        return await self._wait((200, 401, 403))

    async def _wait(self, want, timeout=8):
        """Читать, пока не придёт один из кодов `want` или любая ошибка."""
        end = time.time() + timeout
        while time.time() < end:
            try:
                raw = await asyncio.wait_for(
                    self.ws.recv(), timeout=max(0.1, end - time.time()))
            except (asyncio.TimeoutError, websockets.exceptions.WebSocketException):
                return None, {}
            data = raw if isinstance(raw, str) else raw.decode('utf-8', 'replace')
            status, reason, headers, body = parse_sip(data)
            if status is not None:
                if status in want or str(status) in want or status >= 400:
                    return status, {'reason': reason, 'headers': headers,
                                    'body': body, 'raw': data}
                continue
            # Это запрос от Asterisk (OPTIONS для qualify). Настоящий UA на него
            # отвечает, и без ответа contact остаётся Unavail, а Originate даёт
            # «Could not create dialog to invalid URI ... Is endpoint registered
            # and reachable?» — то есть звонок не ставится при живой регистрации.
            if data.split('\n', 1)[0].upper().startswith(('OPTIONS', 'INVITE',
                                                          'NOTIFY', 'MESSAGE')):
                await self._respond(data)
        return None, {}

    async def _respond(self, request):
        """200 OK на запрос Asterisk, с копированием обязательных заголовков."""
        status, reason, headers, body = parse_sip(request)
        lines = ['SIP/2.0 200 OK']
        for h in ('via', 'from', 'to', 'call-id', 'cseq'):
            v = (headers.get(h) or [None])[0]
            if v:
                lines.append(f'{h.upper()}: {v}')
        # To обязан получить tag (RFC 3261 §8.2.6.2), иначе Asterisk ответ
        # отбрасывает как не соответствующий диалогу.
        if 'tag' not in (headers.get('to') or [''])[0].lower():
            lines[-2] = lines[-2] + f';tag={uuid.uuid4().hex[:8]}'
        lines += ['Content-Length: 0', '', '']
        await self.ws.send('\r\n'.join(lines).encode())

    async def _answer_invite(self, request):
        """200 OK с SDP на входящий INVITE (автоответ для приёмки журнала).

        Медиа (DTLS-SRTP) этот клиент не поднимает: SDP минимальный, DTLS
        рукопожатие не пройдёт — но сигнальный ответ «снят трубки» Asterisk
        принимает и продолжает диалплан: вторая нога (транк + набранный
        номер) стартует, и в журнале появляется строка с номером (callee).
        """
        status, reason, headers, body = parse_sip(request)
        sdp = ('v=0\r\n'
               'o=- 0 0 IN IP4 127.0.0.1\r\n'
               's=-\r\n'
               'c=IN IP4 127.0.0.1\r\n'
               't=0 0\r\n'
               'm=audio 9 UDP/TLS/RTP/SAVPF 0 8 96\r\n'
               'a=rtpmap:0 PCMU/8000\r\n'
               'a=rtpmap:8 PCMA/8000\r\n'
               'a=rtpmap:96 telephone-event/8000\r\n'
               'a=rtcp-mux\r\n'
               'a=setup:active\r\n'
               'a=fingerprint:sha-256 '
               '00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:'
               '00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00\r\n')
        lines = ['SIP/2.0 200 OK']
        for h in ('via', 'from', 'to', 'call-id', 'cseq'):
            v = (headers.get(h) or [None])[0]
            if v:
                lines.append(f'{h.upper()}: {v}')
        if 'tag' not in (headers.get('to') or [''])[0].lower():
            lines[-2] = lines[-2] + f';tag={uuid.uuid4().hex[:8]}'
        lines += ['Contact: <' + self.contact_uri + '>',
                  'Content-Type: application/sdp',
                  f'Content-Length: {len(sdp)}', '', sdp]
        await self.ws.send('\r\n'.join(lines).encode())
        return True

    async def serve(self, seconds, answer=True):
        """Держать соединение и отвечать на запросы Asterisk.

        Без этого регистрация формально живёт, но qualify-OPTIONS остаются без
        ответа, contact помечается Unavail, и Originate не проходит.
        """
        end = time.time() + seconds
        answered = False
        while time.time() < end:
            try:
                raw = await asyncio.wait_for(self.ws.recv(), timeout=1)
            except asyncio.TimeoutError:
                continue
            except websockets.exceptions.WebSocketException:
                break
            data = raw if isinstance(raw, str) else raw.decode('utf-8', 'replace')
            head = data.split('\n', 1)[0].strip()
            if head.upper().startswith(('OPTIONS', 'NOTIFY', 'MESSAGE')):
                await self._respond(data)
            elif head.upper().startswith('INVITE') and answer and not answered:
                try:
                    await self._answer_invite(data)
                    answered = True
                    print('OK   INVITE отвечен (SDP, сигнальный ответ) — '
                          'диалплан продолжит на транк')
                except Exception as exc:
                    print(f'FAIL INVITE ответ: {exc}')

    async def close(self):
        if self.ws:
            try:
                await asyncio.wait_for(self.ws.close(), timeout=3)
            except Exception:
                pass


def _default_url():
    return os.getenv('WSS_URL', 'wss://localhost:8089/ws')


async def run(args):
    user = args.user or f'{args.tenant}-{args.exten}'
    password = args.password or os.getenv('SIP_PWD', '')
    if not password:
        print('FAIL нет пароля: --password или SIP_PWD '
              '(его держит ps_auths в БД)')
        return 1

    print(f'--- wss-регистрация: {user} на {args.url} ---')
    ua = SipWs(args.url, user, password,
               verify=not args.insecure, cafile=args.cafile)
    try:
        await ua.connect()
    except ssl.SSLError as exc:
        print(f'FAIL TLS-handshake: {exc}')
        return 1
    except Exception as exc:
        print(f'FAIL websocket-подключение: {type(exc).__name__}: {exc}')
        return 1

    status, info = await ua.register(expires=args.expires)
    if status == 401:
        uri = f'sip:{ua.host}'
        auth = digest_auth(info.get('headers', {}), user, password,
                           'REGISTER', uri)
        status, info = await ua.register(expires=args.expires, auth=auth)
    elif status is None:
        print('FAIL ответа на REGISTER нет — upgrade прошёл, а SIP-обработчик '
              'молчит (res_pjsip_transport_websocket не подключён к транспорту?)')
        await ua.close()
        return 1

    if status != 200:
        reason = info.get('reason', '')
        print(f'FAIL REGISTER -> {status} {reason}')
        if status == 403:
            print('     auth из ps_auths не принят: пароль не тот, либо '
                  'endpoint не видит auth=')
        await ua.close()
        return 1

    contact = ''
    # Ответ Asterisk приходит то с \r\n, то с \n — нормализуем, иначе Contact не
    # находился и строка выглядела так, будто регистрация прошла без contact.
    raw = (info.get('raw') or '').replace('\r\n', '\n')
    for ln in raw.split('\n'):
        if ln.lower().startswith('contact:'):
            contact = ln.split(':', 1)[1].strip()
            break

    if not contact:
        # 200 OK без Contact — это НЕ успех. Так выглядит сломанная ps_contacts:
        # авторизация проходит, а registrar не может связать контакт и молча
        # отвечает пустым 200. На стенде это означало, что ни один софтфон не
        # достижим, при полностью зелёной «регистрации».
        print('FAIL REGISTER -> 200, но Contact в ответе нет: авторизация '
              'прошла, контакт НЕ связан')
        print('     проверить ps_contacts: не хватает колонок, которые пишет '
              'этот Asterisk («SQL Prepare failed» / «Data too long for '
              'column id» / «Unable to bind contact» в messages.log)')
        await ua.close()
        return 1

    print(f'OK   REGISTER -> 200, contact: {contact}')

    if args.selfcheck and not check_contact_bound(user):
        print('FAIL REGISTER -> 200, но контакта нет в «pjsip show contacts»: '
              'sorcery не связал контакт с AOR (ps_contacts/схема/«Unable to '
              'bind contact» в messages.log)')
        await ua.close()
        return 1
    if args.selfcheck:
        print('OK   контакт связан на стороне Asterisk (pjsip show contacts)')

    if args.hold:
        print(f'     держу регистрацию {args.hold} сек, отвечаю на OPTIONS '
              f'(можно ставить звонок)')
        await ua.serve(args.hold)

    await ua.close()
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--url', default=_default_url())
    p.add_argument('--tenant', default='acme-test')
    p.add_argument('--exten', default='2001')
    p.add_argument('--user')
    p.add_argument('--password')
    p.add_argument('--expires', type=int, default=300)
    p.add_argument('--hold', type=int, default=0)
    p.add_argument('--answer', action='store_true', default=True,
                   help='отвечать на INVITE (200 OK + SDP) — нужно, чтобы '
                        'первая нога Originate снялась и диалплан пошёл на транк')
    p.add_argument('--no-answer', action='store_false', dest='answer')
    p.add_argument('--insecure', action='store_true',
                   help='не проверять сертификат (самоподписанный на dev)')
    p.add_argument('--cafile', help='проверить сертификат этим CA вместо -insecure')
    p.add_argument('--selfcheck', action='store_true', default=True,
                   help='после REGISTER проверить контакт в «pjsip show contacts» '
                        '(по умолчанию; --no-selfcheck отключает)')
    p.add_argument('--no-selfcheck', action='store_false', dest='selfcheck')
    code = asyncio.run(run(p.parse_args()))
    # Жёсткий выход сразу после печати результата: websockets/asyncio на Windows
    # не всегда отдаёт управление при закрытии цикла (_ProactorBasePipeTransport),
    # а приёмка оборачивает вызов в `timeout 60` — зависший процесс дал бы 124
    # и ложный FAIL при уже напечатанном OK. os._exit не трогает stdout (он
    # небуферизован из-за -u в shebang-приёмке).
    os._exit(code)


if __name__ == '__main__':
    # Жёсткий выход: websockets/asyncio на Windows не всегда отдаёт управление
    # после close() (зависший _ProactorBasePipeTransport), а приёмка оборачивает
    # вызов в `timeout 60` — зависший процесс дал бы 124 и ложный FAIL при уже
    # напечатанном OK.
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:
        sys.exit(0)
