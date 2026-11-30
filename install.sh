#!/usr/bin/env bash
# Toolbox installer for macOS and Linux.
#
#   ./install.sh                                   # local: site at http://localhost:8590, always current
#   ./install.sh --lan                             # local, and reachable from other devices on your network
#   ./install.sh --server http://HOST:8590 --token TOKEN   # send your inventory to a Toolbox server (Docker/Unraid)
#   ./install.sh --local                           # force local mode even if a server is configured
#   ./install.sh --no-service                      # just install the command, no background job
# With no options, an existing server_url + token in ~/.toolbox/config.json means push mode.
#
# One-liner (public repo):
#   curl -fsSL https://raw.githubusercontent.com/jbeck22/toolbox/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/jbeck22/toolbox/main/install.sh | bash -s -- --server http://HOST:8590 --token TOKEN
set -euo pipefail

REPO="${TOOLBOX_REPO:-jbeck22/toolbox}"
REF="${TOOLBOX_REF:-main}"
DIR="${TOOLBOX_HOME:-$HOME/.toolbox}"
APP="$DIR/app"
PORT=8590
SERVER=""
TOKEN=""
LAN=0
SERVICE=1
FORCE_LOCAL=0

while [ $# -gt 0 ]; do
  case "$1" in
    --server) SERVER="${2:-}"; shift 2 ;;
    --token) TOKEN="${2:-}"; shift 2 ;;
    --port) PORT="${2:-}"; shift 2 ;;
    --lan) LAN=1; shift ;;
    --no-service) SERVICE=0; shift ;;
    --local) FORCE_LOCAL=1; shift ;;
    -h|--help) sed -n '2,16p' "$0" 2>/dev/null || true; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1m%s\033[0m\n' "$*"; }
OS="$(uname -s)"
case "$OS" in Darwin|Linux) ;; *) echo "This installer supports macOS and Linux. On Windows, see the README." >&2; exit 1 ;; esac

PY="$(command -v python3 || true)"
[ -n "$PY" ] || { echo "python3 is required (macOS: xcode-select --install)." >&2; exit 1; }
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || { echo "Python 3.9 or newer is required." >&2; exit 1; }

# ---------------------------------------------------------------- get the files
mkdir -p "$APP"
HERE=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [ -n "$HERE" ] && [ -f "$HERE/toolbox.py" ] && [ -d "$HERE/web" ]; then
  say "Installing from $HERE"
  cp "$HERE/toolbox.py" "$APP/toolbox.py"
  rm -rf "$APP/web" && cp -R "$HERE/web" "$APP/web"
else
  say "Downloading $REPO@$REF"
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  if ! curl -fsSL "https://codeload.github.com/$REPO/tar.gz/refs/heads/$REF" -o "$TMP/src.tgz"; then
    echo "Download failed. If the repo is private, clone it and run ./install.sh from the clone." >&2
    exit 1
  fi
  tar -xzf "$TMP/src.tgz" -C "$TMP"
  SRC="$(find "$TMP" -maxdepth 2 -name toolbox.py -print -quit)"
  [ -n "$SRC" ] || { echo "toolbox.py not found in download" >&2; exit 1; }
  cp "$SRC" "$APP/toolbox.py"
  rm -rf "$APP/web" && cp -R "$(dirname "$SRC")/web" "$APP/web"
fi
chmod 755 "$APP/toolbox.py"

mkdir -p "$DIR/bin"
cat > "$DIR/bin/toolbox" <<SH
#!/usr/bin/env bash
exec "$PY" "$APP/toolbox.py" "\$@"
SH
chmod 755 "$DIR/bin/toolbox"
if [ -d "$HOME/.local/bin" ]; then ln -sf "$DIR/bin/toolbox" "$HOME/.local/bin/toolbox"; fi

# ---------------------------------------------------------------- config
"$PY" - "$DIR/config.json" "$HOME/.claude-catalog/config.json" "$SERVER" "$TOKEN" <<'PYEOF'
import json, os, sys
path, legacy, server, token = sys.argv[1:5]
cfg = {}
for p in (path, legacy):
    if os.path.exists(p):
        try:
            cfg = json.load(open(p)); break
        except Exception:
            pass
if server: cfg["server_url"] = server
if token: cfg["token"] = token
cfg.setdefault("server_url", ""); cfg.setdefault("token", "")
cfg.setdefault("scan_known_projects", True); cfg.setdefault("scan_desktop_app", True)
cfg.setdefault("include_bodies", True)
cfg.setdefault("ai_summaries", {"enabled": False, "model": "claude-haiku-5-5", "api_key_env": "ANTHROPIC_API_KEY", "api_key": ""})
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w") as f:
    json.dump(cfg, f, indent=2); f.write("\n")
os.chmod(path, 0o600)
PYEOF

HAS_SERVER=0
"$PY" -c 'import json,sys; c=json.load(open(sys.argv[1])); sys.exit(0 if c.get("server_url") and c.get("token") else 1)' "$DIR/config.json" && HAS_SERVER=1
MODE=local
if [ "$FORCE_LOCAL" = 0 ] && { [ -n "$SERVER" ] || [ -n "$TOKEN" ] || [ "$HAS_SERVER" = 1 ]; }; then
  [ "$HAS_SERVER" = 1 ] || { echo "Push mode needs both --server and --token." >&2; exit 2; }
  MODE=push
fi

CLAUDE="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
mkdir -p "$CLAUDE/agents" "$CLAUDE/skills" "$CLAUDE/commands" "$CLAUDE/plugins"
SERVE_ARGS=(serve --port "$PORT"); [ "$LAN" = 1 ] && SERVE_ARGS+=(--lan)

# ---------------------------------------------------------------- background job
remove_services() {
  if [ "$OS" = Darwin ]; then
    for L in com.github.jbeck22.toolbox com.github.jbeck22.toolbox.push com.atlbecks.claude-toolbox.sync; do
      launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
      rm -f "$HOME/Library/LaunchAgents/$L.plist"
    done
  else
    systemctl --user disable --now toolbox.service toolbox-push.path toolbox-push.timer 2>/dev/null || true
    rm -f "$HOME/.config/systemd/user/"toolbox{,-push}.{service,path,timer} 2>/dev/null || true
    systemctl --user daemon-reload 2>/dev/null || true
  fi
}

install_mac() {
  local LA="$HOME/Library/LaunchAgents"; mkdir -p "$LA"
  if [ "$MODE" = local ]; then
    local ARGS=""; for a in "${SERVE_ARGS[@]}"; do ARGS="$ARGS<string>$a</string>"; done
    cat > "$LA/com.github.jbeck22.toolbox.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.github.jbeck22.toolbox</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$APP/toolbox.py</string>$ARGS</array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$DIR/toolbox.log</string>
  <key>StandardErrorPath</key><string>$DIR/toolbox.log</string>
</dict></plist>
PL
    launchctl bootstrap "gui/$(id -u)" "$LA/com.github.jbeck22.toolbox.plist"
  else
    local DESK="$HOME/Library/Application Support/Claude/claude_desktop_config.json"
    cat > "$LA/com.github.jbeck22.toolbox.push.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.github.jbeck22.toolbox.push</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$APP/toolbox.py</string><string>push</string></array>
  <key>WatchPaths</key><array>
    <string>$CLAUDE/agents</string><string>$CLAUDE/skills</string><string>$CLAUDE/commands</string>
    <string>$CLAUDE/plugins</string><string>$CLAUDE/plugins/installed_plugins.json</string>
    <string>$CLAUDE/settings.json</string><string>$DESK</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>StartInterval</key><integer>1800</integer>
  <key>ThrottleInterval</key><integer>20</integer>
  <key>StandardOutPath</key><string>$DIR/toolbox.log</string>
  <key>StandardErrorPath</key><string>$DIR/toolbox.log</string>
</dict></plist>
PL
    launchctl bootstrap "gui/$(id -u)" "$LA/com.github.jbeck22.toolbox.push.plist"
  fi
}

install_linux() {
  command -v systemctl >/dev/null || { echo "systemd not found - skipping background job. Run 'toolbox serve' or 'toolbox push' yourself."; return; }
  local U="$HOME/.config/systemd/user"; mkdir -p "$U"
  if [ "$MODE" = local ]; then
    cat > "$U/toolbox.service" <<UNIT
[Unit]
Description=Toolbox catalog of installed Claude agents and skills

[Service]
ExecStart=$PY $APP/toolbox.py ${SERVE_ARGS[*]}
Restart=on-failure

[Install]
WantedBy=default.target
UNIT
    systemctl --user daemon-reload && systemctl --user enable --now toolbox.service
  else
    cat > "$U/toolbox-push.service" <<UNIT
[Unit]
Description=Push installed Claude agents and skills to a Toolbox server

[Service]
Type=oneshot
ExecStart=$PY $APP/toolbox.py push
UNIT
    cat > "$U/toolbox-push.path" <<UNIT
[Unit]
Description=Watch Claude folders for Toolbox

[Path]
PathChanged=$CLAUDE/agents
PathChanged=$CLAUDE/skills
PathChanged=$CLAUDE/commands
PathChanged=$CLAUDE/plugins
PathChanged=$CLAUDE/settings.json

[Install]
WantedBy=default.target
UNIT
    cat > "$U/toolbox-push.timer" <<UNIT
[Unit]
Description=Periodic Toolbox push

[Timer]
OnBootSec=2min
OnUnitActiveSec=30min

[Install]
WantedBy=timers.target
UNIT
    systemctl --user daemon-reload && systemctl --user enable --now toolbox-push.path toolbox-push.timer
  fi
}

if [ "$SERVICE" = 1 ]; then
  remove_services
  if [ "$OS" = Darwin ]; then install_mac; else install_linux; fi
fi

echo
if [ "$MODE" = push ]; then
  say "Sending your inventory to $("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["server_url"])' "$DIR/config.json")…"
  "$PY" "$APP/toolbox.py" push --force || echo "Push failed - check server_url and token in $DIR/config.json"
  echo
  if [ "$SERVICE" = 1 ]; then say "Done. Toolbox re-sends your list whenever you install or remove agents, skills, commands or plugins."
  else say "Installed. Run 'toolbox push' whenever you want to update the server."; fi
else
  if [ "$SERVICE" = 1 ]; then
    sleep 2
    say "Done. Toolbox is running at http://localhost:$PORT"
    if [ "$OS" = Darwin ]; then open "http://localhost:$PORT" 2>/dev/null || true; fi
  else
    say "Installed. Run: $DIR/bin/toolbox html --open   (or: toolbox serve)"
  fi
fi
echo "Command: $DIR/bin/toolbox   Settings: $DIR/config.json   Log: $DIR/toolbox.log"
