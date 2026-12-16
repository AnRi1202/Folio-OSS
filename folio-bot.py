#!/usr/bin/env python3
"""Local/SSH Bot gateway. No direct database access or token output."""
import argparse, json, os, sys, urllib.request, urllib.parse, urllib.error
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=['search', 'activity', 'record'])
    p.add_argument('--query', default='')
    p.add_argument('--item', type=int)
    p.add_argument('--date')
    a = p.parse_args()
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}'))
    url = (runtime / 'folio/url').read_text().strip()
    u = urllib.parse.urlsplit(url)
    if u.scheme != 'http' or u.hostname != '127.0.0.1' or not u.fragment:
        raise ValueError('Folioのローカル接続情報が不正です。')
    data = None
    if a.command == 'search':
        path = '/api/items?' + urllib.parse.urlencode({'q': a.query})
    elif a.command == 'activity':
        q = {'timezone': 'Asia/Tokyo'}
        if a.item is not None: q['item'] = a.item
        if a.date: q['date'] = a.date
        path = '/api/reading?' + urllib.parse.urlencode(q)
    else:
        body = json.load(sys.stdin)
        if not isinstance(body, dict): raise ValueError('JSONオブジェクトを標準入力で指定してください。')
        path = '/api/reading'; data = json.dumps(body, ensure_ascii=False).encode()
    req = urllib.request.Request(f'http://127.0.0.1:{u.port}{path}', data=data,
        headers={'X-Session-Token': u.fragment, 'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as r: result = json.load(r)
    except urllib.error.HTTPError as e:
        raise ValueError(f'Folioが操作を拒否しました（HTTP {e.code}）。') from None
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try: main()
    except (OSError, ValueError, KeyError) as e:
        print(str(e), file=sys.stderr); sys.exit(1)
