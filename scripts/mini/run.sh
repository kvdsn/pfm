#!/bin/bash
# What the be.vdsn.pfm.app LaunchAgent runs on the Mac mini: rebuild the frontend when its sources are
# newer than the build, then run the app on 127.0.0.1:8000. PFM_BACKUP_DIR comes from the plist.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
cd "$REPO/frontend" || exit 1
stamp() { date '+%Y-%m-%d %H:%M:%S'; }

built=dist/index.html
if [ ! -e "$built" ] || [ -n "$(find src index.html package.json package-lock.json vite.config.* -newer "$built" 2>/dev/null | head -1)" ]; then
  echo "$(stamp) frontend sources changed: building"
  if [ ! -e node_modules/.package-lock.json ] || [ package-lock.json -nt node_modules/.package-lock.json ]; then
    npm ci --no-audit --no-fund || echo "$(stamp) npm ci failed"
  fi
  if ! npm run build; then
    echo "$(stamp) frontend build failed"
    [ -e "$built" ] || exit 1  # no build at all: nothing to serve
    echo "$(stamp) serving the previous build"
  fi
fi

cd "$REPO" || exit 1
echo "$(stamp) starting pfm ($(git rev-parse --short HEAD))"
exec env -u PFM_HOME PYTHONPATH="$REPO/backend" "$REPO/.venv/bin/python" -m pfm
