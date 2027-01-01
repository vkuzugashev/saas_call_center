import requests, traceback
try:
    s = requests.Session()
    r = s.post('http://localhost:5000/login',
               data={'username': 'acceptance-acme-test@example.test', 'password': 'Secret123!'},
               timeout=30, allow_redirects=False)
    open(r'var/login_resp.html', 'w', encoding='utf-8', errors='replace').write(r.text)
    print('login_status', r.status_code)
    # find the exception line
    import re
    m = re.search(r'<p class="errormsg">([^<]+)</p>', r.text)
    print('errormsg:', m.group(1) if m else 'none')
    for mm in re.finditer(r'/app/[a-z_/]+\.py",\s*line (\d+)', r.text):
        pass
    frames = re.findall(r'File "([^"]+)",\s*line (\d+),\s*in ([^\n<]+)', r.text)
    print('frames:', frames[:8])
except Exception as e:
    print('SCRIPT_ERR', repr(e))
    traceback.print_exc()