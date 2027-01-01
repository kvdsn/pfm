# Requirements

How the app behaves, in more detail than the README. [CATEGORIZATION_RULES.md](CATEGORIZATION_RULES.md) covers categories and rules.

## Principles

- **Local only.** The app binds to `127.0.0.1`, makes no external requests, and sends no data to online services. Categorization is deterministic: rules only, no AI or guessing.
- **Three separate entities.** Personal, Business and Kids each have their own accounts, categories, rules and reports. Only the forecast links them (salary, Entity transfers, the director loan, reimbursements and linked items).
- **Your data is safe.** The app makes a backup before risky changes, never overwrites a backup, and never deletes a backup you made.
- **One currency.** Amounts are in euro, written the Belgian way: `€ 1.234,56`. The year table rounds to whole euros, and to a compact `12k` in narrow windows.

## Import

- **Formats:**
  - **KBC:** account CSVs in Windows-1252 or UTF-8 with BOM. The signed `Bedrag` is the amount, and `Saldo` the balance.
  - **Belfius:** account CSVs. They have no per-row balance, so balances are reconstructed backwards from the export's final balance, or chained from an already imported newer export of the same account, or else forward from the balances already known for the rows before and in the export. The final balance is used only when it was taken by the export's end date.
  - **Belfius account statements (PDF):** the monthly statement of an account, with the bank's own balances. Its transactions must add up from the opening to the closing balance, or nothing is imported. The CSV has more details (the shop's city, a new counterparty's name), so a later CSV of the same period adds its details to the statement's transactions. They still belong to the statement's import: undoing the CSV leaves them, undoing the statement removes them.
  - **Revolut:** account statement CSVs. The account is keyed as "Revolut Current EUR", because the export has no IBAN. Only completed rows are imported, and the amount is Amount minus Fee.
  - **Cards:** KBC card CSVs and Belfius card statement PDFs. A KBC card statement as PDF is refused, with a message to use the CSV.
  - **Currency:** EUR only. Other currencies are rejected.
- **Accounts** are recognized by their IBAN, or for cards by the card number (KBC) or the statement's customer reference (Belfius). The first import of an unknown account asks which entity it belongs to, and the app remembers the answer.
- **Preview:** the app previews every import and stages it until you confirm. You can import several files at once, and the preview lists them per account.
- **Duplicates** are skipped by fingerprint, so overlapping exports can be imported freely. The original row data is kept. Belfius adds a statement and transaction number once a transaction is on a statement; a row that differs from an imported one only by these numbers is still a duplicate. A transaction from a Belfius account statement PDF is recognized in a CSV, and the other way around, by its dates, amount, and statement number or text.
- **Source copies:** after you confirm, a copy of each file is saved in `source-data/<entity>/<bank> account|card <last 4 digits>/` in the backup folder. The name is the statement's debit date for a card statement, and the booking-date range otherwise. The app never overwrites or duplicates a copy. A failed copy doesn't stop the import. A folder moves with its account when the account changes entity.
- **Fetch transactions:** for bank accounts linked in Billit, the Accounts page can fetch what is new since the last CSV, when a Billit API key is set up. Nothing is fetched without a click, and the preview is the same as for a file.
  - **Limits:** the account needs an imported CSV first. Billit gives the value date, not the booking date (they can differ by some days, over a week at Belfius), and other texts. The app rewrites those to the wording of the bank's CSV, so nearly all rules and names work the same; some rules may still not match. Balances continue from the last CSV.
- **Documents for the accountant:** the skill `accountant-documents` lists, per quarter, the business transactions that have no invoice or receipt in Billit. It only reads, runs when the owner starts it, and isn't part of the app's pages.
  - **A later CSV** takes the place of the fetched transactions it holds, with the bank's booking date, balance and texts. Notes, follow-ups and categories set by hand stay. The message says when a fetched transaction in that period isn't in the CSV.
  - **Left out:** a transaction too old to be booked after the last CSV that the CSV doesn't have. The app says how many. How old depends on how late the bank has booked before.
- **Import status:** the Accounts page shows per account and card whether last month is fully in, and otherwise what to import.
  - **Accounts and KBC cards:** an export or fetch counts as complete until the day before it was imported, and a Belfius account statement until its closing date.
  - **Belfius cards:** up to date until five days after the next statement should close, or when the entity's Belfius accounts are up to date and show no payment of a newer statement.
- **Balance check:** the Accounts page checks each bank account's balances. Where a row's balance doesn't follow from any other row's, it warns that transactions may be missing between two dates. It also counts transactions without a balance, which can't be checked. Nothing shows when all is well.
- **Undo import** removes that import's transactions but keeps account mappings and categories. When those transactions have notes or follow-ups, the confirmation warns that they will be lost.

## Reports

- **Income or expense.** Each category counts as either income or expense, set with its **Income** checkbox:
  - In an **income** category, amounts count with their sign, so a negative amount lowers income.
  - In an **expense** category, amounts count negated, so a refund lowers the expense. The total can be negative.
  - **Uncategorized** counts positive amounts as income and the rest as expense.

  So every category sits in exactly one group, and selecting its row lists exactly the transactions behind its total.
- **Transfers between your own accounts** in the same entity are recognized by the counterparty IBAN. They are left out of the totals, shown muted, and summed in a separate row. Transfers between entities count on both sides.
- **Card statements.** A statement's purchases replace the bank settlement that paid it. The settlement must be in the same entity, within a week of the debit date, and for exactly the amount due. For KBC, it must also name the card's last four digits. A statement whose refunds outweigh its purchases carries its credit over to the next one.
- **Year table:**
  - **Columns:** twelve months, total, monthly average and share of the group. Then net change and the latest balance: the sum of each account's last known balance. Balances follow the booking date: the balance on a day is the opening balance plus everything booked up to that day, even when the bank listed a late-booked row out of date order.
  - **Compared with last year:** shown when the previous year has data, against the same period of last year. For the current year, that runs up to the day of the latest transaction.
  - **Current month:** highlighted, with future months dimmed. With the forecast on, a figure may be followed on the same line by a small difference from the forecast, so every row keeps the same height. Where the column is too narrow, only a dot stays, and its tooltip has the details.
- **Budgets.** A category other than Uncategorized can have a yearly budget. The year table then gets a **Left** column:
  - It is amber when the amount used exceeds the budget times the share of the year that has passed (months so far, including the current one, out of 12).
  - It is red when over budget.
  - An income budget is a target to reach.
- **Removed transactions** are soft-deleted. They leave the totals, but card statements still count them, so their settlements stay replaced.

## Transactions

- **Search** covers the merchant, description, memo, note and amount:
  - A number such as `41`, `41,50` or `1.250,00` matches that amount in either direction. A single separator followed by three digits is a thousands separator.
  - A sign such as `-41` limits it to money out or in.
  - A range such as `40..50` matches amounts in that range, inclusive.
  - Together with other words, as in `hema 41,50`, the amount narrows the text match.
- **Rows:** each transaction is one line: date as `dd/mm` (`dd/mm/yy` when listing all years; the full date is in its tooltip), account, the merchant followed by its details in muted text (cut with an ellipsis; the tooltip has it all), amount, and the category as a pill.
- **Category edits** change only that transaction and mark it as set by hand. Bulk categorizing does the same for every ticked transaction.
- **Notes and follow-ups:** a note holds up to 500 characters, and a follow-up is open or done. They never change a category or a total, and rules never match them. The Add note and Follow up controls (with Done and Reopen) sit on the first line of the details panel at the bottom of the page, shown once a transaction is selected. The Follow-ups and Done filters list all years.

## Recurring payments

- **Grouping:** suggestions come from counted transactions grouped by merchant and kind. Transactions less than 8 days apart count as one payment.
- **Cadence:**

  | Cadence | Payments needed | Gaps between them |
  |---|---|---|
  | Monthly | at least 4 in the last 400 days | at least 75% within 25–35 or 55–70 days |
  | Quarterly | at least 3 in the last 400 days | 80–100 days |
  | Yearly | at least 2 | 330–400 days |
- **Amount:** amounts form runs within 10% (at least €2) of the run's median. A single payment between two runs at the same level is skipped as a one-off. A yearly payment needs one amount, unless it is a direct debit.
- **Stopped:** a payment whose latest occurrence is more than 1.5 periods old isn't suggested.
- **Only payments containing:** a confirmed payment can follow just the payments whose bank text contains a text you enter (ignoring case), for a payee you pay for several things. The payee's other payments then stay in the category's usual monthly amount. A merchant and kind still have one recurring payment.
- **Stored decisions:** only your decisions are stored: confirmed or ignored payments, and their amount schedules. A confirmed payment can be linked to one in another entity, such as Kids top-ups paid from Personal.

## Forecast

The forecast runs from the current month to December of next year, or of a later year set in the Baselines settings (up to 9 years ahead), for all entities at once. Years after next year repeat the latest salary schedule, day rate and baselines, and take next year's days off month by month unless they have days off of their own. Each projected line names its source:

- **Recurring payments:** confirmed ones, following their cadence, amount schedule and end date.
- **Child support:** monthly amounts paid from Personal to payees you name, indexed to the Belgian health index. See the Child support section below.
- **Planned items:** one-off entries you add. They can be linked across entities.
  - **Booking:** an item is booked against the transaction that paid it, only when you confirm. The app suggests the best match (same sign, within 10% of the amount, booked from 30 days before to 45 days after the planned date, in the item's category or Uncategorized) with Confirm and "Not this one", which suggests the next candidate. Booked items leave the forecast, because the transaction counts; Unbook brings one back. Deleting the transaction or undoing its import unbooks the item.
  - **Overdue:** an unbooked item dated before today counts in the forecast at today's date for 60 days, then drops out. The list shows unbooked items first, earliest date first, then booked ones. Suggestions to confirm show under "Needs attention".
  - **Paid by dividend:** a Personal expense can be paid by dividend. The app adds a Personal dividend income of the same net amount and a Business dividend of net ÷ (1 − withholding), 25% by default, all on the same date. The three lines change and go together.
- **Later corporate tax:** a year after next year with no corporate tax planned or booked gets the estimated prepayments at the four deadlines.
- **Consulting income:** days worked × day rate × (1 + VAT rate).
  - **Days worked:** working days (Monday to Friday, minus Belgian public holidays) minus your days off. Days off can be half days, and can repeat every 1 to 4 weeks.
  - **Payment:** on the last working day of the month after the work.
  - **VAT:** the VAT in each payment is paid on the 15th of the following month.
- **Salary:** a yearly schedule (monthly amount, last month, optional minimum afterwards), booked as Director remuneration in Business. Personal receives its net share. It is paid at the end of its month or, with **Salary is paid the month after**, on the first working day of the next month: January then pays December's salary, by the schedule of the year before.
- **Entity transfers:** each month they top Personal up to its minimum balance (€2,000 by default), without taking Business below its buffer (€2,000). A month that falls short is flagged.
- **Reimbursements:** open claims of what Business owes Personal, repaid after 30 days by default.
- **Baselines:** every other category's median of its last 6 complete months, leaving out recurring payments and one-offs above 3× its typical month. You can mark a category as closed to give it no baseline, or as yearly for lumpy costs such as travel: each month then repeats what that category cost in the same month over the last 12 complete months, with nothing left out as a one-off. A refund month becomes zero, and the other months are scaled so the year still adds up to its total.
- **Range:** a rolling backtest gives the balance a low and high band.

The Forecast page opens with a summary strip and has three tabs: **Outlook** (year ends, money plan, ways to take money out, corporate tax, director loan), **Check** (forecast vs reality, consulting payments, backtest and one-offs) and **Inputs** (recurring payments, child support, planned items, reimbursements, salary, consulting, balances, baselines, model categories). The left and right arrows switch tabs, N opens the planned-item form on Inputs, and the tab is remembered.

- **Summary:** the end of this year with its range, the lowest month-end closing and its month, the room above the buffer this year (Business), and what needs attention, each opening its panel.
- **Needs attention:** months with a transfer short, consulting payments late, differing or without VAT, suggested recurring payments waiting for a decision, and a balance more than 31 days old. The tab holding each shows a count.
- **Settings:** a section shows a one-line summary of its saved values and opens with Edit; Save closes it again, and Cancel drops the changes.

The Forecast page also estimates these:

- **Corporate tax:**
  - **Rate:** 20% on the first €100,000 and 25% above, when the year's salary reaches €51,000; otherwise 25%.
  - **Prepayments:** for the deadlines of 10 April, 10 July, 10 October and 20 December, with the surcharge for prepaying too little.
  - **Advice:** advised prepayments, which can replace that year's future corporate tax planned items.
  - **Profit as booked:** the profit comes from Business's bank movements. Four optional rules, each off until you fill it in, bring it closer to what the accountant books; the profit breakdown shows each adjustment as its own row:
    - **Recovered VAT:** per category, the share of the VAT on its costs the company recovers; those costs count without it.
    - **Depreciation and loan interest** per year, as costs. Move the loan payments (and purchases the accountant depreciates) to a category left out of the profit.
    - **Benefits in kind** per year: the books count them as income and as the director's remuneration, so the profit doesn't change, but they count toward the remuneration for the reduced rate, for at most a fifth of the total. That check uses the year's **gross remuneration** from the payroll when you enter it (expense allowances don't count), otherwise what the payroll paid. **Disallowed costs** per year are added to the profit. A year without a value takes the latest earlier year's.
    - **Count by the month earned:** consulting income counts in the year of its month of work (the last months of the forecast's last year at the day rate), and director remuneration paid in the first 7 days of a month counts for the month before.
  - **Settings:** all of these rules are settings, to confirm with your accountant.
- **Money plan** (Business):
  - **Buffer target:** months of costs at each year end, each in force until the next one you set.
  - **A month of costs:** the year's average monthly Business outflow from recurring payments, salary, Entity transfers and baselines, without VAT, corporate tax, dividends and planned items. The transfers count without what pays for Personal's planned expenses. A current year with fewer than 3 projected months uses next year's. A fixed amount can replace it.
  - **Per year:** the year-end balance, the target, the room above it, the room net of withholding, the net room added that year, the lowest month-end and the dividends paid.
  - The Business buffer for Entity transfers stays a separate floor.
- **Ways to take money out** (Business): per 1,000 net with the director, the company profit before corporate tax each route needs: extra salary, dividend, interest on what the director lent the company (6% at most in 2026, a cost for the company, 30% withheld), a reserve paid out early or after the wait, existing reserves, a director loan repaid from a reserve, and winding up. It uses next year's corporate tax rate and the rates in the settings, and notes what the salary up to the reduced-rate threshold saves. An estimate to confirm with the accountant.
- **Director loan:** Entity transfers from the loan start count as a loan to the director. It carries simple daily interest (3.5% by default), never on a negative balance. Liquidation reserve payouts pay it down, and it may go below zero.
  - **Automatic interest:** with "Plan the interest automatically each 31 December" on (and the two interest categories chosen), the forecast projects each year's payment from the loan start's year on: the year's interest less what is booked or planned in the interest category that year. It follows the forecast's transfers and counts as Business income in the profit, so unpaid interest stays 0.
- **Liquidation reserve** (Business, settings to confirm with your accountant):
  - **Existing reserves:** each with its gross amount, the date it can be paid out at the low rate, and that rate.
  - **New reserves:** a share of each year's profit after corporate tax (0% by default). Business pays 10% of the reserve with the next year's assessment, planned on 20 December of that year (last year's reserve tax comes with its settlement, which you plan as a planned item), and the reserve can be paid out at 9.8% from 1 January, 3 years after the year it was formed (30% before then). Reserves formed earlier keep their own rate.
  - **Payout:** Business pays the withholding, and the net pays down the director loan; no money moves between accounts.
  - **Money plan:** shows the reserve not yet paid out and the director loan at each year end. In Room, net, the part of the room up to the reserve counts at the reserve's rate, the rest at the dividend withholding.

### Child support

A section on the Forecast page's **Inputs** tab shows, month by month, what you pay in child support, indexed to the Belgian health index.

- **Payees:** any number, each with a label you type in, all paid from Personal. The UI is built for two.
- **Bases:** each payee's amount from a start month on, with a reference index month (the month before the start month by default). A new base applies from its start month; earlier ones stay as history. Each base is indexed every month (the default), 3, 6 or 12 months, counted from its start month; the amount stays the same in between. At each indexation the amount is the base in force × the health index of the month before ÷ the reference index, rounded to the cent.
- **Extras:** something paid on top of a payee's indexed amount, such as lessons: a price × how many times a month, from a start month on. Extras are never indexed. Each month counts the default number until you change it in the table of months; an empty field goes back to the default. A last month stops an extra and keeps the earlier months; for a new price, stop it and add a new one.
- **Health index:** Statbel's figures (base 2013 = 100) download only when you click **Update health index**; nothing of yours is sent. A figure can always be typed in by hand, and a downloaded figure replaces a typed one for the same month. Months whose figure isn't published yet are estimated: the last known index grown by its yearly trend, marked as estimated.
- **Forecast:** a payee linked to a confirmed recurring payment of Personal pays the indexed amounts, extras included, from the payee's first base on, keeping the payment's category, day of month and cadence. Payees without a link show in the section but don't change the forecast.
- **Actuals:** each past month shows what the linked payment actually paid, flagging nothing paid or a difference of a euro or more.

### Forecast vs reality

For Personal and Business, the forecast is compared with what happened.

- **Snapshots:** the first time the forecast is computed in a month, the app saves it, once per month. A month is judged against its own snapshot, as the forecast showed it then: what was already booked, plus what was still projected.
- **Reality:** the year table's figures, so a late import fills a month in afterwards. A past month counts as complete once every active bank account has an import made after the month ended.
- **Miss:** a balance outside the snapshot's range, a baseline category outside its own range of past errors, or any other category off by more than €5. Only complete months count as misses.
- **Current month:** compared with the forecast's pace. Dated items count once their date has passed, and baselines by the share of the month gone.
- **Hints:** Amount changed (a recurring payment), One-off, Make recurring?, and Baseline too low or too high (three months in a row). They link to where you'd change something, and never change anything themselves.
- **Where:**
  - in the year table, the difference after each figure, with the details in its tooltip;
  - in the balance graph, a marker for each predicted month-end balance;
  - on the Forecast page, a section with the summary, this month's pace and the biggest misses.

The Forecast switch (S) hides all projections from the year table, the graph and the year tabs, and the comparison with them.

## Access

- **Addresses:** the app answers on `localhost` and `127.0.0.1`, plus the names in `PFM_ALLOWED_HOSTS`. Any other name gets "Invalid host header".
- **Changes** are accepted only from the app's own page, as JSON. Uploading an import file is the one change that isn't JSON.

## Backups

- **Where:** backups go to `PFM_BACKUP_DIR`, or next to the database. Each is a `finance-backup-<date>-<time>[-note].sqlite3` file.
- **Automatic backups** are made:
  - before every import (once per batch)
  - before upgrading the database layout
  - before undoing an import, merging or removing a category, or restoring a backup
  - before applying or deleting a rule, at most once per 30 minutes

  Every backup is checked when it is made. If the check or the backup fails, the bad file is deleted and the action doesn't happen. The app keeps the latest 20 automatic backups.
- **Old backups:** the Backups section warns when the newest backup is more than 30 days old.
- **Restore** first backs up the current data. It then replaces the database and upgrades an older layout.

## Interface

- **Layout:** one page with a top bar: the title with the Forecast switch, then, to the right, the page links (Overview, Triage, Forecast, Categories, Rules, Accounts), the entity tabs and the year tabs. The open page is underlined. The top bar is one row from 1680px wide, and wraps to two below that.
- **Tables** fit without horizontal scrolling at 1024px wide.
- **Appearance:** follows the system's light or dark setting, on the shared design system (v0.2.0, purple accent): the system sans font with tabular numbers, rounded corners, sprite icons and pill-shaped chips. Raw bank texts stay monospace. The browser tab reads `<Page> · Finance`.
  - **Red buttons** only for removing a category, deleting a rule, undoing an import and restoring a backup; other confirmed deletes are plain buttons.
  - **Compact where dense:** the category button in the transactions table stays 26px high, and the year table's forecast differences stay small enough to fit beside the month's amount.
- **Messages:** short toasts at the bottom of the page. Dialogs show their errors next to the form.
- **Keyboard shortcuts** are listed only in the Keyboard shortcuts dialog (K) and a single footer hint. Global shortcuts are ignored while typing or while a dialog is open.
