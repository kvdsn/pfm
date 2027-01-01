"""For which bank transactions of a quarter is there no invoice or receipt in Billit?

Read-only: it opens pfm's database read-only, sends only GET requests to Billit (its bank transactions, the list of
invoices, and how many files wait in Fast Input), and saves nothing. It prints payees and amounts: only for the
owner's own screen, never for a file in the repository.

    .venv/bin/python scripts/billit_documents.py [--quarter 2026Q4] [--bank KBC]

Without --quarter it takes the last full quarter. The Keychain entry with the API key comes from PFM_BILLIT_KEYCHAIN,
or else from the live app's LaunchAgent. The skill `accountant-documents` says how to read the result.
"""

import argparse
import os
import plistlib
import re
import sqlite3
import sys
import urllib.parse
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.pfm.core import billit  # noqa: E402
from backend.pfm.core.database import default_database_path, masked_iban  # noqa: E402
from backend.pfm.core.describe import summarize  # noqa: E402

ORDERS, FAST_INPUT = "/v1/orders", "/v1/toProcess"
PLIST = Path.home() / "Library/LaunchAgents/be.vdsn.pfm.app.plist"
HISTORY = timedelta(days=456)  # how far back "earlier payments to this payee" looks
BEFORE, AFTER = timedelta(days=120), timedelta(days=45)  # a document's date before or after its payment
CLOSE = timedelta(days=45)  # the same when only the amount agrees
# Words in a company name that don't tell companies apart.
COMMON_WORDS = {
    "BANK", "BANQUE", "BELGIE", "BELGIUM", "BELGIQUE", "BRUSSELS", "BVBA", "COMPANY", "CONSULTING", "EUROPE", "GMBH",
    "GROUP", "INTERNATIONAL", "LIMITED", "PAYMENTS", "SARL", "SERVICES", "VERZEKERINGEN",
}


@dataclass(frozen=True)
class Payment:
    id: int
    day: date
    value_day: date
    cents: int
    name: str
    text: str
    category: str
    transfer: bool
    payee: str


@dataclass(frozen=True)
class Document:
    id: int
    day: date
    cents: int  # signed like the payment that settles it
    supplier: str
    number: str
    reference: str
    order: str = ""  # a shop's order number, when Billit has it
    paid_day: Optional[date] = None
    paid: bool = False
    parts: tuple[int, ...] = ()  # the documents it stands for, when one payment settled several


@dataclass(frozen=True)
class Match:
    payment: Payment
    document: Document
    sure: bool  # the text names this document, or its supplier and nothing else could fit


def quarter(text: Optional[str], today: date) -> tuple[date, date]:
    """First and last day of a quarter like 2026Q4, or of the last full one."""
    if text:
        found = re.fullmatch(r"(20\d\d)-?[Qq]([1-4])", text)
        if not found:
            raise ValueError("Write the quarter like 2026Q4.")
        year, number = int(found[1]), int(found[2])
    else:
        year, number = today.year, (today.month - 1) // 3
        if number == 0:
            year, number = year - 1, 4
    start = date(year, 3 * number - 2, 1)
    following = date(year + 1, 1, 1) if number == 4 else date(year, 3 * number + 1, 1)
    return start, following - timedelta(days=1)


def load_payments(database: Path, bank: str, since: date, until: date) -> tuple[str, list[Payment]]:
    """The business account's IBAN and its transactions, from a connection that can't write."""
    if not database.is_file():
        raise ValueError(f"There is no database at {database}. Run this where the live app runs.")
    connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        accounts = connection.execute(
            "SELECT id, iban FROM accounts WHERE account_type = 'business' AND kind = 'bank' AND bank = ?", (bank,)
        ).fetchall()
        if len(accounts) != 1:
            raise ValueError(f"Finance has {len(accounts)} business accounts at {bank}; this needs exactly one.")
        rows = connection.execute(
            "SELECT t.*, c.name AS category FROM transactions t LEFT JOIN categories c ON c.id = t.category_id "
            "WHERE t.account_id = ? AND t.deleted_at IS NULL AND t.booking_date BETWEEN ? AND ? "
            "ORDER BY t.booking_date, t.id",
            (accounts[0]["id"], since.isoformat(), until.isoformat()),
        ).fetchall()
    finally:
        connection.close()
    payments = []
    for row in rows:
        merchant, detail = summarize(row["merchant"], row["description"], row["reference"], bank)
        payments.append(Payment(
            id=row["id"],
            day=date.fromisoformat(row["booking_date"]),
            value_day=date.fromisoformat(row["value_date"] or row["booking_date"]),
            cents=row["source_amount_cents"],
            name=" · ".join(filter(None, (merchant, detail))),
            text=" ".join((row["merchant"], row["description"], row["reference"])),
            category=row["category"] or "",
            transfer=row["flow_type"] == "transfer",
            payee=merchant.upper() or row["counterparty_iban"],
        ))
    return accounts[0]["iban"], payments


def _day(value: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def document(order: dict[str, Any]) -> Optional[Document]:
    """An invoice, credit note or receipt from Billit's list; None for an offer, another currency or no amount."""
    kind = str(order.get("OrderType") or "").lower()
    day = _day(order.get("OrderDate"))
    if not day or not ("invoice" in kind or "credit" in kind) or str(order.get("Currency") or "EUR").upper() != "EUR":
        return None
    try:
        cents = int((Decimal(str(order["TotalIncl"])) * 100).quantize(Decimal("1")))
    except (KeyError, InvalidOperation):
        return None
    if "credit" in kind:  # a refund; one entered by hand can also be an invoice with a negative amount
        cents = -abs(cents)
    return Document(
        id=order["OrderID"],
        day=day,
        cents=-cents if order.get("OrderDirection") == "Cost" else cents,
        supplier=str((order.get("CounterParty") or {}).get("DisplayName") or "?"),
        number=str(order.get("OrderNumber") or ""),
        reference=str(order.get("PaymentReference") or ""),
        order=str(order.get("Reference") or ""),
        paid_day=_day(order.get("PaidDate")),
        paid=bool(order.get("Paid")),
    )


def _plain(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _names(text: str) -> set[str]:
    return {word for word in re.findall(r"[^\W\d_]{4,}", text.upper())} - COMMON_WORDS


def _in_text(reference: str, text: str) -> bool:
    reference = _plain(reference)
    return len(reference) >= 8 and bool(re.search(r"\d{5}", reference)) and reference in text


NAMED, SUPPLIER, AMOUNT = range(3)  # how well a payment's text fits a document


def evidence(payment: Payment, doc: Document) -> int:
    """Does the payment's text have this document's reference or number, only its supplier, or neither?"""
    text = _plain(payment.text)
    number = _plain(doc.number)
    # Billit sometimes has a sentence as the reference ("paid by direct debit"), which is never in a bank text.
    if _in_text(doc.reference, text) or _in_text(doc.order, text):
        return NAMED
    if len(number) >= 5 and re.search(r"\d{4}", number) and number in text:
        return NAMED
    return SUPPLIER if _names(doc.supplier) & _names(payment.text) else AMOUNT


def nearness(payment: Payment, doc: Document) -> tuple[int, int]:
    """Best on the day Billit says it was paid, then soonest after the document's date, then before it.

    The due date doesn't count: of a monthly invoice it can be nearer to next month's payment."""
    if doc.paid_day and abs(payment.day - doc.paid_day) <= timedelta(days=5):
        return 0, abs((payment.day - doc.paid_day).days)
    return 1 if payment.day >= doc.day else 2, abs((payment.day - doc.day).days)


def match(payments: Iterable[Payment], documents: Iterable[Document]) -> list[Match]:
    """Pair payments and documents of the same amount, each used once, the surest and nearest in time first."""
    payments = list(payments)
    documents = [d for d in documents if d.cents]
    candidates = []
    for payment in payments:
        for doc in documents:
            if doc.cents != payment.cents or not -AFTER <= payment.day - doc.day <= BEFORE:
                continue
            level = evidence(payment, doc)
            if level == AMOUNT and (payment.transfer or abs(payment.day - doc.day) > CLOSE):
                continue
            candidates.append((level, nearness(payment, doc), payment.id, doc.id, payment, doc))
    chosen: dict[int, tuple] = {}
    used: set[int] = set()
    for candidate in sorted(candidates, key=lambda c: c[:4]):
        if candidate[2] not in chosen and candidate[3] not in used:
            chosen[candidate[2]] = candidate
            used.add(candidate[3])

    def alone(payment: Payment, doc: Document) -> bool:
        """No equal payment or document of this supplier, at any time: then the name and the amount are enough."""
        return not any(
            p.id != payment.id and p.cents == doc.cents and evidence(p, doc) <= SUPPLIER for p in payments
        ) and not any(
            d.id != doc.id and d.cents == payment.cents and evidence(payment, d) <= SUPPLIER for d in documents
        )

    # Of equal monthly payments, one without its own invoice can take another month's. So with only the supplier to go
    # by, it is certain when it was paid around that day (so says Billit, or its own date), or when nothing else fits.
    pairs = [
        Match(payment, doc, level == NAMED or level == SUPPLIER and (
            near[0] == 0 or near[0] == 1 and near[1] <= 3 or alone(payment, doc)
        ))
        for level, near, _, _, payment, doc in chosen.values()
    ]
    # A shop can send several invoices for one order: together they make the payment.
    for payment in (p for p in payments if p.id not in chosen):
        group = [d for d in documents if d.id not in used and _in_text(d.order, _plain(payment.text))]
        if len(group) > 1 and sum(d.cents for d in group) == payment.cents:
            used.update(d.id for d in group)
            together = replace(
                group[0], cents=payment.cents, supplier=" + ".join(d.supplier for d in group),
                number=" + ".join(filter(None, (d.number for d in group))), paid=all(d.paid for d in group),
                parts=tuple(d.id for d in group),
            )
            pairs.append(Match(payment, together, True))
    return sorted(pairs, key=lambda m: (m.payment.day, m.payment.id))


def fetch_orders(get: billit.Get) -> list[dict[str, Any]]:
    """Everything in Billit's list of invoices, both directions, each once."""
    orders: dict[Any, dict[str, Any]] = {}
    for direction in ("Cost", "Income"):
        seen = 0
        for _ in range(billit.MAX_PAGES):
            query = urllib.parse.urlencode({
                "$filter": f"OrderDirection eq '{direction}'", "$orderby": "Created desc",
                "$top": billit.PAGE_SIZE, "$skip": seen,
            })
            answer = get(f"{billit.API}{ORDERS}?{query}")
            page = answer.get("Items") if isinstance(answer, dict) else None
            if not isinstance(page, list):
                raise billit.BillitError("Billit gave an answer this script can't read.")
            if not page:
                break
            seen += len(page)
            orders.update({order["OrderID"]: order for order in page})
        else:
            raise billit.BillitError("Billit has more documents than this script reads.")
    return list(orders.values())


def not_in_finance(payments: list[Payment], items: list[dict[str, Any]], iban: str, start: date, end: date) -> list[str]:
    """Bank transactions Billit has for the quarter and Finance lacks; an amount on a day counts once."""
    ours = {(p.value_day, p.cents) for p in payments}
    found = {}
    for item in items:
        key = (billit.value_date(item), billit.amount_cents(item))
        if billit.iban(item.get("IBAN")) == iban and start <= key[0] <= end and key not in ours:
            found[key] = str(item.get("NameCounterParty") or item.get("Note") or "")
    return [f"{day}  {money(cents)}  {name}".rstrip() for (day, cents), name in sorted(found.items())]


def money(cents: int) -> str:
    return f"{cents / 100:,.2f}"


def report(start: date, end: date, payments: list[Payment], documents: list[Document], waiting: int,
           lacking: list[str]) -> list[str]:
    pairs = match(payments, documents)
    by_payment = {pair.payment.id: pair for pair in pairs}
    now = [p for p in payments if start <= p.day <= end]
    found = [by_payment[p.id] for p in now if p.id in by_payment]
    without = [p for p in now if p.id not in by_payment]
    first = min((d.day for d in documents), default=start)
    lines = [f"Quarter {start} to {end}: {len(now)} transactions, {len(found)} with a document, {len(without)} without"]
    last = max((p.day for p in payments), default=None)  # also after the quarter: then its data is complete
    if not last or last < end - timedelta(days=5):
        lines.append(f"WARNING: Finance's last transaction is of {last or 'never'}; "
                     "is the bank data complete?")
    if lacking:
        lines += ["WARNING: in Billit's bank data but not in Finance, so not checked:", *(f"  {x}" for x in lacking)]
    if waiting:
        lines.append(f"WARNING: {waiting} files wait in Billit's Fast Input; they are not in this check until processed.")

    lines += ["", "WITHOUT A DOCUMENT (earlier = payments to the same payee before this quarter, and how many had one)"]
    for p in without:
        earlier = [q for q in payments if q.payee and q.payee == p.payee and first <= q.day < start]
        had = sum(q.id in by_payment for q in earlier)
        lines.append(f"  {p.day}  {money(p.cents):>11}  {p.name}  [{'transfer' if p.transfer else p.category}]"
                     f"  earlier: {had} of {len(earlier)}")
    for title, sure in (("WITH A DOCUMENT", True), ("NOT CERTAIN (only the amount and date agree, or another equal payment or document fits too): check these", False)):
        lines += ["", title]
        for m in (m for m in found if m.sure is sure):
            unpaid = "  (Billit still shows it as unpaid)" if not m.document.paid else ""
            lines.append(f"  {m.payment.day}  {money(m.payment.cents):>11}  {m.payment.name}  ->  "
                         f"{m.document.supplier} {m.document.number} of {m.document.day}{unpaid}")
    used = {number for m in pairs for number in m.document.parts or (m.document.id,)}
    lines += ["", "DOCUMENTS OF THIS QUARTER WITHOUT A PAYMENT ON THIS ACCOUNT"]
    for d in sorted((d for d in documents if start <= d.day <= end and d.id not in used), key=lambda d: d.day):
        lines.append(f"  {d.day}  {money(d.cents):>11}  {d.supplier} {d.number}".rstrip())
    return lines


def keychain_entry(plist: Path = PLIST) -> str:
    entry = os.environ.get(billit.KEYCHAIN_VARIABLE, "").strip()
    if not entry and plist.is_file():
        settings = plistlib.loads(plist.read_bytes()).get("EnvironmentVariables") or {}
        entry = str(settings.get(billit.KEYCHAIN_VARIABLE) or "").strip()
    if not entry:
        raise ValueError(f"{billit.KEYCHAIN_VARIABLE} isn't set, so there is no Billit API key to use.")
    return entry


def main() -> int:
    parser = argparse.ArgumentParser(description="List bank transactions without a document in Billit (read-only).")
    parser.add_argument("--quarter", help="like 2026Q4; the last full quarter when left out")
    parser.add_argument("--bank", default="KBC", help="the bank of the business account (default: KBC)")
    parser.add_argument("--database", type=Path, default=None, help="default: the live app's database")
    options = parser.parse_args()
    try:
        start, end = quarter(options.quarter, date.today())
        iban, payments = load_payments(options.database or default_database_path(), options.bank, start - HISTORY, end + AFTER)  # a late booking
        key, party = billit.keychain_login(keychain_entry())
        party = party or billit.choose_party(billit.client(key)(billit.API + billit.PATHS[0]))
        items = billit.fetch_transactions(billit.client(key, party), start)
        get = billit.client(key, party, (ORDERS, FAST_INPUT))
        orders = fetch_orders(get)
        waiting = get(billit.API + FAST_INPUT)
        if not isinstance(waiting, list):
            raise billit.BillitError("Billit gave an answer this script can't read.")
        documents = [d for d in map(document, orders) if d]
        lines = report(start, end, payments, documents, len(waiting), not_in_finance(payments, items, iban, start, end))
        skipped = [o for o in orders if not document(o) and start <= (_day(o.get("OrderDate")) or start) <= end]
        if skipped:
            lines += ["", f"NOT COMPARED: {len(skipped)} documents of this quarter in another currency or of another kind:"]
            lines += [f"  {str(o.get('OrderDate'))[:10]}  {o.get('TotalIncl')} {o.get('Currency')}  "
                      f"{(o.get('CounterParty') or {}).get('DisplayName')}" for o in skipped]
        print(f"{options.bank} business account {masked_iban(iban)}")
        print("\n".join(lines))
    except (OSError, ValueError, sqlite3.Error) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
