#!/usr/bin/env python3
"""年が空のアイテムの書誌を Crossref / arXiv / OpenAlex から補う。既定はレポートのみ。--apply で空欄だけ保存（先にバックアップ）。
DOI・arXiv ID があればそれで引き、無い（または引けない）ときはタイトルを OpenAlex で検索し、取得したタイトルが一致したときだけ使う。
既存の値は上書きしない。外部通信は metadata（SSRF 対策済み fetch）経由のみ。"""
import argparse, json, os, re, sqlite3, sys, unicodedata
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from library import Library
import metadata

FILL = ('title', 'year', 'venue', 'doi', 'arxiv', 'url', 'abstract')


def words(s):
    return set(re.findall(r'[a-z0-9]+', unicodedata.normalize('NFKC', s or '').lower()))


def same_title(a, b):
    x, y = words(a), words(b)
    return bool(x and y) and len(x & y) / max(len(x), len(y)) >= 0.8


def lookup(it, resolve=metadata.resolve, by_title=metadata.openalex_by_title):
    """(found metadata, 'id'|'title') or (None, reason)."""
    errors = []
    for ident in (it['doi'], it['arxiv']):
        if not (ident or '').strip(): continue
        try: return resolve(ident)[0], 'id'
        except Exception as e: errors.append(str(e)[:120])
    hit = by_title(it['title'])
    if not hit or not (hit.get('doi') or hit.get('arxiv')): return None, '; '.join(errors + ['タイトル検索で候補なし'])
    try: found = resolve(hit['doi'] or hit['arxiv'])[0]
    except Exception as e: return None, '; '.join(errors + [str(e)[:120]])
    if not same_title(it['title'], found.get('title')): return None, 'タイトル不一致: ' + (found.get('title') or '')[:80]
    return found, 'title'


def changes(it, found):
    """Only empty fields are filled; existing values are never overwritten."""
    out = {k: found[k] for k in FILL if found.get(k) and not str(it.get(k) or '').strip()}
    if found.get('authors') and not it.get('authors'): out['authors'] = found['authors']
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', type=Path, default=Path(os.environ.get('PDF_WORKBENCH_DATA') or Path.home() / '.local/share/folio'))
    p.add_argument('--report', required=True, type=Path)
    p.add_argument('--apply', action='store_true')
    args = p.parse_args(); os.umask(0o077)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    lib = Library(args.data)
    try:
        plan = []
        for r in lib.q("select id from items where deleted=0 and coalesce(year,'')='' order by id"):
            it = lib.item(r['id']); found, how = lookup(it)
            plan.append({'item_id': it['id'], 'title': it['title'], 'via': how if found else None,
                         'reason': None if found else how, 'changes': changes(it, found) if found else {}})
            s = plan[-1]
            print(f"{it['id']:>5} {(it['title'] or '(無題)')[:50]:<50} " +
                  (f"{s['via']}: " + ', '.join(f"{k}={str(v)[:40]}" for k, v in s['changes'].items() if k != 'abstract') if found else '× ' + how))
        if args.apply:
            backup = args.report.with_suffix('.before.sqlite3')
            if backup.exists(): p.error('backup already exists: use a new report path')
            dest = sqlite3.connect(backup); lib.db.backup(dest); dest.close()
            for s in plan:
                if s['changes']: lib.update(s['item_id'], s['changes'])
        report = {'applied': args.apply, 'items': len(plan), 'filled': sum(bool(s['changes']) for s in plan), 'items_detail': plan}
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2)); args.report.chmod(0o600)
        print(f"{report['filled']}/{report['items']} 件を補完" + ('（DBへ保存済み）' if args.apply else '（未適用。--apply で保存）') + f" → {args.report}")
    finally: lib.db.close()


if __name__ == '__main__': main()
