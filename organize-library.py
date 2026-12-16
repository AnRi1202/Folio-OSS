#!/usr/bin/env python3
"""File every item under 分野から探す and give it a 種類 tag, without copying PDFs or assigning reading-status tags.
Default: report only. --apply adds 分野 memberships and 種類 tags, moves items out of 分野/その他 (formerly 要確認)
once they have a field, and removes the emptied legacy 要確認 bucket.
"""
import argparse
import collections
import json
import os
from pathlib import Path
import sqlite3
from library import Library
# Rules live in classifier.py (shared with auto-detection at import time). Re-exported for tests.
from classifier import ROOT, KIND_TAGS, FIELDS, OTHER, LEGACY_OTHER, classify, file_plan


def organize(lib, migration=None, apply=False):
    by_id = {c['id']: c for c in lib.collections()}
    def parts_of(cid):
        parts = []; seen = set()
        while cid in by_id and cid not in seen:
            seen.add(cid); c = by_id[cid]; parts.insert(0, c['name']); cid = c['parent_id']
        return parts
    has_field = set()  # items already in a real 分野 (by rule or by hand), so no fallback is needed
    for row in lib.q('select item_id,collection_id from collection_items'):
        parts = parts_of(row['collection_id'])
        if parts[:1] == [ROOT] and parts[1:] not in ([], [OTHER], [LEGACY_OTHER]): has_field.add(row['item_id'])
    # Folder evidence comes only from a migration report (file paths); the user's own shelves are not evidence.
    paths = collections.defaultdict(list)
    if migration:
        for result in migration['results']:
            if result.get('verified'): paths[result['item_id']].append('hardware/' + result['path'])
    items = lib.q('select id,title,type,doi,arxiv,venue from items where deleted=0 order by id')
    plans = []
    for item in items:
        fields, kind = classify(item, paths[item['id']], item['id'] in has_field)
        plans.append({'item_id': item['id'], 'title': item['title'], 'source_paths': sorted(set(paths[item['id']])), 'fields': fields, 'kind': kind})
    if apply:
        with lib.lock, lib.db:
            for plan in plans: file_plan(lib, plan['item_id'], plan['fields'], plan['kind'])
            # file_plan moved every live item out of the old 分野/要確認 bucket; drop it unless trashed items or subcollections remain.
            legacy = lib.db.execute('select c.id from collections c join collections p on p.id=c.parent_id where p.name=? and p.parent_id is null and c.name=?',
                                    (ROOT, LEGACY_OTHER)).fetchone()
            if legacy and not lib.db.execute('select 1 from collection_items where collection_id=? union select 1 from collections where parent_id=?', (legacy[0], legacy[0])).fetchone():
                lib.db.execute('delete from collections where id=?', (legacy[0],))
    counts = collections.Counter()
    for plan in plans:
        for branch in plan['fields']: counts[' / '.join((ROOT, *branch))] += 1
        if plan['kind']: counts['種類タグ: ' + plan['kind']] += 1
    return {'applied': apply, 'items': len(plans), 'category_counts': dict(sorted(counts.items())), 'assignments': plans,
            'note': 'フォルダ名・書誌情報に基づく規則分類。既存の分野と種類タグは保持。読む状態・その他のタグは変更しない。'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=Path(os.environ.get('PDF_WORKBENCH_DATA') or Path.home()/'.local/share/folio'))
    parser.add_argument('--migration-report', type=Path)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args(); os.umask(0o077)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    lib = Library(args.data)
    try:
        if args.apply:
            backup = args.report.with_suffix('.before.sqlite3')
            if backup.exists(): parser.error('backup already exists: use a new report path')
            dest = sqlite3.connect(backup); lib.db.backup(dest); dest.close()
        migration = json.loads(args.migration_report.read_text()) if args.migration_report else None
        report = organize(lib, migration, args.apply)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2)); args.report.chmod(0o600)
        print(json.dumps({k: v for k, v in report.items() if k != 'assignments'}, ensure_ascii=False, indent=2))
    finally: lib.db.close()


if __name__ == '__main__': main()
