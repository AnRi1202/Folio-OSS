"""Reading intent, timezone boundaries, retries and automatic observations."""
import tempfile, unittest, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from library import Library
import reading


class ReadingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.lib = Library(self.tmp.name)
        self.lib.x("insert into items(id,key,title) values(1,'synthetic','Synthetic Paper')")
    def tearDown(self):
        self.lib.db.close(); self.tmp.cleanup()
    def test_date_precision_and_retry(self):
        b = dict(kind='finished', original='昨日読んだ', occurred_at='2026-10-29', precision='date', request_id='one')
        a = reading.add(self.lib, 1, b)
        self.assertEqual(a, reading.add(self.lib, 1, b))
        self.assertEqual(a['occurred_at'], '2026-10-29')
        with self.assertRaises(ValueError): reading.add(self.lib, 1, dict(b, original='違う発言'))
        self.assertEqual(len(reading.activity(self.lib, day='2026-10-29')['events']), 1)
    def test_japan_midnight(self):
        reading.add(self.lib, 1, dict(kind='planned', original='読む', occurred_at='2026-10-29T15:32:00+00:00'))
        self.assertEqual(len(reading.activity(self.lib, day='2026-10-30')['events']), 1)
        self.assertEqual(len(reading.activity(self.lib, day='2026-10-29')['events']), 0)
    def test_observations_never_finish(self):
        self.lib.update(1, {'opened': True})
        self.lib.add_annotation(1, {'page': 0, 'rects': [[0,0,1,1]]})
        self.assertEqual({e['kind'] for e in reading.activity(self.lib)['events']}, {'opened','highlighted'})
        with self.assertRaises(ValueError): reading.add(self.lib, 1, {'kind': 'opened', 'original': 'fake'})
    def test_validation(self):
        for extra in ({'occurred_at':'yesterday'}, {'occurred_at':'2026-10-30T12:00:00'}, {'timezone':'fake'}, {'due_date':'tomorrow'}, {'original':''}):
            with self.assertRaises(ValueError): reading.add(self.lib, 1, dict({'kind':'finished','original':'読んだ'}, **extra))
        with self.assertRaises(KeyError): reading.add(self.lib, 99, {'kind':'planned','original':'読む'})
    def test_finish_button(self):
        self.lib.update(1, {'opened': True})
        self.lib.add_annotation(1, {'page': 0, 'rects': [[0,0,1,1]]})
        self.assertFalse(reading.finished(self.lib, 1)['finished'])
        press = {'occurred_at': '2026-10-30T15:30:00.250+00:00', 'request_id': 'press-1'}
        s = reading.press(self.lib, 1, press)
        e = s['event']
        self.assertTrue(s['created'] and s['finished']); self.assertEqual(s['local_date'], '2026-10-31')
        self.assertEqual((e['kind'], e['source'], e['original'], e['precision'], e['timezone'], e['occurred_at']),
                         ('finished', 'folio-ui', '読み終えたボタン', 'instant', 'Asia/Tokyo', press['occurred_at']))
        finishes = lambda: [x for x in reading.activity(self.lib, 1)['events'] if x['kind'] == 'finished']
        # retry of the same press, and a second press from another tab, add nothing
        self.assertFalse(reading.press(self.lib, 1, press)['created'])
        self.assertFalse(reading.press(self.lib, 1, {'request_id': 'press-2'})['created'])
        self.assertEqual(len(finishes()), 1)
        # retraction is appended; the finished row stays and 'cancelled' keeps meaning a cancelled plan
        u = reading.press(self.lib, 1, {'occurred_at': '2026-10-31T10:00:00+09:00', 'request_id': 'undo-1'}, finish=False)
        self.assertTrue(u['created']); self.assertFalse(u['finished']); self.assertIsNone(u['local_date'])
        latest = reading.activity(self.lib, 1)['events'][0]
        self.assertEqual((latest['kind'], latest['source']), ('finish_retracted', 'folio-ui'))
        self.assertIn(f'#{e["id"]}', latest['original'])
        self.assertEqual(len(finishes()), 1)
        self.assertFalse(reading.press(self.lib, 1, {'request_id': 'undo-2'}, finish=False)['created'])
        # a late retry of the first press does not resurrect or duplicate it
        late = reading.press(self.lib, 1, press)
        self.assertFalse(late['created'] or late['finished']); self.assertEqual(len(finishes()), 1)
        again = reading.press(self.lib, 1, {'request_id': 'press-3'})
        self.assertTrue(again['created']); self.assertNotEqual(again['event']['id'], e['id'])
        # an explicit date-only claim from a bot also counts as finished
        reading.press(self.lib, 1, {'request_id': 'undo-3'}, finish=False)
        reading.add(self.lib, 1, dict(kind='finished', original='昨日読んだ', occurred_at='2026-10-29', precision='date', source='grok-local'))
        self.assertEqual(reading.finished(self.lib, 1)['local_date'], '2026-10-29')
        reading.add(self.lib, 1, dict(kind='cancelled', original='予定取消'))
        self.assertTrue(reading.finished(self.lib, 1)['finished'])
        self.assertIs(self.lib.items(query='Synthetic')[0]['finished'], True)
    def test_finish_button_validation(self):
        with self.assertRaises(ValueError): reading.press(self.lib, 1, {'occurred_at': '2026-10-31T10:00:00'})
        with self.assertRaises(ValueError): reading.press(self.lib, 1, {'request_id': ''})
        with self.assertRaises(KeyError): reading.press(self.lib, 99, {})
        with self.assertRaises(ValueError): reading.finished(self.lib, 1, 'fake')
        self.assertEqual(reading.activity(self.lib, 1)['events'], [])
    def test_purge_keeps_history_without_item(self):
        reading.add(self.lib, 1, {'kind':'finished','original':'読んだ'})
        self.lib.update(1, {'deleted': True})
        self.lib.purge(1)
        self.assertIsNone(reading.activity(self.lib)['events'][0]['item_id'])
    def test_authenticated_http_round_trip(self):
        import app, threading, urllib.request, urllib.error, json
        old = app.LIB; app.LIB = self.lib
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        url = f'http://127.0.0.1:{server.server_port}/api/reading'
        try:
            body = json.dumps({'item_id':1,'kind':'finished','original':'昨日読んだ','occurred_at':'2026-10-29','precision':'date'}).encode()
            req = urllib.request.Request(url, data=body, headers={'Content-Type':'application/json'})
            with self.assertRaises(urllib.error.HTTPError) as error: urllib.request.urlopen(req)
            self.assertEqual(error.exception.code, 403)
            req.add_header('X-Session-Token', app.TOKEN)
            with urllib.request.urlopen(req) as r: self.assertEqual(json.load(r)['precision'], 'date')
            req = urllib.request.Request(url+'?date=2026-10-29', headers={'X-Session-Token':app.TOKEN})
            with urllib.request.urlopen(req) as r: self.assertEqual(len(json.load(r)['events']), 1)
        finally:
            server.shutdown(); server.server_close(); thread.join(); app.LIB = old
    def test_finish_button_http(self):
        import app, threading, urllib.request, urllib.error, json
        old = app.LIB; app.LIB = self.lib
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        base = f'http://127.0.0.1:{server.server_port}/api'
        def call(path, body=None, **headers):
            req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                         headers={'Content-Type': 'application/json', 'X-Session-Token': app.TOKEN, **headers})
            with urllib.request.urlopen(req) as r: return json.load(r)
        try:
            self.assertFalse(call('/reading/status?item=1')['finished'])
            self.assertIs(call('/items')[0]['finished'], False)
            press = {'item_id': 1, 'occurred_at': '2026-10-31T09:15:00.000+09:00', 'request_id': 'folio-ui-http'}
            for headers in ({'X-Session-Token': ''}, {'Origin': 'http://evil.example'}):
                with self.assertRaises(urllib.error.HTTPError) as error: call('/reading/finish', press, **headers)
                self.assertEqual(error.exception.code, 403)
            self.assertFalse(call('/reading/status?item=1')['finished'])
            s = call('/reading/finish', press)
            self.assertTrue(s['created']); self.assertEqual(s['local_date'], '2026-10-31')
            self.assertIs(call('/items')[0]['finished'], True)
            self.assertFalse(call('/reading/finish', press)['created'])
            self.assertEqual(call('/reading/status?item=1')['event']['id'], s['event']['id'])
            self.assertFalse(call('/reading/unfinish', {'item_id': 1, 'request_id': 'folio-ui-undo'})['finished'])
            self.assertIs(call('/items')[0]['finished'], False)
            self.assertEqual([e['kind'] for e in call('/reading?item=1')['events']], ['finish_retracted', 'finished'])
            with self.assertRaises(urllib.error.HTTPError) as error: call('/reading/status?item=99')
            self.assertEqual(error.exception.code, 404)
        finally:
            server.shutdown(); server.server_close(); thread.join(); app.LIB = old
