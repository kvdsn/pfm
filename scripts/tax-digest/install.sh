#!/bin/zsh
# Installs the monthly tax digest on the machine that runs it (the Mac Mini).
# Usage: install.sh /full/path/to/the/folder/for/digests
# Copies the scripts to ~/tax-digest, writes config.zsh (the output folder stays out of the repo),
# and (re)loads the launchd job be.vdsn.pfm.tax-digest. It does not run the job.
set -eu
HERE=${0:A:h}
[[ $# -eq 1 ]] || { print "usage: install.sh <digest folder>"; exit 2; }
DEST="$HOME/tax-digest"; LABEL=be.vdsn.pfm.tax-digest
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$DEST" "$HOME/Library/LaunchAgents"
cp "$HERE/fetch.py" "$HERE/prompt.md" "$HERE/run.sh" "$DEST/"
chmod +x "$DEST/run.sh"
[[ -f "$DEST/config.zsh" ]] || print -r -- "OUT=${(q)1}" > "$DEST/config.zsh"
sed "s|__HOME__|$HOME|g" "$HERE/$LABEL.plist" > "$PLIST"
plutil -lint "$PLIST"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
print "installed $LABEL (3rd of each month, 08:00); not started"
