# Move the app to the Mac mini

Planned and **done 20 Dec 2026** (all four decisions as recommended; P3 changed during the move, see below). Goal: the real app runs on the Mac mini (`homeserver`) as a LaunchAgent, so it keeps running with the MacBook closed and survives reboots. The MacBook keeps the code and the sessions that change it; the mini runs the app and holds the only live database.

Nothing in this file names the backup folder, account names or amounts: they stay on the machines.

## What was found (20 Dec, read-only checks)

- **MacBook:** the app was started by hand (no LaunchAgent) on the Command Line Tools' Python 3.9.6, from `.venv` (fastapi 0.128.8, starlette 0.49.3, pydantic 2.13.5, uvicorn 0.39.0, pypdf 6.21.1). `data/` holds `finance.sqlite3` (5.4 MB, WAL mode, empty `-wal`), `manual-backups/` (4 copies from November) and `demo/`. Backups go to a Proton Drive folder (`PFM_BACKUP_DIR`), whose `source-data/` holds the copies of imported files (15 MB).
- **Mini** (macOS 27.2.1): the same Command Line Tools Python 3.9.6, Homebrew with node 26 and uv. `~/Developer/pfm` is cloned on `main` (kept current by `be.vdsn.home-server.repo-sync`, fast-forward only) with no `.venv`, no `data/` and no `frontend/dist`. Proton Drive is signed in, and the pfm backup folder is at the same absolute path with the same 33 backups; `source-data/` there is online-only (placeholders until opened). Tailscale Serve already maps the mini's tailnet address (port 443) → another app on `127.0.0.1:8501`; port 8000 is free. `be.vdsn.pfm.tax-digest` runs there and doesn't touch the database. `pfm-ds-work` (an overnight design-system branch) is left alone.

## Decisions (asked 20 Dec)

| # | Question | Recommended |
|---|---|---|
| P1 | How to reach the app | **Tailscale Serve on its own port**, `https://<mini tailnet name>:8443` → `127.0.0.1:8000`, tailnet only. The app keeps listening on 127.0.0.1: it has no login and holds all the finance data, so never the plain LAN. Until the MacBook's Tailscale runs: `ssh -L 8000:127.0.0.1:8000 homeserver`, which also keeps `http://127.0.0.1:8000` working for the layout check. |
| P2 | Backup folder on the mini | **The same Proton Drive folder**, at the same absolute path, so backup history continues. Set only in the mini's plist, never in git. |
| P3 | Python | Keep 3.9.6 for the move. **Changed during the move, with the user's OK:** a LaunchAgent on the Command Line Tools' Python 3.9 gets "Operation not permitted" on the Proton Drive folder (macOS privacy control; allowing the prompt didn't help), while uv's Python 3.13, which myhome's agents already use, has access. The mini runs on 3.13.18 with the same package versions; all 534 backend tests pass there. |
| P4 | The MacBook's copy afterwards | **Rename it** to `data/finance-before-mini-2026-12-20.sqlite3` (kept as an archive), so no MacBook start can silently write to a stale copy. |

## Code (one commit, before the cut-over)

- `scripts/mini/run.sh`: what the LaunchAgent runs. Builds the frontend when `frontend/dist` is missing or older than the newest file in `frontend/src` (`npm ci` only when `package-lock.json` changed), then `exec`s `.venv/bin/python -m pfm` with `PFM_HOME` unset. The backup folder comes from the plist's environment.
- `scripts/mini/install.sh <backup folder>`: makes `.venv` (if missing) from `requirements.lock` with the given Python, writes `~/Library/LaunchAgents/be.vdsn.pfm.app.plist` (RunAtLoad, KeepAlive, `PFM_BACKUP_DIR` in its environment, log in `~/Library/Logs/pfm/app.log`), and loads it. Nothing personal in the repo: the folder is an argument.
- `requirements.lock`: today's exact versions from the MacBook's `.venv` (`pip freeze`), so the mini gets the same packages.
- After a code change: push from the MacBook, then `ssh homeserver 'cd ~/Developer/pfm && git fetch -q origin main && git merge --ff-only origin/main && launchctl kickstart -k gui/501/be.vdsn.pfm.app'` (the restart rebuilds the frontend when needed). repo-sync pulls too, but never restarts; the running app keeps its code until the next restart, and `run.sh` rebuilds on start, so a reboot never pairs new backend code with an old frontend.
- AGENTS.md and README: the app runs on the mini; "restart the user's server" becomes the command above; data-changing tests copy the database from the mini (`ssh homeserver sqlite3 … ".backup …"` then `scp`) and run on the MacBook's port 8001 as before; the layout check uses the tunnel or `PFM_URL`.

## Steps

Prep (nothing changes for the running app):

1. [x] Commit the code above; on the mini, `git pull --ff-only` and run `install.sh` **without loading** the agent; run the backend tests there (`unittest`) and `npm ci && npm run build`.
2. [x] Rehearsal: copy the database to the mini (SQLite backup API → `scp`) into a scratch folder, start the app on port 8001 with `PFM_HOME` set to it and a scratch backup folder, compare its API with the MacBook's (step 6's checks), stop it and delete the copy.

Cut-over (a few minutes without the app; **needs the user's go**):

3. [x] MacBook: stop the app (its PID on port 8000). `PRAGMA wal_checkpoint(TRUNCATE)`, `PRAGMA integrity_check`. Record the row count of every table, the SHA-256 of `finance.sqlite3`, and save the JSON of `/api/accounts/overview` and `/api/report` for each entity (taken just before stopping).
4. [x] Copy `data/finance.sqlite3` and `data/manual-backups/` to the mini's `~/Developer/pfm/data/` (`scp`, never git). On the mini: the same SHA-256, integrity check and row counts.
5. [x] Mini: load `be.vdsn.pfm.app`; check it listens on 127.0.0.1:8000 only.
6. [x] Compare: the mini's `/api/accounts/overview` and `/api/report` (each entity) equal the MacBook's saved JSON. Make one manual backup from the app (Accounts → Backups) and see the file appear in the backup folder, with the backup list showing the old history.
7. [x] Access (P1): `tailscale serve --bg --https=8443 http://127.0.0.1:8000`; check from the mini that the page and an API call answer through it.
8. [x] MacBook: rename the old database (P4). Reboot test: `launchctl kickstart -k`, and if the user agrees, a reboot of the mini later.
9. [x] Docs: AGENTS.md, README, the front desk's `projects.md` ("runs on: mini"); tick these steps.

Roll back at any point before step 8: stop the mini's agent (`launchctl bootout gui/501/be.vdsn.pfm.app`) and start the MacBook's app again; its database is untouched until step 8.

## Result (20 Dec 2026)

- Cut over at about 19:00. The database's SHA-256, integrity check and the row counts of all 24 tables matched on both sides; the mini's `/api/accounts/overview`, `/api/accounts` and `/api/report` for each entity equal the MacBook's, before and after the switch to 3.13.
- From 16 Dec the MacBook's app had written backups to another Proton Drive folder (a session restart picked it up); those 4 backups were copied into the backup folder, which now holds the full history. A test backup ("after moving to the mini") was written there by the mini's app.
- KeepAlive restarts the app after it is killed. A reboot of the mini hasn't been tried yet.
