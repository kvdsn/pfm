# Child support

A Forecast section that shows, month by month, what the owner pays in child support, indexed to the Belgian health index, and feeds those amounts into the forecast.

## Decisions (from the owner, 12 Dec 2026)

- **Payees:** two, both paid from **Personal**: the co-parent, and a common account that is not in pfm. Each payee has a label the owner types in (stored in the database, never in code). Allow any number of payees, but the UI is built for two.
- **Index rule:** the agreement indexes yearly, but the owner indexes **every month**. The amount for month *m* is
  `base amount × index(m − 1) / reference index`, rounded to the cent.
  `index(m − 1)` is the health index of the month before (the latest one published when the payment is made).
- **New base:** the owner enters both new amounts and the **start month**. The reference index month defaults to the month before the start month and can be changed. Earlier bases stay as history; the latest base whose start month is ≤ *m* applies.
- **Index figures:** downloaded from **Statbel** (health index, base 2013 = 100), **only when the owner clicks "Update health index"**. Nothing goes out automatically. The download sends no data of the owner's. If it fails, the error says so and the owner can type a month's figure in by hand.
- **Future months** (index not yet published): last known index × (1 + trend)^(months ahead / 12), where trend = latest index / index 12 months earlier − 1. Shown as estimated.
- **Show monthly amounts only:** no extra column for the agreement's yearly minimum.
- **Actuals:** compare each past month with the transfers actually made and flag a gap.

## Backend

New module `core/child_support.py`; endpoints in `server.py`.

**Tables** (in `SCHEMA`, `CREATE TABLE IF NOT EXISTS`, no migration needed):

- `health_index(month TEXT PRIMARY KEY  -- 'YYYY-MM', value REAL NOT NULL, source TEXT NOT NULL CHECK(source IN ('statbel','manual')), updated_at TEXT NOT NULL)`
- `child_support_payees(id, label TEXT NOT NULL, recurring_item_id INTEGER REFERENCES recurring_items(id) ON DELETE SET NULL, created_at, updated_at)`
- `child_support_bases(id, payee_id INTEGER NOT NULL REFERENCES child_support_payees(id) ON DELETE CASCADE, start_month TEXT NOT NULL, amount_cents INTEGER NOT NULL CHECK(amount_cents > 0), reference_month TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_at, UNIQUE(payee_id, start_month))`

**Statbel download:**

- One constant holds the URL of Statbel's open-data file for the consumer price and health index. Find the current file on statbel.fgov.be (open data, consumer price index / health index). Prefer a CSV or TXT (zip) format that the standard library can read; add no new dependency unless there is no other way.
- Use `urllib.request` with a timeout of about 15 s and a generic User-Agent. Parse only the health index rows, base 2013 = 100, into `{month: value}`.
- Upsert into `health_index` with source `statbel`. A Statbel figure replaces a manual one for the same month. Return how many months were added or changed and the latest month.
- Failures (no network, changed format, empty result) raise `ValueError` with a message that says what failed and that the figure can be typed in by hand. Never a partial write: parse everything first, then write in one transaction.
- Tests never touch the network: test the parser on a small made-up fixture in the same format, and mock the download.

**Calculation** (`monthly_schedule(db, start, end)`):

- For each month and payee: the base in force, the index month used (*m* − 1), the index value, whether it is actual or estimated, and the amount in cents.
- Months before a payee's first base: no amount. No index known at all: return a clear state (`index_missing`) rather than guessing.
- If the reference month's index is missing, that base can't be computed: say which month is missing.

**Forecast:** when a payee is linked to a confirmed recurring item (`recurring_item_id`), `_recurring_lines` in `core/forecast.py` uses the indexed amount (negative, expense) for that item's occurrences from the payee's first base start onward, instead of the item's own amount schedule. The category, day of month and cadence stay the item's. Do it inside the shared `_projection` path so every caller (forecast, snapshots, director loan, corporate tax) sees the same numbers. Unlinked payees show in the section but don't change the forecast; the section says so.

**Actuals:** for each past month since the first base, sum the live (not soft-deleted) transactions that belong to the linked recurring item in that month, using the matching `core/recurring.py` already uses for that item. Flag the month when nothing was paid or when it differs from the expected amount by €1 or more; return expected, actual and difference.

**Endpoints:**

- `GET /api/child-support?start=YYYY-MM&end=YYYY-MM`: payees, bases, the monthly schedule with actuals and flags, the latest index month, and the trend used. Default range: the first base's start month (or 12 months back) to the end of `forecast_end_year`.
- `POST/PATCH/DELETE /api/child-support/payees[/{id}]`: label and linked recurring item (Personal items only).
- `POST /api/child-support/bases`: start month, reference month (optional), and an amount per payee, in one call. `DELETE /api/child-support/bases/{id}`.
- `GET /api/health-index`, `PUT /api/health-index/{month}` (manual figure), `POST /api/health-index/refresh` (the Statbel download).
- Validation errors are `ValueError` (400), unknown ids are `LookupError` (404).

## Frontend

A **Child support** section on the Forecast page's **Inputs** tab (`PlanView.tsx`, or a new `ChildSupportSection.tsx` it renders), following the existing settings sections: a summary that opens with Edit.

- **Summary:** this month's amount per payee and the total, the latest index month with its value, and an **Update health index** button. After an update: "Added N months; latest is <month>". On failure, show the backend's message next to the button and a way to type the figure in.
- **Edit:** payees (label, linked recurring payment from Personal), the list of bases with **Set new base** (start month, an amount per payee, optional reference month, note), and manual index entry for a month.
- **Monthly table:** month, index month and value (estimated values marked in text, not only by color), amount per payee, total, and for past months the amount paid and a flag with the difference. Must fit at 1024 px and 850 px without horizontal scrolling.
- **States:** loading, error, and empty ("No child support set up yet" with a **Set first base** action; "No health index figures yet" with **Update health index**).
- Words: "health index", "base", "reference month", "payee" everywhere, one name per idea. Buttons are verb plus object. Use the CSS tokens; no hard-coded colors. No keyboard shortcut hints on buttons.

## Other changes

- **Local-only rule:** update AGENTS.md (Rules → Privacy) and README.md: the app stays local-only; the one exception is the health index download from Statbel, which runs only when the owner clicks it and sends no data.
- **Docs:** add the behavior to docs/REQUIREMENTS.md (Forecast); add `core/child_support.py` and the section to the AGENTS.md code map.
- **Demo:** `python -m pfm.demo` must keep working; add a made-up payee pair, one base and a few manual index months so the section isn't empty there. Use made-up labels like "Co-parent" and "Common account".
- **Category merge/remove:** nothing to do (payees point at recurring items, which already follow).

## Tests

- Backend (`tests/test_child_support.py`): the formula and rounding; base history (the right base per month); default and custom reference month; the trend estimate; missing index states; the Statbel parser on a fixture and a failed download (mocked); manual entry and its replacement by a Statbel figure; forecast integration (the linked recurring item's lines use the indexed amounts, unlinked payees change nothing); the actuals flags; the endpoints.
- Frontend: the section's loading, empty, error and filled states, and the new-base form.
- Run the full checks from AGENTS.md: backend tests, `tsc`, vitest, and `npm run layout-check`.
