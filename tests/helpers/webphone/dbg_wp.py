import asyncio
import subprocess
import sys

sys.path.insert(0, 'scripts')
from accept_webphone import SipWs, digest_auth  # noqa: E402

USER = 'acme-test-2001'
PWD = 'vgcPn3WyMcRMMPcg'


async def main():
    ua = SipWs('wss://localhost:8089/ws', USER, PWD, verify=False)
    await ua.connect()
    st, info = await ua.register()
    if st == 401:
        auth = digest_auth(info.get('headers', {}), USER, PWD,
                           'REGISTER', f'sip:{ua.host}')
        st, info = await ua.register(auth=auth)
    print('ОТВЕТ:', st)
    print('=== СЫРОЙ ОТВЕТ (repr) ===')
    print(repr(info.get('raw')))
    print('=== ЗАГОЛОВКИ ===')
    for k, v in (info.get('headers') or {}).items():
        print(f'  {k}: {v}')
    await asyncio.sleep(3)
    print('--- AOR через 3 сек, соединение открыто ---')
    out = subprocess.run(['docker', 'exec', 'scc-asterisk', 'asterisk', '-rx',
                          'pjsip show aor acme-test-2001'],
                         capture_output=True, text=True)
    print(out.stdout or out.stderr)
    await ua.close()


asyncio.run(main())
