# Design system migration

pfm's frontend moves onto the shared design system v0.2.0 (copied into `frontend/src/ds` and `frontend/public/ds`). Built on branch `design-system-v0.2`, 20 Dec 2026; merged into `main` the same day.

## Status

- Built and tested: tokens, type scale, buttons, badges, tabs, segmented switches, the forecast switch, chart colours, sprite icons, favicons and the tab title (`<Page> · Finance`).
- Checked on demo data only: every word and amount on 24 page states (Overview, Triage, the three Forecast tabs, Categories, Rules and Accounts, for Personal, Business and Kids) is identical to main, including signs, currency, rounding and green/red colour. Amount and date formatting is unchanged (`format.ts` stays; the design system's `format.js` is not used).
- Checked on a copy of the real database before merging: every word, amount and amount colour on 42 page states identical to main. One fix came out of it: the year table's forecast differences went back to 9px, because at 12px they ran into the next month at 1728px.

## Decisions (from the owner, 20 Dec 2026)

- **Go live:** check the branch against a copy of the real database first (a second server on port 8001, as AGENTS.md describes), then merge into `main` and restart the app.
- **Transactions table:** the category button stays compact at 26 px instead of the design system's 32 px small button, so rows grow 12% instead of 28%.
- **Red (danger) buttons:** only remove category, delete rule, undo import and restore backup. Other confirmed deletes stay plain buttons.
- **Dates:** keep dd/mm (dd/mm/yy across years) in tables; no switch to "Tue 1 Dec".
- **Not now:** a URL per page or tab, and the bottom tab bar on the phone. If a phone tab bar is built later, its pages are Overview, Forecast and Accounts, with the rest under More.
- **Gaps in the design system** found during the migration are recorded in the design-system repo's PLAN, not fixed there yet. pfm works around them in `styles.css`.

## Steps to go live

1. Run the branch on a copy of the real database (port 8001) and look at Overview, Triage, Forecast, Categories, Rules and Accounts in light and dark at 1728 px, plus the tables at 1024 and 850 px.
2. Open a transaction (details dock), a dialog and a toast; the demo screenshots didn't cover them.
3. Run `npm run layout-check` against the copy (`PFM_URL=http://127.0.0.1:8001`).
4. Merge into `main` and push; the app on the Mac mini picks it up (AGENTS.md, "Before handing back").
5. Move the decisions that still matter into docs/REQUIREMENTS.md (done).
