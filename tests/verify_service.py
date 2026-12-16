"""Explicit stop/start verification. Closes current browser sessions."""
import base64
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.request

root = Path(__file__).resolve().parents[1]
runtime = Path(os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')) / 'folio'
url_file = runtime / 'url'
old_url = url_file.read_text().strip()
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

subprocess.run([str(root / 'service.sh'), 'stop'], check=True)
assert not url_file.exists(), 'Stopped service must remove the session URL'
try:
    opener.open(old_url.split('#')[0], timeout=2)
except urllib.error.URLError:
    pass
else:
    raise AssertionError('HTTP still running after stop')
subprocess.run([str(root / 'service.sh'), 'start'], check=True)
for _ in range(50):
    if url_file.exists(): break
    time.sleep(.1)
url = url_file.read_text().strip()
assert url != old_url, 'Session token must change on restart'
base, token = url.split('#')
assert opener.open(base, timeout=5).status == 200
import sys
sys.path.insert(0, str(root / 'tests'))
from test_workbench import fixture
for session, expected in ((old_url.split('#')[1], 403), (token, 200)):
    req = urllib.request.Request(base+'api/pdf', data=json.dumps({'op':'info','pdf':fixture()}).encode(), headers={'X-Session-Token':session,'Origin':base.rstrip('/'),'Content-Type':'application/json'})
    try:
        response = opener.open(req, timeout=10)
        assert response.status == expected
    except urllib.error.HTTPError as e:
        assert e.code == expected
state = Path(os.environ.get('XDG_STATE_HOME', Path.home()/'.local/state')) / 'folio'
config = Path(os.environ.get('XDG_CONFIG_HOME', Path.home()/'.config')) / 'folio'
for p in (runtime, state, config): assert p.stat().st_mode & 0o777 == 0o700
for p in (url_file, state/'app.log', config/'ai.env'): assert p.stat().st_mode & 0o777 == 0o600
log = (state/'app.log').read_text()
assert token not in log and old_url.split('#')[1] not in log
print('Service: 停止・HTTP停止・再起動・トークン更新/旧トークン拒否・権限・ログのトークン非出力 PASS')
