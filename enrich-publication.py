#!/usr/bin/env python3
"""全アイテムの出版先・被引用数・著者所属を OpenAlex（必要時 Crossref）で補う。

既定はレポートのみ。--apply で空の掲載先／未取得の被引用数と所属の出典だけ保存（既存値は上書きしない）。
再開可能な checkpoint を --state に書く（権限 0600・タイトル等の本文は含めない）。
初回の DB 書き込み前に SQLite backup API で before.sqlite3 を取る。
外部通信は metadata.fetch 経由のみ（arXiv API は使わない）。シリアル実行・待機・429 は指数バックオフ、連続制限で停止。
"""
import argparse, json, os, sqlite3, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from library import Library
import metadata

STATE_DEFAULT = Path.home() / '.local/state/folio' / 'enrich-publication-20261029'
CHECKPOINT = 'checkpoint.json'
BACKUP = 'before.sqlite3'
PROGRESS_EVERY = 25
BASE_DELAY = 1.0
MAX_BACKOFF = 120
STOP_AFTER_RATE = 8
COOLDOWN_AFTER_STOP = 90


def load_checkpoint(path):
    if not path.exists():
        return {'version': 1, 'processed': {}, 'stats': _empty_stats(), 'backup': None, 'stopped': None, 'updated_at': None}
    data = json.loads(path.read_text())
    data.setdefault('processed', {}); data.setdefault('stats', _empty_stats())
    return data


def _empty_stats():
    return {'matched': 0, 'no_match': 0, 'ambiguous': 0, 'api_error': 0, 'skipped': 0,
            'venue_saved': 0, 'citations_saved': 0, 'affiliation_saved': 0, 'rate_limited_stops': 0}


def save_checkpoint(path, data):
    data['updated_at'] = time.time()
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
    tmp.chmod(0o600); tmp.replace(path); path.chmod(0o600)


def ensure_backup(lib, state_dir, ckpt):
    """Full SQLite backup before the first DB write. Reuses existing backup on resume."""
    if ckpt.get('backup'):
        p = Path(ckpt['backup'])
        if p.exists(): return p
    dest = state_dir / BACKUP
    if dest.exists():
        ckpt['backup'] = str(dest); return dest
    con = sqlite3.connect(dest)
    try: lib.db.backup(con)
    finally: con.close()
    dest.chmod(0o600)
    ckpt['backup'] = str(dest)
    return dest


def lookup(it, details_fn=None):
    """Conservative match; never sends PDF/body. Returns details dict with status."""
    details_fn = details_fn or metadata.publication_details
    title = (it.get('title') or '').strip()
    doi = (it.get('doi') or '').strip()
    if not title and not doi:
        return {'found': False, 'status': 'no_match', 'source': 'OpenAlex', 'authors': [], 'error': 'no_title_or_doi'}
    try:
        return details_fn(title, doi)
    except ValueError as e:
        return {'found': False, 'status': 'no_match', 'source': 'OpenAlex', 'authors': [], 'error': str(e)[:120]}


def would_save(it, details):
    """What apply_publication would change (for report / stats). Never invents PI/lab."""
    out = {'venue': False, 'citations': False, 'affiliations': False}
    if not details.get('found'): return out
    venue = (details.get('venue') or '').strip()
    cur = (it.get('venue') or '').strip()
    if details.get('published') and venue and cur.lower() in Library.ARXIV_VENUES:
        out['venue'] = True
    if isinstance(details.get('citations'), int) and it.get('cited_by') is None:
        out['citations'] = True
    authors = details.get('authors') or []
    if any((a.get('affiliations') or a.get('institutions')) for a in authors):
        out['affiliations'] = True
    return out


def process_one(lib, it, *, apply, state_dir, ckpt, backed_up):
    details = lookup(it)
    status = details.get('status') or ('matched' if details.get('found') else 'no_match')
    plan = would_save(it, details)
    entry = {
        'status': status,
        'error': 'rate_limited' if details.get('error') == 'rate_limited' else (details.get('error') or '')[:80],
        'venue': plan['venue'], 'citations': plan['citations'], 'affiliations': plan['affiliations'],
        'at': time.time(),
    }
    if status == 'api_error' and details.get('error') == 'rate_limited':
        return entry, details, backed_up, True
    if apply and status in ('matched', 'no_match', 'ambiguous'):
        if not backed_up:
            ensure_backup(lib, state_dir, ckpt); backed_up = True
        lib.apply_publication(it['id'], details)
        # Re-read what actually stuck (venue may already be set, etc.)
        after = lib.item(it['id'])
        entry['venue'] = bool(plan['venue'] and (after.get('venue') or '').strip() == (details.get('venue') or '').strip())
        entry['citations'] = bool(plan['citations'] and after.get('cited_by') is not None)
        entry['affiliations'] = bool(plan['affiliations'] and (after.get('extra') or {}).get('publication', {}).get('authors'))
    return entry, details, backed_up, False


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', type=Path, default=Path(os.environ.get('PDF_WORKBENCH_DATA') or Path.home() / '.local/share/folio'))
    p.add_argument('--state', type=Path, default=STATE_DEFAULT, help='checkpoint / backup 置き場（リポジトリ外）')
    p.add_argument('--apply', action='store_true')
    p.add_argument('--limit', type=int, default=0, help='処理件数上限（0=全件）。再開時は未処理から数える')
    p.add_argument('--delay', type=float, default=BASE_DELAY, help='リクエスト間の待機秒')
    p.add_argument('--force', action='store_true', help='checkpoint 済みも再処理')
    args = p.parse_args(); os.umask(0o077)
    args.state.mkdir(parents=True, exist_ok=True); os.chmod(args.state, 0o700)
    ckpt_path = args.state / CHECKPOINT
    ckpt = load_checkpoint(ckpt_path)
    lib = Library(args.data)
    rate_streak = 0
    backed_up = bool(ckpt.get('backup') and Path(ckpt['backup']).exists())
    try:
        ids = [r['id'] for r in lib.q('select id from items where deleted=0 order by id')]
        todo = [i for i in ids if args.force or str(i) not in ckpt['processed']]
        if args.limit: todo = todo[:args.limit]
        total = len(ids)
        print(f"enrich-publication: live={total} pending={len(todo)} apply={args.apply} state={args.state}", flush=True)
        if (ckpt.get('stopped') or {}).get('reason') == 'rate_limited' and todo:
            print(f"cooldown {COOLDOWN_AFTER_STOP}s after prior rate-limit stop", flush=True)
            time.sleep(COOLDOWN_AFTER_STOP)
            ckpt['stopped'] = None; save_checkpoint(ckpt_path, ckpt)
        processed_now = 0
        for item_id in todo:
            while True:
                it = lib.item(item_id)
                entry, details, backed_up, rate_hit = process_one(
                    lib, it, apply=args.apply, state_dir=args.state, ckpt=ckpt, backed_up=backed_up)
                if rate_hit:
                    rate_streak += 1
                    wait = min(MAX_BACKOFF, (2 ** rate_streak) * max(args.delay, 1.0))
                    print(f"rate-limit id={item_id} streak={rate_streak} sleep={wait:.1f}s", flush=True)
                    time.sleep(wait)
                    if rate_streak >= STOP_AFTER_RATE:
                        ckpt['stopped'] = {'reason': 'rate_limited', 'at': time.time(), 'last_id': item_id}
                        ckpt['stats']['rate_limited_stops'] = ckpt['stats'].get('rate_limited_stops', 0) + 1
                        save_checkpoint(ckpt_path, ckpt)
                        print('停止: OpenAlex/Crossref の連続レート制限。checkpoint を残して終了。', flush=True)
                        return 2
                    continue  # same item; do not mark processed
                break
            rate_streak = 0
            status = entry['status']
            if status in ckpt['stats']: ckpt['stats'][status] += 1
            else: ckpt['stats']['api_error'] += 1
            if entry.get('venue'): ckpt['stats']['venue_saved'] += 1
            if entry.get('citations'): ckpt['stats']['citations_saved'] += 1
            if entry.get('affiliations'): ckpt['stats']['affiliation_saved'] += 1
            ckpt['processed'][str(item_id)] = entry
            ckpt['stopped'] = None
            save_checkpoint(ckpt_path, ckpt)
            processed_now += 1
            if processed_now % PROGRESS_EVERY == 0 or processed_now == len(todo):
                s = ckpt['stats']
                print(
                    f"progress {len(ckpt['processed'])}/{total} "
                    f"matched={s['matched']} no_match={s['no_match']} ambiguous={s['ambiguous']} "
                    f"api_error={s['api_error']} venue+={s['venue_saved']} cite+={s['citations_saved']} "
                    f"aff+={s['affiliation_saved']}",
                    flush=True,
                )
            time.sleep(max(0.0, args.delay))
        save_checkpoint(ckpt_path, ckpt)
        s = ckpt['stats']
        print(
            f"完了 processed={len(ckpt['processed'])}/{total} "
            f"matched={s['matched']} no_match={s['no_match']} ambiguous={s['ambiguous']} "
            f"api_error={s['api_error']} venue+={s['venue_saved']} cite+={s['citations_saved']} "
            f"aff+={s['affiliation_saved']} backup={ckpt.get('backup')}",
            flush=True,
        )
        return 0
    finally:
        lib.db.close()


if __name__ == '__main__':
    sys.exit(main() or 0)
