#!/bin/zsh
# Monthly tax news digest. Started by launchd (be.vdsn.pfm.tax-digest) on the 3rd at 08:00,
# in the GUI login session so Claude Code can use the login keychain.
# Reads four public sources (fetch.py), has Claude Code summarize them with no tools,
# writes <YYYY-MM>.md into the Proton Drive folder, and only then marks the items as seen.
set -u
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
HERE=${0:A:h}
log() { print -r -- "$(date '+%Y-%m-%d %H:%M:%S') $*"; }
[[ -f "$HERE/config.zsh" ]] && source "$HERE/config.zsh"   # sets OUT, the folder the digests go to (not in the repo)
[[ -n "${OUT:-}" ]] || { log "OUT not set: create $HERE/config.zsh (see install.sh)"; exit 1; }
STATE="$HERE/state.json"
TMP=$(mktemp -d)

[[ -d ${OUT:h} ]] || { log "Proton Drive folder missing: ${OUT:h}"; exit 1; }
mkdir -p "$OUT"

/usr/bin/python3 -I "$HERE/fetch.py" "$STATE" > "$TMP/fetched.json" || { log "fetch.py failed"; exit 1; }

/usr/bin/python3 -I - "$TMP/fetched.json" "$TMP/input.json" <<'PY'
import json, sys, datetime
d = json.load(open(sys.argv[1]))
json.dump({"today": datetime.date.today().isoformat(), "since": d["since"],
           "items": d["items"], "problems": d["problems"]}, open(sys.argv[2], "w"), ensure_ascii=False, indent=1)
PY

MONTH=$(date '+%Y-%m')
{ cat "$HERE/prompt.md"; print; print "INPUT:"; cat "$TMP/input.json"; } \
  | claude -p --model claude-sonnet-5-5 --effort medium --tools "" --no-session-persistence --disable-slash-commands \
  > "$TMP/digest.md" 2> "$TMP/claude.err"

if [[ ! -s "$TMP/digest.md" ]] || ! grep -q '^# Tax news digest' "$TMP/digest.md"; then
  log "Claude step failed or gave no digest: $(head -c 300 $TMP/claude.err) $(head -c 200 $TMP/digest.md)"
  exit 1
fi

cp "$TMP/digest.md" "$OUT/$MONTH.md"
/usr/bin/python3 -I - "$TMP/fetched.json" "$STATE" <<'PY'
import json, sys, datetime
d = json.load(open(sys.argv[1]))
json.dump({"seen": d["all_urls"], "last_run": datetime.date.today().isoformat()}, open(sys.argv[2], "w"))
PY
log "wrote $OUT/$MONTH.md"
rm -rf "$TMP"
