"""既存アイテムへのテーマ語インデックスのバックフィル／再構築。既定はレポートのみ。--apply でDBへ保存（先にバックアップ）。"""
import argparse, json, os, sqlite3, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from library import Library


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', type=Path, default=Path(os.environ.get('PDF_WORKBENCH_DATA') or Path.home() / '.local/share/folio'))
    p.add_argument('--report', required=True, type=Path)
    p.add_argument('--apply', action='store_true')
    args = p.parse_args(); os.umask(0o077)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    lib = Library(args.data)
    try:
        rows = lib.q('select id,title from items where deleted=0 order by id')
        plan = []
        for r in rows:
            scored = topics_for(lib, r['id'])
            plan.append({'item_id': r['id'], 'title': r['title'], 'topics': scored})
        if args.apply:
            backup = args.report.with_suffix('.before.sqlite3')
            if backup.exists(): p.error('backup already exists: use a new report path')
            dest = sqlite3.connect(backup); lib.db.backup(dest); dest.close()
            for s in plan: lib.index_topics(s['item_id'])
        report = {'applied': args.apply, 'items': len(plan),
                  'with_topics': sum(bool(s['topics']) for s in plan), 'items_detail': plan}
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2)); args.report.chmod(0o600)
        print(f"{report['with_topics']}/{report['items']} 件にテーマ語" + ('（DBへ保存済み）' if args.apply else '（未適用。--apply で保存）') + f" → {args.report}")
    finally: lib.db.close()


def topics_for(lib, item_id):
    """Report preview: computed without writing (index_topics is only called under --apply)."""
    import topics
    it = lib.item(item_id)
    return topics.extract(lib.page_texts(item_id), it['title'], it['abstract'], Library.TOPIC_LIMIT)


if __name__ == '__main__': main()
