"""AIトピックタグの提案。既定はレポートのみ（AIゲートウェイへタイトル・抄録を送信する）。--apply でDBへ保存（先にバックアップ）。"""
import argparse, json, os, sqlite3, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai
from library import Library

PROMPT = ('この論文の分野・手法を表す短い日本語タグを3つまで選び、JSONオブジェクト {{"tags": ["…"]}} で返してください。'
          'タグは10字程度、既存タグとの重複を避け、他のキーや説明文は返さないでください。\n'
          'タイトル: {title}\n掲載: {venue} {year}\n抄録: {abstract}')


def suggest(lib, all_items=False):
    rows = lib.q('select id,title,venue,year,abstract from items where deleted=0 order by id')
    tagged = {r['item_id'] for r in lib.q('select distinct item_id from tags')}
    out = []
    for r in rows:
        if not all_items and r['id'] in tagged: continue
        if not (r['title'] or r['abstract']): continue
        prompt = PROMPT.format(title=r['title'], venue=r['venue'] or '', year=r['year'] or '', abstract=(r['abstract'] or '')[:800])
        try:
            tags = ai.parse_json(ai.complete([{'role': 'user', 'content': prompt}], 300)).get('tags', [])
        except Exception as e:
            out.append({'id': r['id'], 'title': r['title'], 'error': str(e)[:120]}); continue
        tags = [str(t).strip()[:20] for t in tags if str(t).strip()][:3]
        if tags: out.append({'id': r['id'], 'title': r['title'], 'tags': tags})
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', type=Path, default=Path(os.environ.get('PDF_WORKBENCH_DATA') or Path.home() / '.local/share/folio'))
    p.add_argument('--report', required=True, type=Path)
    p.add_argument('--apply', action='store_true')
    p.add_argument('--all', action='store_true', help='タグ付きアイテムにも追記（既存タグは保持）')
    args = p.parse_args(); os.umask(0o077)
    if not ai.config()['enabled']: sys.exit('AIが未設定です。PDF_AI_URL / PDF_AI_MODEL を渡した状態で実行してください。')
    args.report.parent.mkdir(parents=True, exist_ok=True)
    lib = Library(args.data)
    try:
        plan = suggest(lib, args.all)
        if args.apply:
            backup = args.report.with_suffix('.before.sqlite3')
            if backup.exists(): p.error('backup already exists: use a new report path')
            dest = sqlite3.connect(backup); lib.db.backup(dest); dest.close()
            for s in plan:
                if 'tags' not in s: continue
                keep = [] if not args.all else [t['tag'] for t in lib.q('select tag from tags where item_id=? order by tag', (s['id'],))]
                lib.update(s['id'], {'tags': keep + [t for t in s['tags'] if t not in keep]})
        report = {'applied': args.apply, 'suggested': sum('tags' in s for s in plan), 'errors': sum('error' in s for s in plan), 'items': plan}
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2)); args.report.chmod(0o600)
        print(f"{report['suggested']} 件のタグ案 → {args.report}" + ('（DBへ保存済み）' if args.apply else '（未適用。--apply で保存）'))
    finally: lib.db.close()


if __name__ == '__main__': main()
