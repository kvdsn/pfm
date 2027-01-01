---
name: accountant-documents
description: Quarterly check for the accountant. Lists which transactions on the KBC business account may still miss an invoice or receipt in Billit. Use when the owner asks to collect or check the quarter's documents, or when a project board card or reminder points here.
---

# Documents for the accountant

The result is a short list of what the owner still has to find, for one quarter. Only look: change nothing in Billit, in Finance or in the code.

## Steps

1. **Run the check** on the Mac mini, in the project's own folder (a worktree has no data):
   `cd ~/Developer/pfm && .venv/bin/python scripts/billit_documents.py`
   It takes the last full quarter. Another one: `--quarter 2026Q4`.
2. **Warnings first.** If bank data is missing in Finance, ask the owner to click "Fetch transactions" (Accounts page) or import a CSV, then run it again. If files wait in Fast Input, ask the owner to process them in Billit. Don't present a list as complete while a warning stands.
3. **Check the doubtful pairs:** those under "not certain". Either only the amount and date agree, or there are more equal payments or documents of the same supplier, so the document may belong to another month. Compare the months: a document from the month before can hide a missing one. Tell the owner which ones you couldn't settle.
4. **Sort what has no document:**
   - **Probably missing:** purchases, subscriptions, restaurants, repairs, a refund (credit note), bank fees, and any payee whose earlier payments did have a document. Compare with "documents without a payment": the amount can differ a little, or an invoice can cover only part of an order.
   - **Usually no invoice:** taxes and VAT, salary, insurance premiums, transfers between own accounts or to the owner, small payments to people. Name these as groups, and say what the accountant might still want (an assessment notice, a payslip, a premium notice).
   - "earlier: 0 of 9" means that the payee never had a document in Billit. That is a hint, not proof that none is needed.
   - Not sure? Put it under probably missing.
5. **Report** in this order: how many of how many, the table of what is probably missing (date, payee, amount, what to look for, with an order number if the bank text has one), the groups without an invoice, and invoices that Billit still shows as unpaid although the bank shows the payment.

## On the project board

- Put the missing list on the card: `topic ask SLUG "…" -o "All added" -o "Check again" --no-wait`, then `topic wait` in the background.
- "Check again": run the script again and report only what is still missing.
- "All added": run it once more, then `topic done SLUG "…"`. The same card is started again next quarter, so don't remove it.

## Limits to mention

- It reads Billit's list of invoices and receipts, not its separate Documents section.
- Only the KBC business account, unless the owner asks for another (`--bank Belfius`).

## Privacy

The repository is public. Names, amounts and references from the output never go into a file here or a commit message. Delete any temporary copy.
