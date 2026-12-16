# Corporate tax profit as the accountant counts it

## Why

The corporate tax estimate (`core/corporate_tax.py`, `_profit`) counts Business's bank movements: money in and out
by payment date, costs including VAT, the building loan's payments as a cost. The accountant counts the books. On
the owner's data the two drifted apart in both directions: one year the app was far too high (customers paid many
of the previous year's invoices), the next far too low (non-cash income, VAT on costs, loan capital). A
quarter-by-quarter reconciliation against the accountant's forecast explained almost the whole gap with four
rules. The owner chose to build all four (17 Dec 2026).

The liquidation reserve (`project_reserves`) and the money plan build on `_profit`, so they follow automatically.

## The four rules

Each rule changes only the profit used for the tax, never the cash forecast. Each is off until the owner fills in
its settings, so existing results don't move.

### 1. Costs without the VAT the company recovers

- New setting `tax_vat_recovered`: `{business category id: percent recovered, 0-100}`, default `{}`.
- In `_profit`, an expense entry (booked or projected) in such a category counts as
  `cents - cents × vat_rate / (100 + vat_rate) × percent / 100`.
- Typical: accounting, IT and telecom 100%; cars partly (the owner enters the share); insurance, loans, salary 0
  (just leave them out).
- Known approximation: some payments in a category carry no VAT (reimbursements to the director, foreign
  subscriptions). Accept it; the breakdown shows the recovered VAT as its own row so it can be judged.

### 2. Building costs as booked

The books don't count loan capital as a cost; they count depreciation (all fixed assets, mainly the building) and
the loan interest.

- The owner moves the loan payments to their own Business category (e.g. "Business loan") and adds that category
  to `tax_profit_excluded`. Other building costs stay where they are and still count.
- New settings, per year: `tax_depreciation` `{year: cents}` (the yearly depreciation from the accounts or the
  accountant's forecast) and `tax_loan_interest` `{year: cents}` (from the loan's repayment table).
- A year without a value uses the latest earlier year's value (depreciation is nearly flat; interest falls slowly,
  so the owner enters future years from the table).
- Both count as costs in `_profit`, as rows "Depreciation" and "Loan interest" in the breakdown.
- Purchases the accountant depreciates (a computer, a car) should then not count in full: the owner can put them in
  an excluded category. Mention this in the Tax rules form's help text; no automation.

### 3. Amounts that never reach the bank

- New settings, per year, latest earlier year as fallback like rule 2:
  - `tax_benefits_in_kind` `{year: cents}`: the director's private use of the company's building and car (the
    payroll overview lists them per month). Built: the books count them as other operating income **and** as
    remuneration (the accountant's VA4 forecast shows remuneration above the cash payroll by more than them in
    both years), so they don't move the profit: rows "Benefits in kind" and "Benefits in kind as remuneration".
    They do count toward the reduced-rate threshold, for at most a fifth of the total remuneration (confirmed
    with Partena, BNP Paribas Fortis and KBC articles on the 2026 rules).
  - `tax_disallowed` `{year: cents}`: costs the tax office doesn't accept, added to the taxable profit, row
    "Disallowed costs".

### 4. Count by the month earned

- **Consulting income:** count each payment in the year of its month of work, using the existing
  `_work_month(payment, payment_delay_months)`. So a year's income includes payments booked or projected in the
  next year for its last months of work, and excludes payments early in the year for the previous year's work.
  - Past the forecast horizon there are no lines: for the last year of the horizon, count its last unpaid months of
    work from the projected consulting income of the latest projected month (or the day-rate model's expected
    amount, whichever `forecast.py` already provides for that month).
- **Director remuneration** (the `salary_business` role, which includes withholding and social contributions paid
  through the payroll provider): payroll for a month is calculated and paid on the first days of the next month,
  so a payment on or before `FIRST_DAYS_OF_MONTH` belongs to the month before (`_work_month` with delay 0).
- Behind a setting `tax_by_month_earned` (bool, default false).

## Settings and UI

- Every new key goes in `forecast_settings.DEFAULTS` **and** `ForecastSettingsUpdate` (a test checks this), with
  validation: percents 0-100, ids must be Business categories, years four digits, amounts ≥ 0.
- Category merge and remove keep `tax_vat_recovered` in step (`remap_settings_category`), like
  `tax_profit_excluded`.
- The corporate tax section's Tax rules form gets the new fields: a per-category VAT share list, a small per-year
  table (depreciation, loan interest, benefits in kind, disallowed costs) and the month-earned switch.
- The breakdown lists each adjustment as its own row, so the owner can compare it line by line with the
  accountant's forecast.
- States, words and contrast follow AGENTS.md; run the layout check and look at the section in the browser pane.

## Checks

- Unit tests with made-up numbers for each rule, including the horizon edge in rule 4 and the fallback year in
  rules 2 and 3.
- `tests/test_demo.py` must still pass; the demo can leave the rules off.
- On a copy of the owner's database (never the live one), with the owner's values entered, compare:
  - last year's estimate with the annual accounts' profit before tax;
  - this year's estimate with the accountant's VA4 forecast.
  Report both gaps. The owner's documents are outside the repository; ask for their paths. Never copy their
  figures into the repository.

## Owner's data, after the code is in

With a backup first and the owner's go-ahead for each step:

1. Create the loan category and move the loan payments there. Moving them with a rule needs the owner's explicit
   confirmation before it is applied.
2. Enter the settings for last year, this year and next year from the accountant's documents and the payroll
   overview.
3. Re-check this year's advice and the reserve tax, and whether next year's planned prepayments still fit.

## Docs

- docs/REQUIREMENTS.md, corporate tax section: the four rules in a few lines.
- AGENTS.md code map: mention the adjustments in `core/corporate_tax.py`.
- Remove this plan's item from docs/BACKLOG.md if one is added meanwhile.
