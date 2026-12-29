"""Trial: compare the bank transactions Billit passes on with the bank's own CSV exports.

Read-only. It sends only GET requests to Billit, reads the CSV files and prints counts; it never opens pfm's
database and saves nothing. The API key comes from the macOS Keychain. Store it once with:

    security add-generic-password -s pfm-billit -a billit -w

(it asks for the key, so the key doesn't end up in the shell history). An entry of another app of yours that holds
{"key", "party"} works too, with --keychain-service and --keychain-account. Then:

    .venv/bin/python scripts/billit_trial.py <export.csv> [<export.csv> ...]

--show also prints the transactions that differ, with their details: only for your own screen.
"""

import argparse
import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.pfm.core.database import masked_iban  # noqa: E402
from backend.pfm.core.parsing import parse_export  # noqa: E402

API = "https://api.billit.be"
KEYCHAIN_SERVICE = "pfm-billit"
PAGE_SIZE = 100
MAX_PAGES = 100
DATE_SLACK = timedelta(days=5)


class TrialError(Exception):
    """A problem to show to the user as it is."""


@dataclass(frozen=True)
class Entry:
    account: str
    day: date
    cents: int
    counterparty: str
    text: str
    reference: str = ""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would send the API key along to another address."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def keychain_login(service: str, account: Optional[str]) -> tuple[str, Optional[int]]:
    """The API key and, when it is stored with it, the PartyID: the entry is the key itself or {"key", "party"}."""
    command = ["/usr/bin/security", "find-generic-password", "-s", service, *(["-a", account] if account else []), "-w"]
    found = subprocess.run(command, capture_output=True, text=True, timeout=30)
    if found.returncode or not found.stdout.strip():
        raise TrialError(
            "No Billit API key in the Keychain. Store it with: "
            f"security add-generic-password -s {KEYCHAIN_SERVICE} -a billit -w"
        )
    return parse_login(found.stdout.strip())


def parse_login(stored: str) -> tuple[str, Optional[int]]:
    if not stored.startswith("{"):
        return stored, None
    try:
        login = json.loads(stored)
        return str(login["key"]), int(login["party"]) if login.get("party") else None
    except (ValueError, KeyError, TypeError):
        raise TrialError("The Keychain entry doesn't hold a Billit key.") from None


def billit_get(key: str, party: Optional[int] = None) -> Callable[[str], Any]:
    """A function that GETs a Billit URL and returns its JSON."""
    opener = urllib.request.build_opener(_NoRedirects)

    def get(url: str) -> Any:
        if not url.startswith(API + "/"):
            raise TrialError("Billit pointed to an address outside its API, so the script stopped.")
        headers = {"ApiKey": key, "Accept": "application/json", "User-Agent": "bank-import-trial"}
        if party is not None:
            headers["PartyID"] = str(party)
        try:
            with opener.open(urllib.request.Request(url, headers=headers), timeout=30) as response:
                return json.loads(response.read(), parse_float=Decimal)
        except urllib.error.HTTPError as error:
            hint = " Check the API key and whether your subscription includes the API." if error.code in (401, 403) else ""
            raise TrialError(f"Billit answered with error {error.code}.{hint}") from None
        except (urllib.error.URLError, TimeoutError) as error:
            raise TrialError(f"Billit could not be reached: {getattr(error, 'reason', error)}") from None
        except ValueError:
            raise TrialError("Billit's answer was not JSON.") from None

    return get


def choose_party(account: dict[str, Any], wanted: Optional[int]) -> int:
    parties = [company["PartyID"] for company in account.get("Companies") or []]
    if wanted is not None:
        if wanted not in parties:
            raise TrialError("This API key has no access to that company number.")
        return wanted
    if len(parties) != 1:
        raise TrialError(f"This API key reaches {len(parties)} companies; choose one with --party <PartyID>.")
    return parties[0]


def fetch_transactions(get: Callable[[str], Any], since: date) -> list[dict[str, Any]]:
    """All transactions with a value date from `since`, page by page."""
    items: list[dict[str, Any]] = []
    for _ in range(MAX_PAGES):
        query = urllib.parse.urlencode({
            "$filter": f"ValueDate ge DateTime'{since.isoformat()}'",
            "$orderby": "BankAccountTransactionID",
            "$top": PAGE_SIZE,
            "$skip": len(items),
        })
        page = get(f"{API}/v1/financialTransactions?{query}").get("Items") or []
        if not page:
            return items
        items.extend(page)
    raise TrialError(f"Billit returned more than {MAX_PAGES} pages; use exports of a shorter period.")


def billit_entry(item: dict[str, Any]) -> Entry:
    """Billit's amounts have no sign; the direction is in TransactionType."""
    direction = (item.get("TransactionType") or "").strip().lower()
    if direction not in ("debet", "debit", "credit"):
        raise TrialError(f"Unknown transaction type from Billit: {direction or 'empty'}")
    cents = int((abs(Decimal(str(item["TotalAmount"]))) * 100).quantize(Decimal("1")))
    return Entry(
        account=(item.get("IBAN") or "").replace(" ", "").upper(),
        day=datetime.fromisoformat(item["ValueDate"][:10]).date(),
        cents=cents if direction == "credit" else -cents,
        counterparty=(item.get("IBANCounterParty") or "").replace(" ", "").upper(),
        text=" ".join(
            item.get(field) or ""
            for field in ("NameCounterParty", "Description", "Note", "FreeMessage", "BankReference", "ClientReference")
        ),
        reference=str(item.get("BankAccountTransactionID") or ""),
    )


def csv_entries(paths: list[Path]) -> list[Entry]:
    """The exports' transactions by value date; a row that several overlapping exports repeat counts once."""
    merged: Counter[tuple] = Counter()
    entries: dict[tuple, Entry] = {}
    for path in paths:
        parsed = parse_export(path.read_bytes())
        if parsed.kind != "bank" or parsed.bank not in ("KBC", "Belfius"):
            raise TrialError(f"{path.name} is not a KBC or Belfius account export.")
        in_file: Counter[tuple] = Counter()
        for row in parsed.rows:
            entry = Entry(
                account=parsed.account,
                day=datetime.strptime(row["Valuta"], "%d/%m/%Y").date(),
                cents=int(row["_amount_cents"]),
                counterparty=row.get("rekeningnummer tegenpartij", "").replace(" ", "").upper(),
                text=" ".join(
                    row.get(field, "")
                    for field in ("Naam tegenpartij", "Omschrijving", "Vrije mededeling", "Mededelingen",
                                  "gestructureerde mededeling")
                ),
            )
            identity = (entry, row["_booking_date"])
            in_file[identity] += 1
            entries[identity] = entry
        merged |= in_file
    return [entries[identity] for identity, count in merged.items() for _ in range(count)]


def match(left: list[Entry], right: list[Entry]) -> tuple[list[tuple[Entry, Entry]], list[Entry], list[Entry]]:
    """Pair entries of one account with the same amount: first on the same value date, then up to 5 days apart.

    Equal candidates are paired by the words their texts share, so two equal payments don't swap."""
    pairs: list[tuple[Entry, Entry]] = []
    open_left, open_right = list(left), list(right)
    for slack in (timedelta(0), DATE_SLACK):
        candidates = sorted(
            (
                (abs((a.day - b.day).days), -shared_words(a.text, b.text), i, j)
                for i, a in enumerate(open_left)
                for j, b in enumerate(open_right)
                if a.cents == b.cents and abs(a.day - b.day) <= slack
            ),
        )
        used_left: set[int] = set()
        used_right: set[int] = set()
        for _, _, i, j in candidates:
            if i not in used_left and j not in used_right:
                used_left.add(i)
                used_right.add(j)
                pairs.append((open_left[i], open_right[j]))
        open_left = [entry for i, entry in enumerate(open_left) if i not in used_left]
        open_right = [entry for j, entry in enumerate(open_right) if j not in used_right]
    return pairs, open_left, open_right


def words(text: str) -> set[str]:
    return {word for word in re.split(r"\W+", text.upper()) if len(word) > 2}


def shared_words(bank_text: str, billit_text: str) -> float:
    """The share of the bank text's words that Billit's text has too."""
    wanted = words(bank_text)
    return len(wanted & words(billit_text)) / len(wanted) if wanted else 1.0


def compare(csv_rows: list[Entry], billit_rows: list[Entry], show: bool = False) -> list[str]:
    """The report, per account. Without `show` it holds counts only."""
    lines: list[str] = []
    for account in sorted({entry.account for entry in csv_rows}):
        ours = [entry for entry in csv_rows if entry.account == account]
        theirs = [entry for entry in billit_rows if entry.account == account]
        lines.append(f"Account {masked_iban(account)}")
        if not theirs:
            lines.append("  Billit has no transactions for this account in this period. Is its bank link active?")
            continue
        # Matched over everything, but only judged where both sides must be complete: the shared period without its
        # edges, where a value date can fall just outside one of the two.
        start = max(min(e.day for e in ours), min(e.day for e in theirs)) + DATE_SLACK
        end = min(max(e.day for e in ours), max(e.day for e in theirs)) - DATE_SLACK
        pairs, only_csv, only_billit = match(ours, theirs)
        # What falls outside that period is never dropped silently: a bank link that stopped shows up here.
        lines.append(f"  CSV covers {min(e.day for e in ours)} to {max(e.day for e in ours)}: {len(ours)} transactions")
        lines.append(
            f"  Billit covers {min(e.day for e in theirs)} to {max(e.day for e in theirs)}: {len(theirs)} transactions"
        )
        for name, unmatched, other in (("CSV", only_csv, "Billit"), ("Billit", only_billit, "the CSV")):
            outside = sum(not start <= entry.day <= end for entry in unmatched)
            if outside:
                lines.append(f"  WARNING: {other} lacks {outside} more {name} transactions, outside the compared period")
        pairs = [pair for pair in pairs if start <= pair[0].day <= end]
        only_csv = [entry for entry in only_csv if start <= entry.day <= end]
        only_billit = [entry for entry in only_billit if start <= entry.day <= end]
        if start > end or not (pairs or only_csv or only_billit):
            lines.append("  The CSV and Billit share too short a period to compare.")
            continue
        references = [entry.reference for entry in theirs]
        both_named = [(a, b) for a, b in pairs if a.counterparty]
        overlaps = [shared_words(a.text, b.text) for a, b in pairs]
        lines += [
            f"  Compared by value date: {start} to {end}",
            f"  In both: {len(pairs)}",
            f"  Only in the CSV: {len(only_csv)}",
            f"  Only in Billit: {len(only_billit)}",
            f"  Same value date: {sum(a.day == b.day for a, b in pairs)} of {len(pairs)}",
            f"  Same counterparty IBAN: {sum(a.counterparty == b.counterparty for a, b in both_named)}"
            f" of {len(both_named)} that have one in the CSV",
            f"  All words of the bank text present: {sum(o == 1 for o in overlaps)} of {len(pairs)};"
            f" at least half: {sum(o >= 0.5 for o in overlaps)}",
            f"  Billit transactions without an id: {sum(not r for r in references)};"
            f" ids used twice: {len([r for r, n in Counter(references).items() if r and n > 1])}",
        ]
        if show:
            lines += [f"  Only in the CSV:  {e.day} {e.cents / 100:.2f} {e.text}" for e in only_csv]
            lines += [f"  Only in Billit:   {e.day} {e.cents / 100:.2f} {e.text}" for e in only_billit]
            for a, b in pairs:
                if shared_words(a.text, b.text) < 1:
                    lines += [f"  Text differs:     {a.day} {a.cents / 100:.2f}", f"    CSV:    {a.text}", f"    Billit: {b.text}"]
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare Billit's bank transactions with bank CSV exports (read-only).")
    parser.add_argument("exports", nargs="+", type=Path, metavar="export.csv")
    parser.add_argument("--party", type=int, help="Billit's PartyID, when the key reaches several companies")
    parser.add_argument("--keychain-service", default=KEYCHAIN_SERVICE, help="the Keychain entry that holds the API key")
    parser.add_argument("--keychain-account", help="the account name of that entry")
    parser.add_argument("--show", action="store_true", help="also print the transactions that differ, with details")
    options = parser.parse_args()
    try:
        ours = csv_entries(options.exports)
        key, party = keychain_login(options.keychain_service, options.keychain_account)
        if options.party or not party:
            party = choose_party(billit_get(key)(f"{API}/v1/account/accountInformation"), options.party)
        items = fetch_transactions(billit_get(key, party), min(entry.day for entry in ours) - DATE_SLACK)
        print("\n".join(compare(ours, [billit_entry(item) for item in items], options.show)))
    except (TrialError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
