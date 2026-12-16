"""Explicit live-service checks with synthetic PDFs only (not unittest discovery).
The synthetic library item is moved to trash and purged at the end.

Run: .venv/bin/python tests/verify_live.py [--ai]
Outputs stay in the user's private state directory; no token is printed.
"""
import argparse
import base64
import io
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pypdf import PdfReader
from PIL import Image, ImageChops
from test_workbench import fixture


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--ai', action='store_true')
    args = parser.parse_args()
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}'))
    url = (runtime / 'folio/url').read_text().strip()
    base, token = url.split('#')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    output = Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state')) / 'folio/verification'
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    output.chmod(0o700)

    def request(path, body=None, headers=None, expected=200, stream=False):
        h = {'X-Session-Token': token, 'Content-Type': 'application/pdf' if isinstance(body, bytes) else 'application/json', 'Origin': base.rstrip('/')}
        h.update(headers or {})
        data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
        req = urllib.request.Request(base + path, data=data, headers=h)
        try:
            with opener.open(req, timeout=115) as r:
                code, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            code, raw = e.code, e.read()
        assert code == expected, f'{path}: HTTP {code}, expected {expected}'
        return raw if body is None or stream else json.loads(raw)

    assert b'Folio' in request('')
    request('js/main.js'); request('js/reader.js'); request('style.css')
    original = fixture()
    (output / 'synthetic.pdf').write_bytes(base64.b64decode(original))
    def pdf(op, data=original, **fields):
        return request('api/pdf', {'op': op, 'pdf': data, **fields})
    for headers in ({'X-Session-Token': 'bad'}, {'Origin': 'https://evil.example'}, {'Host': 'evil.example'}):
        request('api/pdf', {'op': 'info', 'pdf': original}, headers, 403)
    request('', headers={'Host': 'evil.example'}, expected=403)
    assert pdf('info')['pages'] == 2
    merged = pdf('merge', extra=[original])['pdf']
    assert pdf('info', merged)['pages'] == 4
    selected = pdf('select', merged, pages=[3, 0, 2])['pdf']
    assert pdf('info', selected)['pages'] == 3
    rotated = pdf('rotate', selected)['pdf']
    assert PdfReader(io.BytesIO(base64.b64decode(rotated))).pages[0].rotation == 90
    note = pdf('note', rotated, rect=[.1, .3, 0, 0], text='日本語 検証')['pdf']
    assert '日本語 検証' in pdf('text', note)['text']
    before = Image.open(io.BytesIO(base64.b64decode(pdf('render', note)['image']))).convert('RGB')
    mark = pdf('highlight', note, rect=[.1, .1, .4, .1])['pdf']
    after_bytes = base64.b64decode(pdf('render', mark)['image'])
    after = Image.open(io.BytesIO(after_bytes)).convert('RGB')
    assert ImageChops.difference(before, after).getbbox(), 'Highlight must change rendered pixels'
    saved = pdf('select', mark, pages=[0, 1, 2])['pdf']
    saved_path = output / 'http-edited.pdf'
    saved_path.write_bytes(base64.b64decode(saved))
    reader = PdfReader(saved_path)
    assert len(reader.pages) == 3 and '日本語' in reader.pages[0].extract_text()
    (output / 'http-preview.png').write_bytes(after_bytes)
    flattened = pdf('flatten', saved)['pdf']
    assert not PdfReader(io.BytesIO(base64.b64decode(flattened))).pages[0].extract_text()
    request('api/pdf', {'op': 'select', 'pdf': original, 'pages': [-1]}, expected=400)
    from ocr_support import require_ocr, OCRUnavailable
    try:
        require_ocr()
    except OCRUnavailable:
        result = request('api/pdf', {'op': 'ocr', 'pdf': original}, expected=400)
        assert 'sudo apt install' in result['error']
        print('OCR: 未導入時のHTTPエラー・導入案内を確認（認識自体は未検証）')
    else:
        assert 'Alpha' in pdf('ocr')['text']
        print('OCR: 実認識成功')
    # Library: import -> render / text layer / refs / annotation / vocab -> chat -> purge
    item = request('api/import?name=verify.pdf', base64.b64decode(original))['id']
    try:
        assert request(f'api/items/{item}/page/0?scale=1.5').startswith(b'\x89PNG')
        layer = json.loads(request(f'api/items/{item}/text/0'))
        assert any('Alpha' in r['t'] for r in layer['runs']), 'text layer must contain synthetic text'
        assert json.loads(request('api/search?q=Beta'))
        request(f'api/items/{item}/annotations', {'page': 0, 'rects': [[40, 398, 140, 412]], 'text': 'Alpha', 'color': '#ffd400'})
        assert len(json.loads(request(f'api/items/{item}/annotations'))) == 1
        exported = request(f'api/items/{item}/export-annotated', {})['pdf']
        assert any(a.get_object()['/Subtype'] == '/Highlight' for a in PdfReader(io.BytesIO(base64.b64decode(exported))).pages[0]['/Annots'])
        vid = request('api/vocab', {'term': 'verificationword', 'context': 'Alpha secret 123', 'item_id': item, 'page': 0})['id']
        request(f'api/vocab/{vid}/delete', {})
        request('api/ai/chat', {'item_id': item, 'messages': [{'role': 'user', 'content': 'x'}]}, expected=400)
        if args.ai:
            raw = request('api/ai/chat', {'item_id': item, 'consent': True, 'messages': [{'role': 'user', 'content': '1ページ目のAlphaに続く数字だけ答えてください。'}]}, stream=True)
            events = [json.loads(l) for l in raw.decode().splitlines() if l.strip()]
            text = ''.join(e.get('text', '') for e in events)
            assert not any('error' in e for e in events) and '123' in text, 'AI must use the synthetic PDF text'
            print('AI: 合成PDFに基づく実推論（ストリーミング）成功（回答に123を確認）')
    finally:
        request(f'api/items/{item}', {'deleted': True}); request(f'api/items/{item}/purge', {})
    for path in output.iterdir():
        if path.is_file(): path.chmod(0o600)
    print('HTTP・認証拒否・結合・抽出・回転・日本語追加・ハイライト描画・PDF保存/再読込・画像化・ライブラリ取込/描画/テキスト層/注釈書き出し/単語: PASS')
    print('合成出力:', output)


if __name__ == '__main__':
    main()
