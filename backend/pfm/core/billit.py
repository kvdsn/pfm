"""Bank transactions fetched from Billit, the owner's invoicing service, which gets them from the bank.

This can only look: GET requests to one address, two paths. It runs only when the owner clicks "Fetch transactions".
The API key stays in the macOS Keychain; PFM_BILLIT_KEYCHAIN names its entry as "service" or "service/account", and
without it the feature is off. A fetched transaction lacks the bank's booking date and balance, and
`billit_texts.py` rewrites its texts to the export's wording. `imports.py` lets a later CSV take its place.
"""

import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Optional

from .billit_texts import bank_texts

API = "https://api.billit.be"
PATHS = ("/v1/account/accountInformation", "/v1/financialTransactions")
KEYCHAIN_VARIABLE = "PFM_BILLIT_KEYCHAIN"
PAGE_SIZE = 100
MAX_PAGES = 100
# Marks a stored transaction as fetched, followed by Billit's id. An export's fingerprint is a hash, so never this.
FINGERPRINT_PREFIX = "billit:"

Get = Callable[[str], Any]


class BillitError(ValueError):
    """A problem to show to the owner as it is; never holds the key or a transaction."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would send the API key along to another address."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def is_configured() -> bool:
    return bool(os.environ.get(KEYCHAIN_VARIABLE, "").strip())


def keychain_login(entry: str) -> tuple[str, Optional[int]]:
    """The API key and, when it is stored with it, the PartyID: the entry holds the key itself or {"key", "party"}."""
    service, _, account = entry.strip().partition("/")
    command = ["/usr/bin/security", "find-generic-password", "-s", service, *(["-a", account] if account else []), "-w"]
    try:
        found = subprocess.run(command, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        raise BillitError("The Keychain didn't answer, so Billit's API key could not be read. Try again.") from None
    if found.returncode or not found.stdout.strip():
        raise BillitError("The Keychain has no Billit API key. Enter the key again where it is kept.")
    return parse_login(found.stdout.strip())


def parse_login(stored: str) -> tuple[str, Optional[int]]:
    if not stored.startswith("{"):
        return stored, None
    try:
        login = json.loads(stored)
        return str(login["key"]), int(login["party"]) if login.get("party") else None
    except (ValueError, KeyError, TypeError):
        raise BillitError("The Keychain entry doesn't hold a Billit API key.") from None


def client(key: str, party: Optional[int] = None, paths: tuple[str, ...] = PATHS) -> Get:
    """A function that GETs a Billit URL and returns its JSON. The app itself never passes other `paths`."""
    opener = urllib.request.build_opener(_NoRedirects)

    def get(url: str) -> Any:
        if url.partition("?")[0] not in {API + path for path in paths}:
            raise BillitError("Refused: that is not an address the app may use at Billit.")
        headers = {"ApiKey": key, "Accept": "application/json", "User-Agent": "bank-import"}
        if party is not None:
            headers["PartyID"] = str(party)
        def answer() -> Any:
            with opener.open(urllib.request.Request(url, headers=headers), timeout=30) as response:
                return json.loads(response.read(), parse_float=Decimal)

        try:
            try:
                return answer()
            except urllib.error.HTTPError:
                raise
            except OSError:  # Billit drops a connection now and then; an answer, also a refusal, is never asked again.
                return answer()
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                message = "Billit didn't accept the API key. Check the key at Billit before you try again."
            elif error.code == 429:
                message = "Billit blocks this connection for now, after too many requests or failed sign-ins. Try again later."
            else:
                message = f"Billit answered with error {error.code}. Try again later."
            raise BillitError(message) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise BillitError("Billit could not be reached. Check the internet connection and try again.") from None
        except ValueError:
            raise BillitError("Billit gave an answer the app can't read.") from None

    return get


def choose_party(account: dict[str, Any], wanted: Optional[int] = None) -> int:
    parties = [company["PartyID"] for company in account.get("Companies") or []]
    if wanted is not None:
        if wanted not in parties:
            raise BillitError("This API key has no access to that company number.")
        return wanted
    if len(parties) != 1:
        raise BillitError(f"This API key reaches {len(parties)} companies; store the PartyID with the key to choose one.")
    return parties[0]


def connect_billit(entry: str) -> Get:
    key, party = keychain_login(entry)
    return client(key, party or choose_party(client(key)(API + PATHS[0])))


def fetch_transactions(get: Get, since: date) -> list[dict[str, Any]]:
    """All transactions with a value date from `since`, page by page, each once."""
    items: dict[Any, dict[str, Any]] = {}
    seen = 0
    for _ in range(MAX_PAGES):
        query = urllib.parse.urlencode({
            "$filter": f"ValueDate ge DateTime'{since.isoformat()}'",
            "$orderby": "BankAccountTransactionID",
            "$top": PAGE_SIZE,
            "$skip": seen,
        })
        answer = get(f"{API}{PATHS[1]}?{query}")
        page = answer.get("Items") if isinstance(answer, dict) else None
        if not isinstance(page, list):
            raise BillitError("Billit gave an answer the app can't read.")
        if not page:
            return list(items.values())
        seen += len(page)
        for item in page:
            if not item.get("BankAccountTransactionID"):
                raise BillitError("Billit sent a transaction without an id, so nothing was fetched.")
            items[item["BankAccountTransactionID"]] = item
    raise BillitError("Billit has too many transactions for one time. Import a CSV for the older ones first.")


def amount_cents(item: dict[str, Any]) -> int:
    """Billit's amounts have no sign; the direction is in TransactionType."""
    direction = str(item.get("TransactionType") or "").strip().lower()
    if direction not in ("debet", "debit", "credit"):
        raise BillitError("Billit sent a transaction without a direction, so nothing was fetched.")
    try:
        cents = int((abs(Decimal(str(item["TotalAmount"]))) * 100).quantize(Decimal("1")))
    except (KeyError, InvalidOperation):
        raise BillitError("Billit sent a transaction without an amount, so nothing was fetched.") from None
    return cents if direction == "credit" else -cents


def value_date(item: dict[str, Any]) -> date:
    try:
        return datetime.fromisoformat(str(item["ValueDate"])[:10]).date()
    except (KeyError, ValueError):
        raise BillitError("Billit sent a transaction without a date, so nothing was fetched.") from None


def iban(value: Any) -> str:
    return re.sub(r"\s", "", str(value or "")).upper()


def export_row(item: dict[str, Any]) -> dict[str, str]:
    """A transaction in the shape of a KBC export row, as rules and descriptions read it."""
    if str(item.get("Currency") or "EUR").upper() != "EUR":
        raise BillitError("Billit sent a transaction in another currency than EUR, so nothing was fetched.")
    cents = amount_cents(item)
    day = value_date(item)

    def text(field: str) -> str:
        return " ".join(str(item.get(field) or "").split())

    party = iban(item.get("IBANCounterParty"))
    description, memo = bank_texts(
        text("Note"), text("Description"), text("NameCounterParty"), party, text("ExternalProviderTC"), cents, day
    )
    return {
        "Rekeningnummer": iban(item.get("IBAN")),
        "Munt": "EUR",
        "Datum": day.strftime("%d/%m/%Y"),
        "Valuta": day.strftime("%d/%m/%Y"),
        "Bedrag": f"{cents / 100:.2f}".replace(".", ","),
        "Naam tegenpartij": text("NameCounterParty"),
        "rekeningnummer tegenpartij": party,
        "Omschrijving": description,
        "Vrije mededeling": memo,
        "Billit text": " / ".join(filter(None, (text("Note"), text("Description")))),
        "Billit ID": str(item["BankAccountTransactionID"]),
        "_booking_date": day.isoformat(),
        "_value_date": day.isoformat(),
        "_amount_cents": str(cents),
        "_balance_cents": "",
        "_link": text("ExternalProviderTC"),
        "_fingerprint": FINGERPRINT_PREFIX + str(item["BankAccountTransactionID"]),
    }
