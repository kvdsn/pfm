# Automatic bank import (KBC and Belfius)

Research of 29 Dec 2026. The owner chose the business trial through Billit first (29 Dec 2026). The trial succeeded the same day (see "Result of the Billit trial"); "Fetch transactions" for accounts linked in Billit was built after it; see docs/REQUIREMENTS.md.

## Answer

Yes for bank accounts, no for KBC credit cards, and not on one free route for everything.

| Part | Automatic? | How |
|---|---|---|
| Private KBC and Belfius accounts | Yes, free | Enable Banking, restricted mode |
| Business accounts | Yes; the bank link is free with a Billit subscription | Billit, otherwise Ponto |
| Kids accounts | Unclear | Enable Banking only allows accounts of its own user; ask them if the accounts are in a child's name |
| KBC credit cards | No | KBC doesn't offer them through its bank API; keep the CSV |
| Belfius credit cards | Unknown | Belfius's documentation only speaks of payment accounts; assume the PDF stays |

The owner must also approve the bank access again in the bank's app from time to time: 180 days at most banks, perhaps 90 at KBC, 90 through Billit's direct link. CODA files don't need that.

## Routes

- **Directly with the banks: no.** KBC and Belfius open their APIs only to licensed payment companies.
- **Enable Banking (licensed go-between): best for private accounts.**
  - Free in "restricted mode", where the owner links their own accounts. Covers both banks.
  - The terms (9 Jan 2026) allow only "evaluation purposes or … the personal use of private individuals", and give no right to access "account information belonging to businesses". Business users may link accounts for evaluation only, until told otherwise. So don't build Business on it.
  - They can end access at any time, so file import must keep working.
- **GoCardless (formerly Nordigen): no.** Closed to new customers since July 2025.
- **Billit (invoicing service): best for Business, if the owner uses it.**
  - Billit already fetches bank transactions to match them with invoices. Two free links: CODA (once a day; for KBC switched on in KBC Touch, after a €0.10 check transfer) and a direct link (every 4 hours, up to 90 days back at the start, approval again every 90 days). A bank may charge for CODA itself: Belfius does.
  - Its API returns those transactions (`GET /v1/financialTransactions`): transaction id, own and counterparty IBAN, counterparty name, amount, debit or credit, value date, description and references. Read-only use is enough for pfm.
  - Billit describes a "non-commercial integration" to automate one's own administration, which is this case. For that it allows a personal API key, without OAuth. It works with the owner's subscription.
  - The API definition has no booking date and no balance per transaction. pfm needs both: check whether the value date is close enough, and fill in balances by chaining.
  - Only for the company's accounts, not the private ones.
- **Ponto (Isabel Group): second choice for Business.** Aimed at businesses. Its site says the API is free to use in your own software, on top of a monthly price per linked account. Odoo's older documentation says €4 per account and approval again every 90 days; check both in Ponto before choosing.
- **CODA files: for Business, without a go-between API.** Daily statement files made by the bank. Belfius charges €8 per account per month excluding VAT (less with a Business Pack); KBC's price wasn't found. The bank puts them in its business banking; fetching them from there automatically needs another service, so alone this doesn't remove the manual step. It also needs a new parser.
- **Logging in to the bank's website by script: no.** It needs the bank login on the Mac mini, breaks easily, and each login needs approval anyway.

## What it would mean for pfm

- **Privacy rule:** pfm is local-only today. The go-between sees the transactions of the linked accounts. This needs an explicit exception in AGENTS.md, as for the health index.
- **Secrets:** the go-between's private key and session belong in the Mac mini's Keychain or a file readable only by the owner. Never in the repo, the database or its backups.
- **Read-only:** ask for account information only, never for payments.
- **Duplicates, the hard part:** a duplicate is recognized today by a fingerprint of the whole CSV row. The same transaction from an API has other fields, so it would come in twice. Needed:
  - a start date per account, after its last file import;
  - matching on account, date and amount, counting equal ones, in both directions, so that a later CSV doesn't double what was fetched;
  - the bank's own transaction number where it is reliable. Belfius says its `transaction_ref` isn't unique and has `transaction_seqnumber` for that; check what the go-between passes on.
- **Texts:** rules and merchant names (`rules.py`, `describe.py`) read the CSV's wording. Compare the API's texts with the CSV's for the same weeks before building anything, or rules may stop matching.
- **Balances:** a balance after each transaction isn't guaranteed. The existing Belfius chaining can fill it in from the final balance.
- **Booked only:** skip pending transactions, because they can still change.
- **Preview stays:** fetched transactions go through the same staging and the owner confirms them, with the usual backup.
- **Limits:** KBC documents 4 fetches a day and at most 90 days back. One fetch a day is enough, and after a longer gap a CSV fills the hole.

## Proposed order

1. **Business trial through Billit, before any change to pfm:** the owner links the business account in Billit and creates an API key, kept in the Keychain. A separate read-only script compares some weeks with the CSVs: number of transactions, amounts, dates, texts and ids. Results stay on the owner's Mac.
   - Script: `scripts/billit_trial.py <export.csv> …`; its first lines say how to store the key. It prints counts only, and details with `--show`.
   - The exports should cover the weeks since the bank link was made, or the 90 days before it for the direct link.
2. **Private trial, the same way:** the owner makes an Enable Banking account and links one private KBC and one private Belfius account. Also compare the balances.
3. **If a trial is good:** a "Fetch transactions" button on Accounts for those accounts, with preview, and a warning before the approval expires.
4. **Then:** a daily fetch that waits for confirmation.

Step 3 is a risky change: own branch, independent review, and tests on made-up data.

## Result of the Billit trial

29 Dec 2026, one KBC business account linked through CODA, against almost a year of transactions already in pfm (read-only, counts only):

- **Complete:** every transaction was on both sides, none extra, with the same amount and value date. The counterparty's IBAN was the same wherever the CSV had one, and Billit also had it for some without.
- **Ids:** always present and never used twice.
- **Booking date: missing.** About one in eight has a booking date 1 to 4 days from its value date. pfm reports by booking date, so some would move to another month, and duplicates must be matched on the value date.
- **Texts differ:** the counterparty name, `Note` and `Description` replace KBC's long description. pfm would show the same merchant for about three in four. About a third of the transactions that a rule decides today would no longer match, all because of a handful of rules that look at KBC's own wording. Those rules need a second version on the counterparty.
- **Balances:** none per transaction; chain them from the last known balance.
- **Belfius** (linked through PSD2 the next day): every transaction in pfm for the shared period was in Billit too, about nine weeks back. PSD2 also gives the value date, so it doesn't solve the missing booking date. Belfius often books after the value date, KBC on or before it.
- **Two links on one account** (CODA and PSD2): Billit merges most transactions but kept some collective payments twice. pfm counts those once. PSD2 adds no fields; it is only faster than CODA.
- **A private KBC account** (linked through PSD2, 30 Dec 2026): every transaction in pfm for the shared period was there. Texts come in English in another order; `core/billit_texts.py` rewrites them, also so that a card settlement is recognized.

## Not verified

- Whether the go-between returns every account the owner has, how long KBC's approval really lasts there, and the texts and balances it returns. Only the trial shows this.
- Ponto's current price and whether it accepts private accounts.

## Sources

- Enable Banking: [terms](https://enablebanking.com/terms/), [FAQ](https://enablebanking.com/docs/faq/), [linking own accounts](https://enablebanking.com/docs/api/linked-accounts/), [Belgium](https://enablebanking.com/docs/markets/be/)
- KBC: [PSD2 account information](https://developer.kbc.be/business-solution/psd2-account-information-services)
- Belfius: [Account API](https://developer.belfius.be/devportal/en/apis/accounts/index.aspx), [its FAQ](https://developer.belfius.be/devportal/en/apis/accounts/FAQ.aspx), [CODA](https://www.belfius.be/professional/nl/zelf-bankieren/diensten/reporting-coda/index.aspx)
- Billit: [CODA link](https://www.billit.eu/nl-be/helpartikelen/mijn-bedrijf/tabblad-bank/koppel-je-bankrekening-en-via-billbank-coda-gratis/), [direct link](https://www.billit.eu/nl-be/helpartikelen/mijn-bedrijf/tabblad-bank/koppel-je-bankrekening-en-via-billbank-digi-psd2-gratis/), [API definition](https://api.billit.be/swagger/docs/v1), [API key for your own administration](https://docs.billit.be/docs/partyid-and-key), [a user's account of the API](https://perelweb.be/blog/agentic-accounting-billit/)
- Ponto: [pricing](https://myponto.com/en/pricing/), [Odoo's Ponto page](https://www.odoo.com/documentation/16.0/applications/finance/accounting/bank/bank_synchronization/ponto.html)
- GoCardless: [Actual Budget's note on the closure](https://actualbudget.org/docs/advanced/bank-sync/gocardless/)
