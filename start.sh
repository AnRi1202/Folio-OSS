#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  printf '%s\n' '先に ./install.sh を実行してください。' >&2
  exit 1
fi
.venv/bin/python - <<'PY'
from importlib.metadata import version
from pathlib import Path
for line in Path('requirements.txt').read_text().splitlines():
    name, expected = line.split('==')
    if version(name) != expected:
        raise SystemExit('依存ライブラリを更新するため ./install.sh を実行してください。')
PY
# Interactive runs reuse the user's private AI configuration.
config="${XDG_CONFIG_HOME:-$HOME/.config}/folio/ai.env"
if [ -z "${PDF_AI_URL:-}" ] && [ -r "$config" ]; then
  # The file is sourced as shell: only trust it if it is ours and not writable by others.
  if [ -O "$config" ] && [ -z "$(find "$config" -perm /022 2>/dev/null)" ]; then
    set -a; . "$config"; set +a
  else
    printf '%s\n' "$config の所有者・権限が不正なため読み込みません（chmod 600 を推奨）。" >&2
  fi
fi
exec .venv/bin/python app.py "$@"
