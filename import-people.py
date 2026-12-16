#!/usr/bin/env python3
"""Import professor CSV into the local library. No writes unless --apply is given."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import io
import json
import os
from pathlib import Path
import sqlite3
import metadata


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    source=parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--csv',type=Path);source.add_argument('--sheet-url')
    parser.add_argument('--source-url',default='')
    parser.add_argument('--data',type=Path,default=Path(os.environ.get('PDF_WORKBENCH_DATA') or Path.home()/'.local/share/folio'))
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--photos',action='store_true',help='公式ページから確認可能な画像を取得してローカル保存')
    args=parser.parse_args();os.umask(0o077)
    source_url=args.sheet_url or args.source_url
    if args.sheet_url:
        import people
        data,kind,_=metadata.fetch(people.sheet_csv_url(args.sheet_url),limit=2*1024*1024,accept='text/csv')
        if 'html' in kind:parser.error('CSVを取得できませんでした。')
        text=data.decode('utf-8-sig')
    else:text=args.csv.read_text(encoding='utf-8-sig')
    rows=list(csv.DictReader(io.StringIO(text)))
    if not rows or 'Professor' not in rows[0]:parser.error('Professor列がありません。')
    report={'applied':args.apply,'source_url':source_url,'input_rows':sum(bool((r.get('Professor') or '').strip()) for r in rows)}
    args.report.parent.mkdir(parents=True,exist_ok=True)
    if args.apply:
        backup=args.report.with_suffix('.before.sqlite3')
        if backup.exists():parser.error('バックアップが既にあります。別のreport名を指定してください。')
        db=args.data/'library.sqlite3'
        if db.exists():
            src=sqlite3.connect(f'file:{db}?mode=ro',uri=True);dst=sqlite3.connect(backup);src.backup(dst);src.close();dst.close()
        from library import Library
        from people import Directory
        lib=Library(args.data);directory=Directory(lib)
        try:
            report['import']=directory.import_csv(text,source_url)
            args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2))
            print(json.dumps({'import':report['import']},ensure_ascii=False),flush=True)
            if args.photos:
                report['images']=[]
                with ThreadPoolExecutor(max_workers=6) as pool:
                    work={pool.submit(directory.fetch_images,pid):pid for pid in report['import']['ids']}
                    for job in as_completed(work):
                        pid=work[job]
                        try:result={'person_id':pid,**job.result()}
                        except Exception as e:result={'person_id':pid,'saved':[],'errors':[str(e)[:200]]}
                        report['images'].append(result)
                        args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2))
                        print(json.dumps({'person_id':pid,'saved':result['saved'],'finished':len(report['images']),'total':len(work)},ensure_ascii=False),flush=True)
            report['profiles']=len(directory.list())
            report['portraits']=lib.q("select count(*) n from people_images where role='portrait'")[0]['n']
            report['lab_images']=lib.q("select count(*) n from people_images where role='lab'")[0]['n']
        finally:lib.db.close()
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2));args.report.chmod(0o600)
    print(json.dumps({k:v for k,v in report.items() if k not in ('images','import')},ensure_ascii=False))


if __name__=='__main__':main()
