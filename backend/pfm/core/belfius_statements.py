"""Belfius account statements ("rekeninguittreksels") as PDF, and how their rows match the account's CSV exports.

A statement has the CSV's transactions in the same words, without the closing bank reference and the separate
counterparty columns. Its rows get the CSV's columns, so rules and names work the same, and are stored under a
fingerprint of their own; `imports.py` uses `StatementMatcher` to recognize a transaction that came in as a CSV row,
and the other way around."""

import re
from collections import defaultdict
from datetime import datetime
from typing import Any, Iterable, Optional

from .database import parse_money

FINGERPRINT_PREFIX = "belfius-pdf:"
# A column of our own in the stored row: where it came from.
SOURCE_COLUMN = "Bron"
SOURCE = "Rekeninguittreksel (PDF)"

_IBAN = r"(?:BE\d{2}(?: \d{4}){3}|(?!BE)[A-Z]{2}\d{2}(?: [A-Z0-9]{4}){2,7}(?: [A-Z0-9]{1,3})?)"
_ACCOUNT = re.compile(rf"^-{{5,}}\s+(?P<iban>{_IBAN})\s", re.M)
_PAGE = re.compile(r"^\s*(?:BLZ\. :|\d{2}-\d{2}-\d{4})\s+(?P<statement>\d+)/(?P<page>\d+)\s*$", re.M)
_BALANCE = re.compile(
    r"^SALDO OP\s+(?P<day>\d{2}-\d{2}-\d{4})(?: \d{2}:\d{2})?\s+(?P<currency>[A-Z]{3})\s+(?P<sign>[-+])\s*(?P<amount>[\d.]+,\d{2})\s*$"
)
_ITEM = re.compile(
    r"^(?P<number>\d{4})\s+(?P<booked>\d{2}-\d{2}-\d{4})\s+\(VAL\. (?P<valued>\d{2}-\d{2}-\d{4})\)\s+"
    r"(?P<sign>[-+])\s*(?P<amount>[\d.]+,\d{2})\s*$"
)
# A transaction's text is indented by two spaces; page headers and the bank's notices are not, or by more.
_TEXT = re.compile(r"^ {2}(?P<text>\S.*)$")
_LOOKS_LIKE_ITEM = re.compile(r"^\s*\d{4}\s+\d{2}-\d{2}-\d{4}\s")
_TRANSFER = re.compile(
    rf"^(?:INSTANT )?(?:EUROPESE )?(?:STORTING|OVERSCHRIJVING)\b(?: [A-Z-]+){{0,3}}? (?:VAN|NAAR) (?P<iban>{_IBAN})\b ?(?P<rest>.*)$"
)
_BANK_REFERENCE = re.compile(r"\s+REF\. ?: ?\S+(?:\s+VAL\. \d{2}-\d{2})?\s*$")


def is_account_statement(text: str) -> bool:
    return "Belfius" in text and _ACCOUNT.search(text) is not None and re.search(r"^SALDO OP\s", text, re.M) is not None


def _cents(match: "re.Match[str]") -> int:
    cents = parse_money(match.group("amount"))
    return -cents if match.group("sign") == "-" else cents


def _date(text: str) -> datetime:
    return datetime.strptime(text, "%d-%m-%Y")


def parse_account_statement(text: str) -> tuple[str, list[dict[str, str]]]:
    """The account and the transactions, newest first as in the CSV, each with its balance.

    Refuses a statement whose transactions don't add up from the opening to the closing balance, so nothing that
    could not be read goes unnoticed."""
    accounts = {match.group("iban").replace(" ", "") for match in _ACCOUNT.finditer(text)}
    if len(accounts) != 1:
        raise ValueError("The statement must be of exactly one account")
    account = accounts.pop()
    numbers = {int(match.group("statement")) for match in _PAGE.finditer(text)}
    if len(numbers) != 1:
        raise ValueError("The PDF must hold exactly one Belfius account statement. Import each statement as its own file.")
    statement = f"{numbers.pop():05d}"

    balances: list["re.Match[str]"] = []
    items: list[tuple["re.Match[str]", list[str]]] = []
    for line in text.splitlines():
        line = line.rstrip()
        if match := _BALANCE.match(line):
            balances.append(match)
            if len(balances) == 2:
                break
        elif match := _ITEM.match(line):
            if not balances:
                raise ValueError("The statement has transactions before its opening balance")
            items.append((match, []))
        elif _LOOKS_LIKE_ITEM.match(line):
            raise ValueError(f"Could not read this line of the statement: {line.strip()}")
        elif items and (match := _TEXT.match(line)):
            items[-1][1].append(match.group("text"))
    if len(balances) != 2:
        raise ValueError("Could not read the opening and closing balance of the statement")
    if any(balance.group("currency") != "EUR" for balance in balances):
        raise ValueError("Only statements in euro can be imported")
    if not items:
        raise ValueError("The statement contains no transactions")

    opening, closing = (_cents(balance) for balance in balances)
    closing_day = _date(balances[1].group("day")).date().isoformat()
    running = opening
    rows: list[dict[str, str]] = []
    for match, lines in items:
        cents = _cents(match)
        running += cents
        rows.append(_row(account, statement, closing_day, match, " ".join(lines), cents, running))
    if running != closing:
        raise ValueError(
            "The statement's transactions do not add up to its closing balance, so nothing was imported. "
            "Use the account's CSV export from Belfius instead."
        )
    rows.reverse()
    for number, row in enumerate(rows, start=1):
        row["_row_number"] = str(number)
    return account, rows


def _row(
    account: str, statement: str, closing_day: str, match: "re.Match[str]", text: str, cents: int, balance: int
) -> dict[str, str]:
    booked, valued = _date(match.group("booked")), _date(match.group("valued"))
    number = str(int(match.group("number")))
    transfer = _TRANSFER.match(text)
    other = transfer.group("iban") if transfer else ""
    value_day = valued.strftime("%d/%m/%Y")
    return {
        "Rekening": account,
        "Boekingsdatum": booked.strftime("%d/%m/%Y"),
        "Rekeninguittrekselnummer": statement,
        "Transactienummer": number,
        "Rekening tegenpartij": other,
        "Transactie": text,
        "Valutadatum": value_day,
        "Bedrag": f"{'-' if cents < 0 else ''}{match.group('amount')}",
        "Devies": "EUR",
        "Mededelingen": text,
        SOURCE_COLUMN: SOURCE,
        "Naam tegenpartij": "",
        "Omschrijving": text,
        "rekeningnummer tegenpartij": other.replace(" ", ""),
        "Munt": "EUR",
        "Valuta": value_day,
        "_booking_date": booked.date().isoformat(),
        "_value_date": valued.date().isoformat(),
        "_amount_cents": str(cents),
        "_balance_cents": str(balance),
        "_fingerprint": f"{FINGERPRINT_PREFIX}{closing_day}:{statement}:{number}",
    }


def name_counterparties(rows: Iterable[dict[str, str]], names: dict[str, list[str]]) -> None:
    """Fill in who a transfer was with: a statement writes the name and the message as one text, so only a name known
    from the account number's earlier transactions tells where the name ends. `names` holds those, by number."""
    for row in rows:
        transfer = _TRANSFER.match(row["Omschrijving"])
        if row["Naam tegenpartij"] or not transfer:
            continue
        rest = transfer.group("rest")
        for name in sorted(names.get(row["rekeningnummer tegenpartij"], []), key=len, reverse=True):
            if name and re.match(rf"{re.escape(name)}(?:\s|$)", rest, re.I):
                message = re.sub(rf"(?:^|\s+)NAAR {_IBAN}\b.*$", "", rest[len(name):]).strip()
                row["Naam tegenpartij"] = name
                row["Mededelingen"] = re.sub(r"\s+REF\. ?: ?\S*$", "", message).strip()
                break


def _text_key(text: str) -> str:
    """The text without spaces, because the CSV pads its lines, and without the bank reference only the CSV has."""
    return re.sub(r"\s+", "", _BANK_REFERENCE.sub("", text)).upper()


class StatementMatcher:
    """Pairs a statement's transactions with those of CSV exports, each at most once.

    The same transaction has the same booking date, value date and amount, and the same statement and transaction
    number, or the same text when the CSV was made before Belfius numbered it."""

    def __init__(self) -> None:
        self._waiting: dict[tuple[str, str, int], list[tuple[Any, str, str]]] = defaultdict(list)

    @staticmethod
    def _numbers(source: dict[str, str]) -> str:
        statement, number = source.get("Rekeninguittrekselnummer") or "", source.get("Transactienummer") or ""
        if not (statement.isdigit() and number.isdigit()):
            return ""
        return f"{int(statement)}/{int(number)}"

    def add(self, item: Any, booked: str, valued: str, cents: int, source: dict[str, str]) -> None:
        self._waiting[(booked, valued, cents)].append(
            (item, self._numbers(source), _text_key(source.get("Omschrijving") or ""))
        )

    def take(self, booked: str, valued: str, cents: int, source: dict[str, str]) -> Optional[Any]:
        """The waiting item that is this transaction, or None; it is not given out again."""
        waiting = self._waiting.get((booked, valued, cents), [])
        numbers, text = self._numbers(source), _text_key(source.get("Omschrijving") or "")
        found = next((entry for entry in waiting if numbers and entry[1] == numbers), None) or next(
            (entry for entry in waiting if entry[2] == text and not (numbers and entry[1])), None
        )
        if found is None:
            return None
        waiting.remove(found)
        return found[0]
