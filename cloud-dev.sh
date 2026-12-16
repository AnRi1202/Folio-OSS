#!/bin/sh
# Claude Code cloud 用: 合成データだけの Folio を起動し、編集しながら確認する。
#   ./cloud-dev.sh setup    依存の導入と合成ライブラリの作成（初回のみ。環境の setup script からも呼べる）
#   ./cloud-dev.sh start    起動（バックグラウンド）。Python を編集したら restart、static/ は再読込だけ
#   ./cloud-dev.sh restart | stop | url | test
# 実ライブラリ・PDF・APIキーは使わない。データは .cloud-data/（git 対象外）、AI は未設定のまま。
set -eu
cd "$(dirname "$0")"
data="$PWD/.cloud-data"
run="$data/run"
port="${FOLIO_PORT:-8765}"
export PDF_WORKBENCH_DATA="$data/library" XDG_RUNTIME_DIR="$run" XDG_STATE_HOME="$data/state"
export PDF_WORKBENCH_RESEARCH="$data/research"
unset PDF_AI_URL PDF_AI_KEY

setup() {
  [ -x .venv/bin/python ] || python3 -m venv .venv
  .venv/bin/python -m pip install -q --only-binary=:all: -r requirements.txt
  mkdir -p "$run/folio" "$data/seed" "$data/research" && chmod 700 "$data" "$run"
  if [ ! -d "$PDF_WORKBENCH_DATA" ]; then
    (cd tests && ../.venv/bin/python - "$data/seed" <<'PY'
import base64, sys
from test_workbench import fixture
open(f'{sys.argv[1]}/synthetic.pdf', 'wb').write(base64.b64decode(fixture()))
PY
    )
    .venv/bin/python app.py --import "$data/seed"
  fi
}

stop() {
  [ -f "$data/pid" ] && kill "$(cat "$data/pid")" 2>/dev/null || true
  rm -f "$data/pid" "$run/folio/url"
}

start() {
  [ -x .venv/bin/python ] || setup
  stop
  nohup .venv/bin/python app.py --port "$port" --url-file "$run/folio/url" >"$data/server.log" 2>&1 &
  echo $! >"$data/pid"
  for _ in $(seq 50); do [ -s "$run/folio/url" ] && break; sleep .2; done
  [ -s "$run/folio/url" ] || { cat "$data/server.log" >&2; exit 1; }
  echo "起動しました（http://127.0.0.1:$port/、トークンは ./cloud-dev.sh url）"
}

case "${1:-start}" in
  setup) setup ;;
  start) start ;;
  restart) start ;;   # 再起動でセッショントークンが変わるので url を取り直す
  stop) stop ;;
  url) cat "$run/folio/url" ;;
  test) .venv/bin/python -m unittest discover -s tests ;;
  *) echo "使い方: $0 setup|start|restart|stop|url|test" >&2; exit 2 ;;
esac
