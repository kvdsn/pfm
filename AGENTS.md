# Agent Instructions

A local-only personal finance manager: it imports bank and card exports, categorizes transactions with priority-ordered rules, and reports and forecasts Personal, Business and Kids finances by year. Backend: FastAPI and SQLite (`backend/pfm`). Frontend: React, TypeScript and Vite (`frontend/src`), built to `frontend/dist` and served by the backend. There is a single user, the owner, who reviews the work. User-facing behavior is in README.md, docs/REQUIREMENTS.md and docs/CATEGORIZATION_RULES.md; read those before changing behavior.

## Run, build, test

- **Where it runs:** the owner's live app runs on the Mac mini (`ssh homeserver`, since 20 Dec 2026) as the LaunchAgent `be.vdsn.pfm.app`, from `~/Developer/pfm` there on `main`, on 127.0.0.1:8000, with Python 3.13 (uv's; the Command Line Tools' Python 3.9 there can't reach the Proton Drive backup folder from a LaunchAgent). The owner reaches it through Tailscale Serve (port 8443) or `ssh -L 8000:127.0.0.1:8000 homeserver`. Code is changed on the MacBook and pushed; `docs/plans/move-to-mac-mini.md` has the details.
  - **Setup:** `scripts/mini/install.sh <backup folder>` (venv from `requirements.lock`, the plist with `PFM_BACKUP_DIR` and `PFM_ALLOWED_HOSTS`, load); `scripts/mini/run.sh` rebuilds the frontend on start when its sources changed. Log: `~/Library/Logs/pfm/app.log` on the mini.
  - **The MacBook** has no live database: its old copy is archived as `data/finance-before-mini-2026-12-20.sqlite3`. Never start the app there on port 8000 against `data/`: it would silently create an empty database.
- **Database:** `data/finance.sqlite3` on the mini. The whole `data/` folder is git-ignored. Copies of imported files are in `source-data/` in the backup folder (in `data/` only when `PFM_BACKUP_DIR` is unset).
  - Leave `PFM_HOME` unset.
  - `PFM_BACKUP_DIR` is the user's synced backup folder. Read it from the mini's plist (`plutil -p ~/Library/LaunchAgents/be.vdsn.pfm.app.plist`) or ask, and never write it into the repo.
  - An empty app usually means `PFM_HOME` is set or the database is missing: the app silently creates an empty one.
- **`PFM_ALLOWED_HOSTS`** (in the mini's plist) holds the names the app answers on besides localhost. A new address must be added there first, or the app answers it with "Invalid host header". Never write the name into the repo. `kickstart` doesn't reread the plist; after changing it, use `launchctl bootout` and `bootstrap`.
- **`PFM_BILLIT_KEYCHAIN`** (in the mini's plist, `service/account`) names the Keychain entry with the Billit API key, possibly another app's. Without it "Fetch transactions" isn't shown. Never write its value or the key into the repo, a log or a card.
- **Start the app by hand** (tests, demo) with absolute paths, because a relative `.venv/bin/python` fails from `frontend/`:
  `cd <repo> && env -u PFM_HOME PFM_BACKUP_DIR=<backup folder> PYTHONPATH=<repo>/backend <repo>/.venv/bin/python -m pfm`
  It serves `http://127.0.0.1:8000`. On start, `initialize` migrates the schema, after a "before upgrade" backup when needed.
- **Before handing back:** commit and push, then update and restart the live app: `ssh homeserver 'cd ~/Developer/pfm && git fetch -q origin main && git merge --ff-only origin/main && launchctl kickstart -k gui/501/be.vdsn.pfm.app'`. The restart rebuilds the frontend when needed; check the log for "starting pfm (<commit>)". Run `cd frontend && npm run build` on the MacBook too when you test there.
- **Checks:**
  - **Backend:** `.venv/bin/python -m unittest discover -s tests`. Tests clear `PFM_BACKUP_DIR`/`PFM_HOME` themselves; keep it that way.
  - **Frontend:** `cd frontend && npx tsc --noEmit -p . && npm test` (vitest, jsdom).
  - **Layout:** `cd frontend && npm run layout-check`.
- **Data-changing tests** (restore, apply, undo, merge, import) never run on the live database:
  1. Copy it on the mini with SQLite's backup API to `/tmp`, `scp` it to the scratchpad, and delete the mini's copy.
  2. Run a second server on the MacBook on port 8001 with `PFM_HOME`/`PFM_BACKUP_DIR` pointing at the copy: `python -c "import uvicorn; uvicorn.run('pfm.server:create_app', factory=True, port=8001)"`.
  3. Delete the copy afterwards.
- **Layout check:** it reads `http://127.0.0.1:8000`, so open the tunnel first (`ssh -fN -L 8000:127.0.0.1:8000 homeserver`), or point `PFM_URL` at a port-8001 copy.

## Code map

**Backend** (`backend/pfm`):
- **`server.py`:** every `/api/*` endpoint in `create_app`.
  - `safety_backup()` runs before risky endpoints.
  - `check_writes` and `TrustedHostMiddleware`: writes must be same-origin and `application/json`, also without a body (`api.ts` adds the header); only `FILE_UPLOAD_PATH` takes another type. Scripts and tests that write must send that header.
  - `LookupError` maps to 404 and `ValueError` to 400.
- **`core/database.py`:** schema, `connect()` (one connection per call), `initialize()` with migrations, and backups (create, list, prune, restore).
- **`demo.py`:** `python -m pfm.demo` builds a demo database from made-up KBC exports through the normal import. Keep it working when imports, categories or forecast settings change; `tests/test_demo.py` checks it.
- **Importing and accounts:**
  - `core/parsing.py`: KBC and Belfius CSVs, and duplicate fingerprints.
  - `core/revolut.py`: Revolut, keyed as `REVOLUT-CURRENT-EUR`.
  - `core/card_exports.py`: KBC card CSVs and Belfius card PDFs.
  - `core/belfius_statements.py`: Belfius account statement PDFs, and `StatementMatcher`, which recognizes their transactions in CSV rows.
  - `core/imports.py`: staging, committing and undoing imports, accounts, and the accounts overview with its balance check (`_balance_checks`).
  - `core/import_status.py`: whether last month is fully imported, per account (`import_status` in the accounts overview); `account_fetches` remembers fetches that found nothing new.
  - `core/billit.py`: the read-only client for Billit (GET, two paths) and the mapping to KBC-shaped rows. `core/billit_texts.py` rewrites Billit's texts to the wording of the banks' exports, which rules, `describe.py` and `refresh_card_settlements` read. `stage_fetched` in `core/imports.py` stages what is new; `scripts/billit_trial.py` compares Billit with exports. `scripts/billit_documents.py` (read-only, for the skill `accountant-documents` in `.claude/skills/`) lists the quarter's business transactions without an invoice in Billit; only this script also reads `/v1/orders` and `/v1/toProcess`.
  - `core/source_files.py`: copies of imported files, in the backup folder. A failed copy is never fatal.
- **`core/statements.py`:** card statements and `refresh_card_settlements`. `statement_rows` replays its carried-credit logic for display; keep the two in sync.
- **`core/child_support.py`:** child support: payees, their bases and extras (a price times a count per month, unindexed), the health index (Statbel's figures, downloaded only on the owner's click, or typed in by hand), the monthly schedule (each base indexed every 1, 3, 6 or 12 months) with actuals, and the indexed amounts a linked recurring item pays in the forecast.
- **Transactions and categories:**
  - `core/describe.py`: raw bank texts to a merchant and one detail line.
  - `core/rules.py`: matching, impact preview, and save, apply and delete.
  - `core/transactions.py`: listing and search, category edits, suggestions, and triage groups. Groupings share `_alike_key` (merchant ignoring case, plus kind).
  - `core/categories.py`: list, add, rename, merge and remove. Merge and remove keep budgets, recurring items and forecast settings in step.
  - `core/annotations.py`: notes and follow-ups.
  - `core/budgets.py`: yearly category budgets.
- **`core/reports.py`:** the yearly report, balance history, own-transfer detection (`OWN_TRANSFER_SQL`, `COUNTED_SQL`), and the chain order of an account's rows (`CHAIN_ROWS_SQL`, `CHAIN_ORDER_SQL`).
- **Forecasting:**
  - `core/recurring.py`: recurring payment detection and the stored decisions. `follows` decides which transactions an item follows (group, start date, `match_text`); every caller uses it.
  - `core/forecast.py`: the forecast for all entities at once, the backtest and the consulting check.
  - `core/forecast_settings.py`: settings (defaults resolved at read time), salary, day rates, days off, and the Belgian calendar.
  - `core/forecast_history.py`: the monthly forecast snapshots (taken by `GET /api/forecast`) and the forecast-vs-reality comparison.
  - `core/forecast.py` also builds the shared `_projection(context)` (lines, assumptions, indexes, closings, flags): every caller (forecast, director loan, corporate tax, snapshots) uses it, never `_project` + `_balances` directly. With `loan_interest_auto` it solves the loan interest lines (source `loan_interest`) as a fixed point.
  - `core/forecast.py` also builds Business's `money_plan` (buffer target and room per year). The horizon is `forecast_end_year`.
  - `core/liquidation_reserve.py`: reserves formed and paid out (lines with source `reserve`, run after the later-year corporate tax); payouts are movements of the director loan (`loan_movements` in `core/director_loan.py`, shared with the money plan).
  - `core/payout_routes.py`: the ways to take money out, compared per 1,000 net (`GET /api/forecast/payout-routes`).
  - `core/planned.py` (including purchases paid by dividend: three lines sharing `dividend_group`; booking against transactions and the match suggestions), `core/corporate_tax.py` (its `_profit` adds the owner's rules for the profit as booked: recovered VAT, depreciation, loan interest, benefits in kind (income and remuneration alike: only the reduced-rate threshold moves), disallowed costs, and counting by the month earned via `_work_month`), `core/director_loan.py` and `core/reimbursements.py`: the remaining models.

**Frontend** (`frontend/src`):
- **`App.tsx`:** global state, the page switch, the Forecast switch (`pfm.showForecast` in localStorage), and every global keyboard shortcut. Its data loading is in `dataHooks.ts` (report, transactions, balance history, budgets, forecast vs reality), each with a guard against late responses.
  - **Which part keys act on:** the Forecast and Accounts pages each have several parts, and `section` remembers the one last clicked, so N and the arrow keys act there.
  - **Always-mounted file input:** browsers open a file chooser only during a user gesture, so I and N use this input.
- **Overview:**
  - `TopBar.tsx`: the top bar and footer.
  - `YearOverview.tsx`: the year table. `forecast.ts` adds the projections and `budgets.ts` the pace rule.
  - `TransactionsPanel.tsx`: the transactions table, its sticky header and details dock, and statement rows. Sorting is in `transactionSort.ts`.
  - `CategoryCellEditor.tsx`: the inline category autocomplete.
- **Full pages:**
  - `TriageView.tsx`
  - `PlanView.tsx`: the Forecast page: a summary strip, then three tabs (Outlook, Check, Inputs; the tab lives in `App.tsx` as `forecastTab`, and every panel stays mounted, hidden when not shown). Settings sections show a summary and open with Edit. It holds `ForecastVsReality.tsx`, `RecurringView.tsx` and `ChildSupportSection.tsx` (the child support section on Inputs, Personal only).
  - `RulesView.tsx`
  - `CategoriesView.tsx`
  - `AccountsView.tsx`: with `Imports.tsx`, and `Backups.tsx` below it.
- **Shared:**
  - `ShortcutsDialog.tsx`: `SHORTCUT_GROUPS`, the only list of shortcuts.
  - `hooks.ts`, `Dialog.tsx`, `Toast.tsx`, `BalanceChart.tsx`, `Icon.tsx` (design-system sprite icons), `api.ts` and `types.ts`.
  - **`ds/` (`frontend/src/ds`, `frontend/public/ds`):** copies of the shared design system (v0.2.0) — tokens, `ds.css`, the icon sprite, favicons and manifest. Never edit them in pfm; change the design system and re-copy with the design system's `tools/sync.sh pfm`. `ds.css` loads first (imported in `main.tsx`) and puts everything in `@layer ds.*`, so pfm's own rules always win; `<html data-app="pfm">` picks the purple accent.
  - **`styles.css`:** pfm's own styles on top of `ds.css`: only app-level tokens (`--highlight`, `--highlight-border`, `--current-tint`, `--text-dense`, derived from ds tokens so they need no dark-mode copy) and pfm-only patterns (top bar, year table, transactions table with its sticky header and details dock). Colours, type, radii and shadows come from ds tokens — use them, never hard-coded colors. `--font-mono` is only for raw bank text.

**Tests:** `tests/test_*.py` for the backend. Frontend tests are `*.test.tsx` next to their component.

## Invariants

- **Entities:** Personal, Business and Kids (`ACCOUNT_TYPES`) are fully separate, and each has a protected `Uncategorized`.
  - **Adding an entity:** extend `ACCOUNT_TYPES`, the `AccountType` Literal in `server.py`, and `ACCOUNT_TYPES` in `types.ts`.
  - **Stale CHECKs:** the `account_type` and `match_mode` CHECKs are derived from code. SQLite can't alter a CHECK, so `initialize` rebuilds stale tables (`_rebuild_stale_tables`).
- **Rules:**
  - **Match modes:** `contains`, `word` and `exact`. The frontend mirrors word matching in `wordPattern` (`ruleFields.ts`).
  - **Priority:** the first match in priority order wins.
  - **Who set it:** `category_source` (`rule`, `manual`, `default`) and `category_rule_id` record who set a category.
  - **Saving** changes nothing. **Applying** sets what the rule decides, except `manual`, and releases what it no longer decides. **Deleting** moves only its own transactions to Uncategorized.
- **Income and expense** come from the category's `is_income`, never from a `flow_type`. `REPORT_FLOW_SQL` and `report_flow_type` must agree, so a year-table row lists exactly the transactions in its total.
- **Settings:** every key in `forecast_settings.DEFAULTS` must also be a field of `ForecastSettingsUpdate`, or the endpoint drops it silently. A test checks this.
- **Forecast:**
  - Role categories and closed categories never get a baseline.
  - Planned items are booked only on the owner's confirmation (`planned_items.transaction_id`, `planned_match_dismissals`). A booked item with a live transaction leaves the forecast; an unbooked one dated up to 60 days back counts at today, older ones drop out (`load_planned`).
  - Corporate tax comes only from planned items, except after next year: a year with none planned or booked gets the estimate (`project_later_years`).
  - Recurring candidates are never stored. Only confirmed or ignored decisions are.
  - Snapshots are taken once per month and never replaced. Category merge and remove repoint their lines.
- **New tables** (budgets, forecast, recurring, reimbursements) come from `SCHEMA` with `CREATE TABLE IF NOT EXISTS`, so they need no migration backup. New columns go through `ADDED_COLUMNS` with a backfill.
- **Balances:**
  - **Chain order:** within one export, file order is the bank's running-balance order, and `row_number` only compares within an import. Order rows with `CHAIN_ROWS_SQL` and `CHAIN_ORDER_SQL`, never by date and `row_number` alone.
  - **By booking date:** a day's closing balance is the opening balance plus everything booked up to that day, so month balances agree with the year table.
- **Fetched transactions** have the fingerprint `billit:<id>` and value dates only.
  - **Same payment:** an export's row and a fetched transaction are the same when value date and amount match, counted one by one. An account linked to Billit through both CODA and PSD2 can have a payment there twice, so equal payments of two links count once unless they clearly name different payees (`_merge_links`). An export takes them over in place (`_take_over`: same id, note and manual category) and moves them to its own import.
  - **Balances** are derived: after every commit and undo, `_chain_fetched_balances` puts them in a gap between two exports or after the last one, and sets their booking date and balance from that. `CHAIN_ORDER_SQL` puts them after an export's rows of the same day.
  - **Equal payments** are paired by counterparty first (`_pair_equal_payments`), but a different account number never rules a pair out.
- **Belfius statement PDFs** have the fingerprint `belfius-pdf:<closing date>:<statement>:<number>`. Their rows count as an export's. An import of the PDF skips what a CSV has (`_prepare_statement_pdf`); a later CSV adds its details to them (`_take_over`), but they keep their import, place and printed balance, so undoing the CSV leaves them. Equal payments are paired oldest first.
- **Card statements** replace the settlement that paid them (`replaced_by_statement_id`).
- **Soft delete:** removed transactions get `deleted_at`. Statement totals still count them.
- **Notes and follow-ups** never change a category or a total. Undo import hard-deletes them, hence its warning.
- **Backups:**
  - Automatic backups are recognized by their note (`AUTOMATIC_BACKUP_LABELS`). The latest 20 are kept, and manual ones are never deleted.
  - Undo import, category merge or remove, and restore always back up first. Rule apply or delete backs up at most once per 30 minutes.

## Pitfalls already hit

- **Backup files:** open them read-only with `?mode=ro&immutable=1`, and build the URI with `Path.as_uri()`. `mode=ro` alone fails on WAL files, and the path may contain `@`.
- **Migrations:** try a migration on a copy of the real database first, and report what the backfill did.
- **KBC exports are not sorted by date:** a row booked late can follow rows of a later date, so the last row of a day is not that day's closing balance.
- **Test exports:** write multi-row test files newest first, as banks do; balances are read in file order.
- **Caches:** `describe.summarize` and the compared texts in `rules.py` are remembered in memory, so restart the server after changing them.
- **jsdom and key handlers:** jsdom lacks `scrollIntoView`, so call it as `?.()`. Global key handlers must ignore editable targets and open dialogs (`[role="dialog"][aria-modal="true"]`).
- **CSS specificity:** table-wide rules have beaten row-specific ones before.
- **`layout-check`:**
  - It drives Vivaldi headlessly and sometimes fails on an extension error; re-run it once.
  - A duplicated strip at the edges of its screenshots is a capture quirk.
  - It doesn't cover the transactions table, so check that table in the browser pane.

## Working with the user

- **Orchestrate by default:**
  - Do small, contained changes yourself.
  - Delegate substantial features to Sonnet sub-agents, and searches or doc syncs to Haiku, with complete briefs. Review their diffs and commit yourself.
  - Keep design decisions, data-safety calls and the final review for yourself.
- **Be efficient:**
  - Verify UI through DOM queries or small zoomed regions; take full screenshots only when the look itself must be judged.
  - Run targeted tests for small changes, and the full suites plus the layout check before committing a feature.
  - Keep briefs and reports concise.
  - The user starts a new session per topic, so rely on this file.
- **Committing:** the owner, working in `kvdsn/pfm` itself: when finished work passes its checks, commit to `main` and push without asking. Anyone else, working in a fork: commit to a branch and open a pull request; never push to `kvdsn/pfm`'s `main`. Ask first for destructive git operations, such as a force push or rewriting history.
- **Contributors without the owner's database** run the app on demo data instead: `python -m pfm.demo` builds `data/demo` (see CONTRIBUTING.md), and the "user's server" in this file means their own.

## Rules

- **Data safety:**
  - Never clear or overwrite the finance database or imported records without explicit confirmation.
  - Never commit database files, bank exports or backups.
- **The repository is public:**
  - Never put real names, IBANs, card or reference numbers, places, merchants or amounts from the user's data into code, tests, docs or commit messages. Use made-up values.
  - Never commit local paths or the backup folder.
- **Categorization:** keep the entities' data and rules separate. Ask before adding automatic classifications for ambiguous transactions. Never reapply rules without explicit confirmation.
- **Privacy:** keep the app local-only, with no external services, with two exceptions that run only on the owner's click. The Statbel health-index download in `core/child_support.py` ("Update health index") sends no data of the owner's. Billit in `core/billit.py` ("Fetch transactions", approved 29 Dec 2026) only reads, and sends nothing but the API key, the company number and a start date. The quarterly document check (`scripts/billit_documents.py`, asked for by the owner on 1 Jan 2027) reads Billit's list of invoices the same way, only when the owner starts it.
- **Docs:** after behavior changes, update the user docs.
  - **README.md:** a short overview.
  - **docs/REQUIREMENTS.md:** behavior rules and defaults.
  - **docs/CATEGORIZATION_RULES.md:** categorization behavior.
  - **docs/BACKLOG.md:** ideas, in priority order. Remove an item once it is built.

  Keep them short and about what users see. Feature plans go in `docs/plans/`. Keep this file's code map and invariants current.
- **Shortcuts:** show keyboard shortcuts only in the Keyboard shortcuts dialog (K) and its single footer hint. Never add them to buttons, labels or tooltips.
- **UI states and words:**
  - **States:** every list, table or panel that loads data shows loading, empty and error, not only the filled state. An empty state says why it is empty and offers a way out (clear the search, the first action); an error is never shown as empty.
  - **Errors** say what happened, why if known, and what to do next, next to what they concern. Never "Something went wrong" or "Invalid input", and never clear what the user typed.
  - **Buttons** are a verb plus an object ("Save rule", "Import files"). A destructive confirm repeats the action and the object ("Delete 3 rules"), never "OK" or "Yes".
  - **One name per idea** across the app: once it is a "statement", it is never also a "bill".
  - **Contrast:** text is at least 4.5:1 against the backgrounds it sits on, in both themes, and meaning never comes from color alone. `--muted` is the faintest text color allowed (`--faint` never for text); check a new token before using it for text.
- **Layout:**
  - **Widths:** optimize for 1728px, the owner's width. The top bar is one row from 1680px, and full-page views should use the width. Tables must still fit at 1024px and 850px without horizontal scrolling.
  - **Checks:** after layout or styling changes, run `npm run layout-check`, review its screenshots in `frontend/layout-screenshots/`, and check the affected views in the browser pane. The user's screenshot review is part of done.
