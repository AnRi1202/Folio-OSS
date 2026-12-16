#!/usr/bin/env python3
"""imozuru の調べもの（<root>/<話題>/sources/*.pdf）をライブラリへ取り込む。既定はレポートのみ。--apply で取り込む。

取り込みは app.import_pdf と同じ経路（SHA-256・DOI が同じなら既存アイテムを返す・分野の自動登録）。追加のみで既存アイテムは変えない。
--apply で処理したファイルは状態ファイルに大きさと更新時刻で控え、次からは読まない（取り込み後に利用者が消したアイテムを戻さない）。
外部通信は --lookup のときだけ（PDF から読めた DOI/arXiv ID を Crossref・arXiv へ）。
"""
import argparse, fcntl, hashlib, json, os, re, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

STATE = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'folio/import-research'


def sources(roots):
    """(topic_dir, pdf) for <root>/<topic>/sources/*.pdf, or <root>/sources/*.pdf when root is one topic. No links or dotfiles."""
    for root in roots:
        for pdf in sorted({*root.glob('sources/*.pdf'), *root.glob('*/sources/*.pdf')}):
            if pdf.is_symlink() or not pdf.is_file() or any(p.startswith('.') for p in pdf.relative_to(root).parts): continue
            yield pdf.parents[1], pdf


def fetched(topic):
    """Base name -> {url, doi} from imozuru's fetch-log.jsonl (last OK wins). DOI from the entry or a doi.org URL.
    Runs before imozuru 2.x have no log."""
    found = {}
    try: lines = (topic / 'fetch-log.jsonl').read_text(encoding='utf-8').splitlines()
    except OSError: return found
    for line in lines:
        try: e = json.loads(line)
        except ValueError: continue
        if not isinstance(e, dict) or e.get('status') != 'OK' or not str(e.get('url', '')).startswith(('http://', 'https://')): continue
        m = re.match(r'https?://(?:dx\.)?doi\.org/(10\.\d{4,9}/\S+)$', e['url'])
        doi = str(e.get('doi') or (m.group(1) if m else ''))
        for k in (e.get('name'), Path(str(e.get('file') or '')).stem):
            if k: found[str(k)] = {'url': e['url'], 'doi': doi if re.fullmatch(r'10\.\d{4,9}/\S+', doi) else ''}
    return found


def run(roots, lib, state, apply=False, lookup=False, log=print):
    """One pass. Returns counts; under apply, records every handled file (including failures) in state['files']."""
    import app
    seen = state.setdefault('files', {}); counts = {'new': 0, 'known': 0, 'error': 0}; logs = {}
    for topic, pdf in sources(roots):
        st = pdf.stat(); key = str(pdf); sig = [st.st_size, st.st_mtime_ns]
        if seen.get(key, {}).get('sig') == sig: continue
        label = f'{topic.name}/{pdf.name}'
        data = pdf.read_bytes(); sha = hashlib.sha256(data).hexdigest()
        item_id = lib.find_duplicate(sha); created = False; msg = ''
        if item_id is None and not apply:
            log(f'+ {label}'); counts['new'] += 1; continue
        if item_id is None:
            if topic not in logs: logs[topic] = fetched(topic)
            src = logs[topic].get(pdf.stem, {}); url = src.get('url', '')
            note = f'imozuru「{topic.name}」で取得: {pdf}' + (f'\n{url}' if url else '')
            # The logged DOI lets import_pdf deduplicate and look up publisher PDFs that do not print their DOI (e.g. IEEE).
            try: item_id, created, msg = app.import_pdf(data, pdf.name, lookup, {'url': url, 'doi': src.get('doi', ''), 'note': note})
            except Exception as e:
                log(f'! {label}: {e}'); counts['error'] += 1
                seen[key] = {'sig': sig, 'sha256': sha, 'error': str(e)[:300]}; continue
        log(('+ ' if created else '= ') + label + f' → #{item_id}' + (f'  {msg}' if msg else ''))
        counts['new' if created else 'known'] += 1
        if apply: seen[key] = {'sig': sig, 'sha256': sha, 'item_id': item_id}
    return counts


def save_state(path, state):
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix='.part')
    with os.fdopen(fd, 'w') as f: json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('roots', nargs='*', type=Path, default=[Path.home() / 'research'], help='調べものの置き場（既定 ~/research）')
    p.add_argument('--apply', action='store_true', help='取り込んで状態ファイルに控える')
    p.add_argument('--lookup', action='store_true', help='DOI/arXiv で Crossref・arXiv から書誌を補う（外部通信）')
    p.add_argument('--quiet', action='store_true', help='何も無かった回は出力しない（タイマー用）')
    a = p.parse_args(); os.umask(0o077)
    roots = [r.expanduser().resolve() for r in a.roots]
    STATE.mkdir(parents=True, exist_ok=True)
    path = STATE / 'state.json'
    with open(STATE / 'lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try: state = json.loads(path.read_text())
        except (OSError, ValueError): state = {}
        from app import library
        counts = run(roots, library(), state, a.apply, a.lookup, lambda line: print(line, flush=True))
        if a.apply: save_state(path, state)
    if any(counts.values()) or not a.quiet:
        print(f"新規 {counts['new']} 件・取り込み済み {counts['known']} 件・失敗 {counts['error']} 件"
              + ('' if a.apply else '（未適用。--apply で取り込む）'), flush=True)
    return 1 if counts['error'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
