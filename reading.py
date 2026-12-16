"""Reading events: explicit intentions and observed actions, with honest time precision."""
from datetime import datetime, date, timezone
from zoneinfo import ZoneInfo

SCHEMA = '''
create table if not exists reading_events(
 id integer primary key, item_id integer, kind text not null,
 occurred_at text not null, precision text not null, timezone text not null,
 recorded_at text not null, source text not null, original text not null default '',
 reason text not null default '', trigger_item_id integer, due_date text,
 request_id text unique);
create index if not exists reading_events_item on reading_events(item_id,id);
'''
FINISH_EVENT_KINDS = "('finished','finish_retracted')"
KINDS = {'planned', 'started', 'finished', 'question', 'cancelled', 'finish_retracted'}


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def add(lib, item_id, body, observed=False):
    lib.item(item_id)
    kind = body.get('kind')
    if kind not in (KINDS | {'opened', 'highlighted'} if observed else KINDS):
        raise ValueError('読書イベントの種類が不正です。')
    tz = str(body.get('timezone', 'Asia/Tokyo'))
    try: ZoneInfo(tz)
    except (ValueError, KeyError): raise ValueError('タイムゾーンが不正です。')
    precision = body.get('precision', 'instant')
    occurred = body.get('occurred_at') or timestamp()
    try:
        if precision == 'date': date.fromisoformat(occurred)
        elif precision == 'instant':
            if datetime.fromisoformat(occurred).utcoffset() is None: raise ValueError()
        else: raise ValueError()
        if body.get('due_date'): date.fromisoformat(body['due_date'])
    except (ValueError, TypeError): raise ValueError('日時はオフセット付きISO日時、日付はYYYY-MM-DDで指定してください。')
    if not observed and not str(body.get('original', '')).strip():
        raise ValueError('本人の元の発言を指定してください。')
    trigger = body.get('trigger_item_id')
    if trigger is not None: lib.item(int(trigger))
    source = 'folio' if observed else str(body.get('source', 'bot')).strip()
    if not source or len(source) > 100: raise ValueError('接続元を100文字以内で指定してください。')
    request_id = body.get('request_id')
    if request_id is not None and (not isinstance(request_id, str) or not 1 <= len(request_id) <= 200):
        raise ValueError('request_idが不正です。')
    values = (item_id, kind, occurred, precision, tz, source, str(body.get('original', ''))[:20000],
              str(body.get('reason', ''))[:5000], int(trigger) if trigger is not None else None, body.get('due_date'))
    with lib.lock:
        if request_id:
            old = lib.q('select * from reading_events where request_id=?', (request_id,))
            if old:
                fields = ('item_id','kind','occurred_at','precision','timezone','source','original','reason','trigger_item_id','due_date')
                # Retry with omitted occurrence time keeps the first server timestamp.
                compare = list(values)
                if not body.get('occurred_at'): compare[2] = old[0]['occurred_at']
                if tuple(old[0][k] for k in fields) != tuple(compare): raise ValueError('同じrequest_idに異なる内容は保存できません。')
                return old[0]
        cur = lib.x('insert into reading_events(item_id,kind,occurred_at,precision,timezone,recorded_at,source,original,reason,trigger_item_id,due_date,request_id) values(?,?,?,?,?,?,?,?,?,?,?,?)',
                    values[:5] + (timestamp(),) + values[5:] + (request_id,))
        return lib.q('select * from reading_events where id=?', (cur.lastrowid,))[0]


def local_day(row, zone):
    return row['occurred_at'] if row['precision'] == 'date' else datetime.fromisoformat(row['occurred_at']).astimezone(zone).date().isoformat()


def finished(lib, item_id, tz='Asia/Tokyo'):
    """The newest explicit finished event stands unless a later finish_retracted withdrew it (recording order).
    Openings and highlights never count."""
    try: zone = ZoneInfo(tz)
    except (ValueError, KeyError): raise ValueError('タイムゾーンが不正です。')
    lib.item(item_id)
    rows = lib.q(f"select * from reading_events where item_id=? and kind in {FINISH_EVENT_KINDS} order by id desc limit 1", (item_id,))
    event = rows[0] if rows and rows[0]['kind'] == 'finished' else None
    return {'item_id': item_id, 'finished': event is not None, 'event': event, 'local_date': local_day(event, zone) if event else None}


def press(lib, item_id, body, finish=True):
    """「読み終えた」/「読了を取り消す」ボタン。状態が既にそうなら何も足さない（二重押し・別タブ）。
    request_id は同じ押下の再送を重複させない。"""
    with lib.lock:
        state = finished(lib, item_id)
        if state['finished'] == finish: return dict(state, created=False)
        original = '読み終えたボタン' if finish else f'読了を取り消すボタン（読了イベント#{state["event"]["id"]}）'
        add(lib, item_id, {'kind': 'finished' if finish else 'finish_retracted', 'occurred_at': body.get('occurred_at'),
                           'precision': 'instant', 'timezone': 'Asia/Tokyo', 'source': 'folio-ui', 'original': original,
                           'request_id': body.get('request_id')})
        state = finished(lib, item_id)
        return dict(state, created=state['finished'] == finish)


def activity(lib, item_id=None, day=None, tz='Asia/Tokyo', limit=200):
    try:
        zone = ZoneInfo(tz)
        if day: date.fromisoformat(day)
    except (ValueError, KeyError): raise ValueError('日付またはタイムゾーンが不正です。')
    if item_id is not None: lib.item(item_id)
    where, args = (' and e.item_id=?', [item_id]) if item_id is not None else ('', [])
    rows = lib.q('select e.*,i.title from reading_events e left join items i on i.id=e.item_id where 1=1' + where + ' order by e.id desc', args)
    rows = [dict(r, local_date=local_day(r, zone)) for r in rows if not day or local_day(r, zone) == day]
    return {'timezone': tz, 'date': day, 'events': rows[:limit], 'truncated': len(rows) > limit,
            'notice': '閲覧・ハイライトは読了を意味しません。履歴は機能導入後から記録しています。'}
