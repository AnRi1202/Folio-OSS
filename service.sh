#!/bin/sh
# User service lifecycle. Secrets never enter the unit or journal.
set -eu
cd "$(dirname "$0")"
root=$(pwd -P)
unit=folio.service
state="${XDG_STATE_HOME:-$HOME/.local/state}/folio"
config="${XDG_CONFIG_HOME:-$HOME/.config}/folio"
runtime="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/folio"
case "${1:-status}" in
  install)
    umask 077
    mkdir -p "$state" "$config" "$HOME/.config/systemd/user" "$HOME/.local/share/folio"
    chmod 700 "$state" "$config" "$HOME/.local/share/folio"
    touch "$state/app.log"
    chmod 600 "$state/app.log"
    cat > "$HOME/.config/systemd/user/$unit" <<EOF
[Unit]
Description=Folio (loopback only)
After=network.target

[Service]
Type=simple
WorkingDirectory=$root
ExecStart="$root/start.sh" --url-file %t/folio/url
EnvironmentFile=-$config/ai.env
UMask=0077
RuntimeDirectory=folio
RuntimeDirectoryMode=0700
StandardOutput=append:$state/app.log
StandardError=append:$state/app.log
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes
LimitCORE=0
# Sandbox: read-only OS and home except the app's own data/state; no devices, no privilege tricks.
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=%h/.local/share/folio $state
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
RestrictRealtime=yes
RestrictNamespaces=yes
SystemCallArchitectures=native
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
MemoryMax=6G
TasksMax=256

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable --now "$unit"
    systemctl --user is-active --quiet "$unit"
    ;;
  research)
    # imozuru の ~/research/<話題>/sources/*.pdf を5分ごとに取り込む（import-research.py。追加のみ・処理済みは状態ファイルで飛ばす）。
    umask 077
    mkdir -p "$state" "$HOME/.config/systemd/user" "$HOME/.local/share/folio"
    touch "$state/import-research.log"
    chmod 600 "$state/import-research.log"
    cat > "$HOME/.config/systemd/user/folio-research.service" <<EOF
[Unit]
Description=Folio: imozuru の原文を取り込む

[Service]
Type=oneshot
WorkingDirectory=$root
ExecStart="$root/.venv/bin/python" "$root/import-research.py" --apply --lookup --quiet
UMask=0077
StandardOutput=append:$state/import-research.log
StandardError=append:$state/import-research.log
Nice=10
NoNewPrivileges=yes
PrivateTmp=yes
LimitCORE=0
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=%h/.local/share/folio $state
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
RestrictRealtime=yes
RestrictNamespaces=yes
SystemCallArchitectures=native
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
MemoryMax=2G
TasksMax=64
EOF
    cat > "$HOME/.config/systemd/user/folio-research.timer" <<EOF
[Unit]
Description=Folio: imozuru の原文を定期的に取り込む

[Timer]
OnActiveSec=1min
OnUnitInactiveSec=5min

[Install]
WantedBy=timers.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable --now folio-research.timer
    ;;
  start|stop|restart) systemctl --user "$1" "$unit" ;;
  status) systemctl --user --no-pager status "$unit" ;;
  url) cat "$runtime/url" ;;
  logs) tail -n 50 -f "$state/app.log" ;;
  *) echo '使い方: ./service.sh install|research|start|stop|restart|status|url|logs' >&2; exit 2 ;;
esac
