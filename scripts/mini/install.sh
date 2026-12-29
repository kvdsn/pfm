#!/bin/bash
# Set up the app on the Mac mini as the be.vdsn.pfm.app LaunchAgent.
#   scripts/mini/install.sh <backup folder> [--no-load]
# Makes .venv from requirements.lock (Python: $PFM_PYTHON, default uv's Python 3.13; a LaunchAgent on the
# Command Line Tools' Python can't open the Proton Drive folder),
# writes ~/Library/LaunchAgents/be.vdsn.pfm.app.plist with the backup folder in its environment, and
# loads it unless --no-load. PFM_ALLOWED_HOSTS (comma-separated names, no port) lists the names the app
# answers on besides localhost, and PFM_BILLIT_KEYCHAIN ("service/account") the Keychain entry with the Billit API key;
# without them, the values in the current plist are kept. The backup folder is never written into the repository.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
LABEL=be.vdsn.pfm.app
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOGS="$HOME/Library/Logs/pfm"
PYTHON="${PFM_PYTHON:-$(/opt/homebrew/bin/uv python find 3.13)}"

BACKUP_DIR="${1:-}"
LOAD=1
[ "${2:-}" = "--no-load" ] && LOAD=0
if [ -z "$BACKUP_DIR" ] || [ ! -d "$BACKUP_DIR" ]; then
  echo "Usage: $0 <existing backup folder> [--no-load]" >&2
  exit 2
fi

if [ ! -x "$REPO/.venv/bin/python" ]; then
  "$PYTHON" -m venv "$REPO/.venv"
fi
"$REPO/.venv/bin/python" -m pip install --quiet --upgrade pip
"$REPO/.venv/bin/python" -m pip install --quiet -r "$REPO/requirements.lock"

ALLOWED_HOSTS="${PFM_ALLOWED_HOSTS:-$(plutil -extract EnvironmentVariables.PFM_ALLOWED_HOSTS raw -o - "$PLIST" 2>/dev/null || true)}"
case "$ALLOWED_HOSTS" in *"Could not extract"*) ALLOWED_HOSTS="" ;; esac
[ -n "$ALLOWED_HOSTS" ] || echo "PFM_ALLOWED_HOSTS is not set: the app will answer only on localhost" >&2

BILLIT_KEYCHAIN="${PFM_BILLIT_KEYCHAIN:-$(plutil -extract EnvironmentVariables.PFM_BILLIT_KEYCHAIN raw -o - "$PLIST" 2>/dev/null || true)}"
case "$BILLIT_KEYCHAIN" in *"Could not extract"*) BILLIT_KEYCHAIN="" ;; esac

mkdir -p "$LOGS" "$(dirname "$PLIST")"
xml() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$(xml "$REPO/scripts/mini/run.sh")</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PFM_BACKUP_DIR</key><string>$(xml "$BACKUP_DIR")</string>
    <key>PFM_ALLOWED_HOSTS</key><string>$(xml "$ALLOWED_HOSTS")</string>
    <key>PFM_BILLIT_KEYCHAIN</key><string>$(xml "$BILLIT_KEYCHAIN")</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <!-- The GUI login session (auto-login), where the Proton Drive folder is reachable. -->
  <key>LimitLoadToSessionType</key><string>Aqua</string>
  <key>StandardOutPath</key><string>$(xml "$LOGS/app.log")</string>
  <key>StandardErrorPath</key><string>$(xml "$LOGS/app.log")</string>
</dict>
</plist>
PLIST
plutil -lint "$PLIST"

if [ "$LOAD" = 1 ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  echo "Loaded $LABEL; log: $LOGS/app.log"
else
  echo "Wrote $PLIST (not loaded)"
fi
