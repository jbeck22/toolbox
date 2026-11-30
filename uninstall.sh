#!/usr/bin/env bash
# Removes Toolbox's background job and command. Your Claude files are never touched.
#   ./uninstall.sh          keep settings in ~/.toolbox
#   ./uninstall.sh --purge  also delete ~/.toolbox
set -u
DIR="${TOOLBOX_HOME:-$HOME/.toolbox}"
if [ "$(uname -s)" = Darwin ]; then
  for L in com.github.jbeck22.toolbox com.github.jbeck22.toolbox.push com.atlbecks.claude-toolbox.sync; do
    launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
    rm -f "$HOME/Library/LaunchAgents/$L.plist"
  done
else
  systemctl --user disable --now toolbox.service toolbox-push.path toolbox-push.timer 2>/dev/null || true
  rm -f "$HOME/.config/systemd/user/"toolbox{,-push}.{service,path,timer}
  systemctl --user daemon-reload 2>/dev/null || true
fi
[ -L "$HOME/.local/bin/toolbox" ] && rm -f "$HOME/.local/bin/toolbox"
if [ "${1:-}" = "--purge" ]; then rm -rf "$DIR"; echo "Toolbox removed, including $DIR."
else echo "Toolbox background job removed. Settings kept in $DIR (run with --purge to delete)."; fi
