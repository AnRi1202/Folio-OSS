#!/usr/bin/env python3
"""Offline, byte-preserving folder migration. Default is a read-only inventory."""
import argparse
import hashlib
import io
import json
import logging
import os
from pathlib import Path

from pypdf import PdfReader


def inventory(root):
    records = []
    for path in sorted(root.rglob('*')):
        if path.is_symlink() or not path.is_file() or any(p.startswith('.') for p in path.relative_to(root).parts):
            continue
        if path.suffix.lower() not in ('.pdf', '.xfdf', '.fdf'):
            continue
        data = path.read_bytes()
        row = {'path': path.relative_to(root).as_posix(), 'bytes': len(data),
               'sha256': hashlib.sha256(data).hexdigest(), 'annotations': {}, 'comments': 0}
        if path.suffix.lower() == '.pdf':
            try:
                reader = PdfReader(io.BytesIO(data))
                row['pages'] = len(reader.pages)
                for page in reader.pages:
                    for ref in (page.get('/Annots') or []):
                        annot = ref.get_object()
                        kind = str(annot.get('/Subtype', '/Unknown'))
                        row['annotations'][kind] = row['annotations'].get(kind, 0) + 1
                        if kind not in ('/Link', '/Popup', '/Widget') and annot.get('/Contents'): row['comments'] += 1
            except Exception as e:
                row['error'] = str(e)[:300]
        else:
            row['sidecar'] = True
        records.append(row)
    return records


def collection(lib, parts):
    parent = None
    for name in parts:
        rows = lib.q('select id from collections where name=? and parent_id is ?', (name, parent))
        parent = rows[0]['id'] if rows else lib.add_collection(name, parent)
    return parent


def migrate(root, records, lib):
    import app
    import classifier
    results = []
    for row in records:
        result = {'path': row['path']}
        try:
            if row.get('error') or row.get('sidecar'):
                raise ValueError(row.get('error') or 'FDF/XFDFは原本フォルダで保持。PDFへの適用は未対応。')
            path = root / row['path']
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != row['sha256']:
                raise ValueError('棚卸し後に原本が変更されています。')
            item_id = lib.find_duplicate(row['sha256'])
            created = False
            if item_id is None:
                analysis = app.process({'op': 'analyze', 'path': str(path)}, timeout=120)
                meta = app.meta_from_analysis(analysis, path.name)
                item_id, created = lib.create(meta, data, analysis, deduplicate_doi=False)
            item = lib.item(item_id)
            stored = (lib.files / item['file']).read_bytes()
            if hashlib.sha256(stored).hexdigest() != row['sha256']:
                raise ValueError('取り込み先のハッシュが原本と一致しません。')
            cid = collection(lib, (root.name, *Path(row['path']).parent.parts))
            lib.file_into(cid, [item_id])
            classifier.assign(lib, item, [root.name + '/' + str(Path(row['path']).parent)])
            result.update(item_id=item_id, created=created, verified=True)
        except Exception as e:
            result['error'] = str(e)[:500]
        results.append(result)
    return results


def main():
    logging.getLogger('pypdf').setLevel(logging.ERROR)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--report', required=True, type=Path, help='ライブラリ外のJSONレポート保存先')
    parser.add_argument('--apply', action='store_true', help='階層をコレクションに反映して取り込む')
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    if not root.is_dir(): parser.error('root must be a directory')
    records = inventory(root)
    groups = {}
    for row in records: groups.setdefault(row['sha256'], []).append(row['path'])
    report = {'root': str(root), 'files': records,
              'identical_groups': [paths for paths in groups.values() if len(paths) > 1]}
    if args.apply:
        from app import library
        report['results'] = migrate(root, records, library())
    args.report = args.report.expanduser()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as stream: json.dump(report, stream, ensure_ascii=False, indent=2)
    errors = sum('error' in row for row in report.get('results', records))
    print(json.dumps({'files': len(records), 'identical_groups': len(report['identical_groups']),
                      'errors': errors, 'report': str(args.report)}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
