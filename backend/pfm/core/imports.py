"""Accounts, staged CSV imports, and import history."""

import json
import os
import sqlite3
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional, Sequence

from .database import (
    ACCOUNT_TYPES,
    UNCATEGORIZED,
    connect,
    default_flow_type,
    format_money,
    get_category_id,
    masked_iban,
    require_account_type,
)
from . import belfius_statements, billit
from .import_status import import_statuses, note_fetch
from .parsing import ParsedExport, parse_export, pending_fingerprints, transaction_fingerprint
from .reports import CHAIN_ORDER_NEWEST_FIRST_SQL, CHAIN_ORDER_SQL, CHAIN_ROWS_SQL
from .rules import account_rules, classify, matching_rule, rule_values
from .source_files import move_account_folder, save_source_file
from .statements import refresh_card_settlements, remove_empty_statements, store_statements

STAGING_TTL_SECONDS = 30 * 60
PREVIEW_ROWS = 10
# How far before the last export a fetch looks back, to recognize what is already there.
FETCH_OVERLAP = timedelta(days=15)
IS_FETCHED_SQL = f"fingerprint LIKE '{billit.FINGERPRINT_PREFIX}%'"
OLDEST_FIRST_SQL = "booking_date, import_id, row_number DESC"
IS_STATEMENT_PDF_SQL = f"fingerprint LIKE '{belfius_statements.FINGERPRINT_PREFIX}%'"


def account_label(bank: str, kind: str) -> str:
    """How the interface names an account's source, such as "KBC" or "Belfius card"."""
    return f"{bank} card" if kind == "card" else bank


def accounts_list(database_path: Path) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute("SELECT id, iban, account_type, bank, kind FROM accounts ORDER BY account_type, id").fetchall()
    return [
        {
            "id": row["id"],
            "masked_iban": masked_iban(row["iban"]),
            "account_type": row["account_type"],
            "label": account_label(row["bank"], row["kind"]),
        }
        for row in rows
    ]


def _balance_checks(db: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    """Order-free balance check of every bank account, by account id.

    A row is linked when its balance before the row (balance minus amount) is the balance of another row of the
    account. Every unlinked row except the earliest one marks a place where transactions are missing before it.
    Soft-deleted rows are part of the chain; rows without a balance cannot be checked and are only counted."""
    rows = db.execute(
        """
        SELECT t.account_id, t.booking_date, t.balance_cents, t.amount_cents, t.deleted_at
        FROM transactions t JOIN accounts a ON a.id = t.account_id
        WHERE a.kind = 'bank' AND t.balance_cents IS NOT NULL
        ORDER BY t.account_id, t.booking_date, t.import_id, t.row_number DESC
        """
    ).fetchall()
    unchecked = {
        row["account_id"]: row["n"]
        for row in db.execute(
            """
            SELECT t.account_id, COUNT(*) AS n FROM transactions t JOIN accounts a ON a.id = t.account_id
            WHERE a.kind = 'bank' AND t.deleted_at IS NULL AND t.balance_cents IS NULL GROUP BY t.account_id
            """
        )
    }
    by_account: dict[int, list[sqlite3.Row]] = {}
    for row in rows:
        by_account.setdefault(row["account_id"], []).append(row)
    checks: dict[int, dict[str, Any]] = {}
    for account in db.execute("SELECT id FROM accounts WHERE kind = 'bank'"):
        account_id = account["id"]
        account_rows = by_account.get(account_id, [])
        counts: dict[int, int] = {}
        for row in account_rows:
            counts[row["balance_cents"]] = counts.get(row["balance_cents"], 0) + 1
        gaps: list[dict[str, Any]] = []
        started = False
        for row in account_rows:
            before = row["balance_cents"] - row["amount_cents"]
            if counts.get(before, 0) - (1 if before == row["balance_cents"] else 0) > 0:
                continue
            # The earliest unlinked row is where the account's history starts. It need not be the first row by
            # date: a row booked late can carry an earlier date than the row the bank listed first.
            if not started:
                started = True
                continue
            if row["deleted_at"] is not None:
                continue
            earlier = [
                other["booking_date"]
                for other in account_rows
                if other["deleted_at"] is None and other["booking_date"] < row["booking_date"]
            ]
            gap = {"before": row["booking_date"], "after": max(earlier) if earlier else None}
            if gap not in gaps:
                gaps.append(gap)
        checks[account_id] = {"gaps": gaps, "unchecked": unchecked.get(account_id, 0)}
    return checks


def account_overview(database_path: Path, today: Optional[date] = None) -> list[dict[str, Any]]:
    """Every account of every entity with the period its active transactions cover, for the accounts view, each with its imports, newest first."""
    with connect(database_path) as db:
        accounts = db.execute("SELECT id, iban, account_type, bank, kind FROM accounts").fetchall()
        spans = {
            row["account_id"]: row
            for row in db.execute(
                """
                SELECT account_id, COUNT(*) AS transaction_count, MIN(booking_date) AS first_date,
                       MAX(booking_date) AS last_date
                FROM transactions WHERE deleted_at IS NULL GROUP BY account_id
                """
            )
        }
        # The newest balance is that of the last row in chain order (see reports.CHAIN_ROWS_SQL).
        balances = {
            row["account_id"]: row["balance_cents"]
            for row in db.execute(
                f"""
                SELECT account_id, balance_cents FROM (
                    SELECT account_id, balance_cents,
                           ROW_NUMBER() OVER (PARTITION BY account_id ORDER BY {CHAIN_ORDER_NEWEST_FIRST_SQL}) AS rank
                    FROM {CHAIN_ROWS_SQL}
                ) WHERE rank = 1
                """
            )
        }
        balance_checks = _balance_checks(db)
        statuses = import_statuses(db, today)
        last_imports = {
            row["account_id"]: row["imported_at"]
            for row in db.execute("SELECT account_id, MAX(imported_at) AS imported_at FROM imports GROUP BY account_id")
        }
        imports: dict[int, list[dict[str, Any]]] = {}
        for record in _import_records(db, "1 = 1", ()):
            imports.setdefault(record["account_id"], []).append(record)
    overview = [
        {
            "id": account["id"],
            "account_type": account["account_type"],
            "bank": account["bank"],
            "kind": account["kind"],
            "label": account_label(account["bank"], account["kind"]),
            "masked": masked_iban(account["iban"]),
            "transaction_count": spans[account["id"]]["transaction_count"] if account["id"] in spans else 0,
            "first_date": spans[account["id"]]["first_date"] if account["id"] in spans else None,
            "last_date": spans[account["id"]]["last_date"] if account["id"] in spans else None,
            "latest_balance": format_money(balances.get(account["id"])),
            "balance_check": balance_checks.get(account["id"]),
            "import_status": statuses[account["id"]],
            "last_import_at": last_imports.get(account["id"]),
            "imports": imports.get(account["id"], []),
        }
        for account in accounts
    ]
    overview.sort(
        key=lambda item: (
            ACCOUNT_TYPES.index(item["account_type"]), item["bank"], item["kind"] != "bank", item["label"], item["id"],
        )
    )
    return overview


def _find_account(db: sqlite3.Connection, iban: str) -> Optional[sqlite3.Row]:
    return db.execute("SELECT id, iban, bank, kind, account_type FROM accounts WHERE iban = ?", (iban,)).fetchone()


def _remap_account(db: sqlite3.Connection, account_id: int, account_type: str) -> None:
    """Move an account to the other account type, keeping category names."""
    for transaction in db.execute(
        """
        SELECT t.id, c.name AS category, c.is_income
        FROM transactions t JOIN categories c ON c.id = t.category_id
        WHERE t.account_id = ?
        """,
        (account_id,),
    ).fetchall():
        name = transaction["category"]
        if name != UNCATEGORIZED and not db.execute(
            "SELECT 1 FROM categories WHERE account_type = ? AND name = ?", (account_type, name)
        ).fetchone():
            # A category the target entity lacks keeps the source category's income flag.
            db.execute(
                "INSERT INTO categories(account_type, name, is_income) VALUES (?, ?, ?)",
                (account_type, name, int(transaction["is_income"])),
            )
        db.execute(
            "UPDATE transactions SET category_id = ?, category_rule_id = NULL WHERE id = ?",
            (get_category_id(db, account_type, name), transaction["id"]),
        )
    db.execute("UPDATE accounts SET account_type = ? WHERE id = ?", (account_type, account_id))


def _move_source_folder(database_path: Path, account: Any, account_type: str) -> None:
    """Best effort: a source-data folder that cannot be moved never undoes the remap."""
    try:
        move_account_folder(
            database_path, account["bank"], account["kind"], account["iban"], account["account_type"], account_type
        )
    except OSError:
        pass


def remap_account(database_path: Path, account_id: int, account_type: str) -> None:
    require_account_type(account_type)
    with connect(database_path) as db:
        account = db.execute(
            "SELECT iban, bank, kind, account_type FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if account is None:
            raise LookupError("Account not found")
        if account["account_type"] != account_type:
            _remap_account(db, account_id, account_type)
    if account["account_type"] != account_type:
        _move_source_folder(database_path, account, account_type)


def _known_fingerprints(db: sqlite3.Connection, account: Any) -> dict[str, Optional[int]]:
    """The account's stored fingerprints, with Belfius rows also under their pending fingerprint, each with the
    row's balance."""
    known: dict[str, Optional[int]] = {}
    if account is None:
        return known
    by_import: dict[int, list[sqlite3.Row]] = {}
    for row in db.execute(
        "SELECT import_id, fingerprint, source_json, balance_cents FROM transactions "
        "WHERE account_id = ? ORDER BY import_id, row_number",
        (account["id"],),
    ):
        known[row["fingerprint"]] = row["balance_cents"]
        by_import.setdefault(row["import_id"], []).append(row)
    for stored in by_import.values():
        for row, pending in zip(stored, pending_fingerprints([json.loads(row["source_json"]) for row in stored])):
            if pending is not None:
                known.setdefault(pending, row["balance_cents"])
    return known


def _is_known(fingerprint: str, pending: Optional[str], known: Any) -> bool:
    return fingerprint in known or (pending is not None and pending in known)


def _row_fingerprint(row: dict[str, str]) -> str:
    """A fetched or PDF statement row brings its own fingerprint; an export's row is its fingerprint."""
    return row.get("_fingerprint") or transaction_fingerprint(row)


def _is_statement_pdf(rows: Sequence[dict[str, str]]) -> bool:
    return bool(rows) and belfius_statements.SOURCE_COLUMN in rows[0]


def _prepare_statement_pdf(db: sqlite3.Connection, account: Any, rows: list[dict[str, str]]) -> None:
    """Mark the PDF statement's rows that an export or an earlier PDF already brought, and name the counterparties
    that earlier transactions know. Does nothing for other files."""
    if account is None or not _is_statement_pdf(rows):
        return
    stored = belfius_statements.StatementMatcher()
    names: dict[str, list[str]] = {}
    for row in db.execute(
        f"""
        SELECT id, booking_date, value_date, source_amount_cents, counterparty_iban, merchant, source_json,
               {IS_FETCHED_SQL} AS fetched
        FROM transactions WHERE account_id = ? ORDER BY {OLDEST_FIRST_SQL}
        """,
        (account["id"],),
    ):
        if row["counterparty_iban"] and row["merchant"] and row["merchant"] not in names.setdefault(row["counterparty_iban"], []):
            names[row["counterparty_iban"]].append(row["merchant"])
        if not row["fetched"]:  # a fetched one is replaced by the statement's row
            stored.add(
                row["id"], row["booking_date"], row["value_date"], row["source_amount_cents"], json.loads(row["source_json"])
            )
    belfius_statements.name_counterparties(rows, names)
    for row in reversed(rows):  # oldest first: of equal payments, an export made earlier has the first ones
        found = stored.take(row["_booking_date"], row["_value_date"], int(row["_amount_cents"]), row)
        row["_known"] = "" if found is None else "1"


def _statement_pdf_rows(
    db: sqlite3.Connection, account_id: int, rows: list[dict[str, str]], existing: Any
) -> dict[int, sqlite3.Row]:
    """For each of a CSV's new rows, by index, the stored row of a PDF statement that is the same transaction."""
    if _is_statement_pdf(rows):
        return {}
    statements = belfius_statements.StatementMatcher()
    for stored in db.execute(
        f"""
        SELECT id, booking_date, value_date, source_amount_cents, balance_cents, category_source, source_json, fingerprint
        FROM transactions WHERE account_id = ? AND {IS_STATEMENT_PDF_SQL} ORDER BY {OLDEST_FIRST_SQL}
        """,
        (account_id,),
    ):
        statements.add(
            stored, stored["booking_date"], stored["value_date"], stored["source_amount_cents"],
            json.loads(stored["source_json"]),
        )
    found: dict[int, sqlite3.Row] = {}
    for index, (row, pending) in reversed(list(enumerate(zip(rows, pending_fingerprints(rows))))):  # oldest first
        if _is_known(transaction_fingerprint(row), pending, existing):
            continue
        stored = statements.take(row["_booking_date"], _row_value_date(row), int(row["_amount_cents"]), row)
        if stored is not None:
            found[index] = stored
    return found


def _fetched_between(db: sqlite3.Connection, account_id: int, since: str, rows: list[dict[str, str]]) -> int:
    """The sum of the fetched transactions between the export row of `since` and these rows, without those that are
    in these rows too."""
    repeated = Counter(_same_payment(_row_value_date(row), int(row["_amount_cents"])) for row in rows)
    total = 0
    for stored in db.execute(
        f"SELECT value_date, source_amount_cents FROM transactions WHERE account_id = ? AND {IS_FETCHED_SQL} "
        "AND booking_date >= ? AND booking_date < ? ORDER BY value_date, id",
        (account_id, since, min(row["_booking_date"] for row in rows)),
    ):
        payment = _same_payment(stored["value_date"], stored["source_amount_cents"])
        if repeated[payment] > 0:
            repeated[payment] -= 1
        else:
            total += int(stored["source_amount_cents"])
    return total


def fill_chained_balances(
    db: sqlite3.Connection, rows: list[dict[str, str]], account: Any, known: dict[str, Optional[int]]
) -> None:
    """Reconstruct missing Belfius balances: back from a newer import, or else forward from the balances of the
    rows this export repeats, starting from the last balance before it."""
    if not rows or rows[0].get("_chain_anchor") != "1":
        return
    for row in rows:
        row.pop("_chain_anchor", None)
    if account is None:
        return
    # The balances that a PDF statement printed for these rows are certain, also where rows are missing in between.
    printed = {
        rows[index]["_row_number"]: int(stored["balance_cents"])
        for index, stored in _statement_pdf_rows(db, int(account["id"]), rows, known).items()
        if stored["balance_cents"] is not None
    }
    oldest_first = sorted(
        zip(rows, pending_fingerprints(rows)), key=lambda pair: int(pair[0]["_row_number"]), reverse=True
    )
    newest_date = max(row["_booking_date"] for row in rows)
    anchor = db.execute(
        f"""
        SELECT amount_cents, balance_cents FROM transactions
        WHERE account_id = ? AND deleted_at IS NULL
          AND balance_cents IS NOT NULL AND booking_date > ? AND NOT {IS_FETCHED_SQL}
        ORDER BY booking_date ASC, id DESC
        LIMIT 1
        """,
        (int(account["id"]), newest_date),
    ).fetchone()
    if anchor is not None:
        balance = int(anchor["balance_cents"]) - int(anchor["amount_cents"])
        for row, _ in reversed(oldest_first):
            balance = printed.get(row["_row_number"], balance)
            row["_balance_cents"] = str(balance)
            balance -= int(row["_amount_cents"])
        return
    before = db.execute(
        f"""
        SELECT booking_date, balance_cents FROM transactions
        WHERE account_id = ? AND deleted_at IS NULL
          AND balance_cents IS NOT NULL AND booking_date < ? AND NOT {IS_FETCHED_SQL}
        ORDER BY booking_date DESC, import_id DESC, row_number ASC
        LIMIT 1
        """,
        (int(account["id"]), min(row["_booking_date"] for row in rows)),
    ).fetchone()
    running = None if before is None else int(before["balance_cents"])
    if running is not None:
        running += _fetched_between(db, int(account["id"]), before["booking_date"], rows)
    for row, pending in oldest_first:
        fingerprint = transaction_fingerprint(row)
        stored = known.get(fingerprint) if fingerprint in known else known.get(pending) if pending else None
        stored = printed.get(row["_row_number"], stored)
        if stored is not None:
            running = stored
        elif running is not None:
            running += int(row["_amount_cents"])
        if running is not None:
            row["_balance_cents"] = str(running)


def _same_payment(value_date: Optional[str], cents: int) -> tuple[str, int]:
    """What a fetched transaction and its row in an export share: the texts and the booking date differ."""
    return (value_date or "", cents)


def _row_value_date(row: dict[str, str]) -> str:
    return row.get("_value_date") or datetime.strptime(row["Valuta"], "%d/%m/%Y").date().isoformat()


def _party(row: Any) -> tuple[str, str]:
    """The other side of a payment, from an export's or a fetched row, or a stored transaction."""
    if isinstance(row, sqlite3.Row):
        return row["counterparty_iban"], row["merchant"].casefold()
    number = row.get("rekeningnummer tegenpartij", "").replace(" ", "").upper()
    return number, row.get("Naam tegenpartij", "").casefold()


def _pair_equal_payments(left: Sequence[Any], right: Sequence[Any]) -> list[tuple[int, int]]:
    """Pair payments of the same date and amount, as indexes: the same counterparty first, the rest in order.

    A different counterparty never rules a pair out: banks and Billit write some account numbers differently."""
    pairs: list[tuple[int, int]] = []
    open_left, open_right = list(range(len(left))), list(range(len(right)))
    for part in (0, 1):  # the account number, then the name
        for i in list(open_left):
            party = _party(left[i])[part]
            j = next((j for j in open_right if party and _party(right[j])[part] == party), None)
            if j is not None:
                pairs.append((i, j))
                open_left.remove(i)
                open_right.remove(j)
    return pairs + list(zip(open_left, open_right))


def _exported_until(db: sqlite3.Connection, account_id: int) -> tuple[Optional[date], timedelta]:
    """The newest booking date in the account's exports, and how long after its value date the bank has booked a
    transaction at most: nothing at KBC, over a week at Belfius. A fetched transaction has only a value date, so one
    from up to that long before the newest booking date can still be new."""
    found = db.execute(
        f"""
        SELECT MAX(booking_date) AS last, MAX(julianday(booking_date) - julianday(value_date)) AS lag
        FROM transactions WHERE account_id = ? AND NOT {IS_FETCHED_SQL}
        """,
        (account_id,),
    ).fetchone()
    if found["last"] is None:
        return None, timedelta(0)
    return date.fromisoformat(found["last"]), min(timedelta(days=max(0, round(found["lag"] or 0))), FETCH_OVERLAP)


def _merge_links(links: list[list[dict[str, str]]]) -> list[dict[str, str]]:
    """The equal payments that several bank links hold together, each once."""
    def clearly_different(a: dict[str, str], b: dict[str, str]) -> bool:
        # A collective payment is seen double with the account itself as the other side in one link.
        own = a["Rekeningnummer"]
        return all(one and other and one != other and own not in (one, other) for one, other in zip(_party(a), _party(b)))

    complete, *others = sorted(links, key=len, reverse=True)
    complete = list(complete)
    for link in others:
        pool = list(complete)
        rest = []
        for row in link:
            same = next((one for one in pool if any(x and x == y for x, y in zip(_party(one), _party(row)))), None)
            if same is None:
                rest.append(row)
            else:
                pool.remove(same)
        for row in rest:
            same = next((one for one in pool if not clearly_different(one, row)), None)
            if same is None:
                complete.append(row)
            else:
                pool.remove(same)
    return complete


def _mark_known_fetched(db: sqlite3.Connection, account_id: int, rows: list[dict[str, str]]) -> None:
    """Mark the fetched rows that are already stored, under Billit's id or as the same payment.

    An account linked to Billit in two ways (CODA and PSD2) can have a payment twice there, each under its own id. So
    of equal payments there are as many as the link with the most has, plus those another link clearly has for someone
    else, and those not stored yet are new."""
    stored: dict[tuple[str, int], list[sqlite3.Row]] = {}
    for row in db.execute(
        "SELECT fingerprint, value_date, source_amount_cents, counterparty_iban, merchant FROM transactions "
        "WHERE account_id = ? ORDER BY id",
        (account_id,),
    ):
        stored.setdefault(_same_payment(row["value_date"], row["source_amount_cents"]), []).append(row)
    fetched_ids = {row["fingerprint"] for rows_ in stored.values() for row in rows_}
    equal: dict[tuple[str, int], dict[str, list[dict[str, str]]]] = {}
    for row in rows:
        row["_known"] = "1"
        links = equal.setdefault(_same_payment(row["_value_date"], int(row["_amount_cents"])), {})
        links.setdefault(row["_link"], []).append(row)
    for payment, links in equal.items():
        there = stored.get(payment, [])
        complete = _merge_links(list(links.values()))
        here = [row for row in complete if row["_fingerprint"] not in fetched_ids]
        same_ids = {row["_fingerprint"] for row in complete}
        paired = {i for i, _ in _pair_equal_payments(here, [row for row in there if row["fingerprint"] not in same_ids])}
        for i, row in enumerate(here):
            if i not in paired:
                row["_known"] = ""


def _chain_fetched_balances(db: sqlite3.Connection, account_id: int) -> None:
    """Give the account's fetched transactions their place between its exports, a booking date and a balance.

    An export's opening balance already includes what was fetched for a gap before it, so those go into that gap: the
    ones that add up to it, or else the ones dated in it. The others were booked after the last export."""
    exported = db.execute(
        f"""
        SELECT m, balance_cents, source_amount_cents FROM {CHAIN_ROWS_SQL}
        WHERE account_id = ? AND NOT {IS_FETCHED_SQL} ORDER BY {CHAIN_ORDER_SQL}
        """,
        (account_id,),
    ).fetchall()
    waiting = db.execute(
        f"""
        SELECT id, value_date, source_amount_cents FROM transactions WHERE account_id = ? AND {IS_FETCHED_SQL}
        ORDER BY value_date, CAST(substr(fingerprint, {len(billit.FINGERPRINT_PREFIX) + 1}) AS INTEGER)
        """,
        (account_id,),
    ).fetchall()
    if not waiting:
        return

    def place(rows: list[sqlite3.Row], running: Optional[int], first: str, last: Optional[str]) -> None:
        for row in rows:
            if running is not None:
                running += int(row["source_amount_cents"])
            day = max(row["value_date"], first)
            day = min(day, last) if last else day
            db.execute(
                "UPDATE transactions SET booking_date = ?, balance_date = ?, balance_cents = ? WHERE id = ?",
                (day, day, running, row["id"]),
            )

    for before, after in zip(exported, exported[1:]):
        gap = after["balance_cents"] - after["source_amount_cents"] - before["balance_cents"]
        if not gap or not waiting:
            continue
        # A value date can be some days off the booking date, so first the run of transactions that adds up exactly.
        reach = (date.fromisoformat(after["m"]) + FETCH_OVERLAP).isoformat()
        since = (date.fromisoformat(before["m"]) - FETCH_OVERLAP).isoformat()
        near = [row for row in waiting if since <= row["value_date"] <= reach]
        dated = [row for row in near if before["m"] <= row["value_date"] < after["m"]]
        inside = dated
        if sum(row["source_amount_cents"] for row in dated) != gap:
            runs = [near[i:j] for i in range(len(near)) for j in range(i + 1, len(near) + 1)]
            exact = [run for run in runs if sum(row["source_amount_cents"] for row in run) == gap]
            inside = exact[0] if len(exact) == 1 else dated
        # The day before the next export, unless both exports share a day.
        latest = (date.fromisoformat(after["m"]) - timedelta(days=1)).isoformat()
        place(inside, int(before["balance_cents"]), before["m"], max(before["m"], latest))
        placed = {row["id"] for row in inside}
        waiting = [row for row in waiting if row["id"] not in placed]

    until, _ = _exported_until(db, account_id)
    last_day = max(filter(None, (until.isoformat() if until else "", exported[-1]["m"] if exported else "")), default="")
    # Newer export rows without a balance leave nothing to continue from.
    unknown = not exported or db.execute(
        f"SELECT 1 FROM transactions WHERE account_id = ? AND deleted_at IS NULL AND balance_cents IS NULL "
        f"AND NOT {IS_FETCHED_SQL} AND booking_date >= ?",
        (account_id, exported[-1]["m"]),
    ).fetchone()
    place(waiting, None if unknown else int(exported[-1]["balance_cents"]), last_day, None)


def _import_records(db: sqlite3.Connection, where: str, params: tuple, limit: Optional[int] = None) -> list[dict[str, Any]]:
    """Imports matching `where` (over the `a` accounts alias), newest first, with their active transaction counts."""
    rows = db.execute(
        f"""
        SELECT i.id, i.account_id, i.filename, i.imported_at, i.row_count, i.inserted_count,
               i.duplicate_count, a.iban, a.bank, a.kind, COUNT(t.id) AS transaction_count,
               COALESCE(SUM(t.note != '' OR t.follow_up IS NOT NULL), 0) AS annotated
        FROM imports i
        JOIN accounts a ON a.id = i.account_id
        LEFT JOIN transactions t ON t.import_id = i.id AND t.deleted_at IS NULL
        WHERE {where}
        GROUP BY i.id
        ORDER BY i.imported_at DESC, i.id DESC
        LIMIT ?
        """,
        (*params, -1 if limit is None else limit),
    ).fetchall()
    return [
        {
            **{key: row[key] for key in (
                "id", "account_id", "filename", "imported_at", "row_count", "inserted_count",
                "duplicate_count", "transaction_count", "annotated",
            )},
            "masked_iban": masked_iban(row["iban"]),
            "account_label": account_label(row["bank"], row["kind"]),
        }
        for row in rows
    ]


def import_history(database_path: Path, account_type: str, limit: Optional[int] = None) -> list[dict[str, Any]]:
    """An account type's imports, newest first; all of them unless `limit` is given."""
    with connect(database_path) as db:
        return _import_records(db, "a.account_type = ?", (account_type,), limit)


def undo_import(database_path: Path, import_id: int) -> dict[str, Any]:
    """Remove an import's transactions; account mappings and categories are kept."""
    with connect(database_path) as db:
        imported = db.execute("SELECT filename, account_id FROM imports WHERE id = ?", (import_id,)).fetchone()
        if imported is None:
            raise LookupError("Import not found")
        db.execute(
            """
            UPDATE transactions SET replaced_by_statement_id = NULL
            WHERE replaced_by_statement_id IN (
                SELECT statement_id FROM transactions WHERE import_id = ? AND statement_id IS NOT NULL
            )
            """,
            (import_id,),
        )
        # Clear the claims' links to these transactions first, so no claim keeps pointing at a deleted one.
        for column in ("source_transaction_id", "paid_transaction_id"):
            db.execute(
                f"UPDATE reimbursement_claims SET {column} = NULL "
                f"WHERE {column} IN (SELECT id FROM transactions WHERE import_id = ?)",
                (import_id,),
            )
        # Planned items booked by these transactions become unbooked; their dismissed matches go with them.
        db.execute(
            "UPDATE planned_items SET transaction_id = NULL "
            "WHERE transaction_id IN (SELECT id FROM transactions WHERE import_id = ?)",
            (import_id,),
        )
        db.execute(
            "DELETE FROM planned_match_dismissals WHERE transaction_id IN (SELECT id FROM transactions WHERE import_id = ?)",
            (import_id,),
        )
        deleted = db.execute("DELETE FROM transactions WHERE import_id = ?", (import_id,))
        db.execute("DELETE FROM imports WHERE id = ?", (import_id,))
        _chain_fetched_balances(db, imported["account_id"])
        remove_empty_statements(db)
        refresh_card_settlements(db)
    return {"filename": imported["filename"], "removed_transactions": deleted.rowcount}


def _expire_staged_imports(staging: dict[str, Any], now: float) -> None:
    for token, staged in list(staging.items()):
        if now - staged["created_at"] > STAGING_TTL_SECONDS:
            staging.pop(token, None)


def _preview_rows(rows: list[dict[str, str]], rules: dict[str, Any]) -> list[dict[str, Any]]:
    preview = []
    for row in rows[:PREVIEW_ROWS]:
        cents = int(row["_amount_cents"])
        suggestions = {}
        for account_type, rules_for_type in rules.items():
            category, flow_type = classify(rules_for_type, cents, row)
            suggestions[account_type] = {"category": category, "flow_type": flow_type}
        preview.append(
            {"date": row["_booking_date"], **rule_values(row), "amount": format_money(cents), "suggestions": suggestions}
        )
    return preview


def stage_import(
    database_path: Path, filename: str, contents: bytes, staging: dict[str, Any]
) -> dict[str, Any]:
    """Parse an export and keep it staged for review; nothing is stored yet."""
    parsed = parse_export(contents)
    iban, rows, unknown_columns = parsed.account, parsed.rows, parsed.unknown_columns
    now = datetime.now().timestamp()
    _expire_staged_imports(staging, now)
    chained = bool(rows) and rows[0].get("_chain_anchor") == "1"
    with connect(database_path) as db:
        account = _find_account(db, iban)
        known = _known_fingerprints(db, account)
        fill_chained_balances(db, rows, account, known)
        _prepare_statement_pdf(db, account, rows)
        rules = {account_type: account_rules(db, account_type) for account_type in ACCOUNT_TYPES}

    duplicates = 0
    existing = set(known)
    for row, pending in zip(rows, pending_fingerprints(rows)):
        fingerprint = _row_fingerprint(row)
        if row.get("_known") or _is_known(fingerprint, pending, existing):
            duplicates += 1
        existing.update(item for item in (fingerprint, pending) if item)

    preview = _preview_rows(rows, rules)

    token = uuid.uuid4().hex
    safe_filename = Path(filename.replace("\\", "/")).name[:255] or "bank-export.csv"
    safe_filename = safe_filename.replace(iban, masked_iban(iban))
    staging[token] = {
        "parsed": parsed, "iban": iban, "rows": rows, "filename": safe_filename, "contents": contents, "created_at": now,
        "chained": chained,
    }
    account_type = account["account_type"] if account else None
    return {
        "token": token,
        "filename": safe_filename,
        "masked_iban": masked_iban(iban),
        "account_label": account_label(parsed.bank, parsed.kind),
        "account_type": account_type,
        "account_type_required": account_type is None,
        "transaction_count": len(rows),
        "duplicate_count": duplicates,
        "new_count": len(rows) - duplicates,
        "unknown_columns": unknown_columns,
        "preview": preview,
        "sample_truncated": len(rows) > PREVIEW_ROWS,
        "balances_deferred": chained,
        "last_date": max(row["_booking_date"] for row in rows),
    }


def stage_fetched(
    database_path: Path, staging: dict[str, Any], get: Optional[billit.Get] = None, today: Optional[date] = None
) -> dict[str, Any]:
    """Fetch the new transactions of every bank account Billit has too, and stage them per account for review.

    Only accounts with an export are fetched: their balance is the starting point. A transaction dated before the
    last export that isn't in it is left out and counted, because an export is complete for its period."""
    now = datetime.now().timestamp()
    _expire_staged_imports(staging, now)
    with connect(database_path) as db:
        accounts = []
        for account in db.execute("SELECT id, iban, bank, kind, account_type FROM accounts WHERE kind = 'bank' ORDER BY id").fetchall():
            last, lag = _exported_until(db, account["id"])
            if last is not None:
                accounts.append((account, last, lag))
        if not accounts:
            raise ValueError("Import a CSV of the bank account first; fetching continues from its last balance.")
        rules = {account_type: account_rules(db, account_type) for account_type in ACCOUNT_TYPES}
    get = get or billit.connect_billit(os.environ.get(billit.KEYCHAIN_VARIABLE, ""))
    items = billit.fetch_transactions(get, min(last for _, last, _ in accounts) - FETCH_OVERLAP)
    by_iban: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_iban.setdefault(billit.iban(item.get("IBAN")), []).append(item)

    previews, checked = [], []
    for account, last, lag in accounts:
        if account["iban"] not in by_iban:
            continue
        rows = [billit.export_row(item) for item in by_iban[account["iban"]] if billit.value_date(item) >= last - FETCH_OVERLAP]
        rows.sort(key=lambda row: (row["_value_date"], int(row["Billit ID"])), reverse=True)  # newest first, as banks do
        with connect(database_path) as db:
            _mark_known_fetched(db, account["id"], rows)
        earliest = (last - lag).isoformat()
        early = [row for row in rows if not row["_known"] and row["_value_date"] < earliest]
        new = [row for row in rows if not row["_known"] and row["_value_date"] >= earliest]
        for row in new:
            # What the last export doesn't have was booked after it.
            row["_booking_date"] = max(row["_value_date"], last.isoformat())
        label = account_label(account["bank"], account["kind"])
        checked.append({
            "account_label": label, "masked_iban": masked_iban(account["iban"]), "new_count": len(new),
            "left_out": len(early), "exported_until": last.isoformat(),
        })
        if not new:
            if not early:
                with connect(database_path) as db:
                    note_fetch(db, account["id"], today or date.today())
            continue
        for number, row in enumerate(new, start=1):
            row["_row_number"] = str(number)
        filename = f"Billit {(today or date.today()).isoformat()}"
        token = uuid.uuid4().hex
        staging[token] = {
            "parsed": ParsedExport(account["iban"], account["bank"], account["kind"], new, []),
            "iban": account["iban"], "rows": new, "filename": filename, "contents": None, "created_at": now,
            "fetched": rows,  # all of them, also the known ones: counting equal payments needs both
        }
        previews.append({
            "token": token,
            "filename": filename,
            "masked_iban": masked_iban(account["iban"]),
            "account_label": label,
            "account_type": account["account_type"],
            "account_type_required": False,
            "transaction_count": len(new),
            "duplicate_count": len(rows) - len(new) - len(early),
            "new_count": len(new),
            "unknown_columns": [],
            "preview": _preview_rows(new, rules),
            "sample_truncated": len(new) > PREVIEW_ROWS,
            "balances_deferred": False,
            "last_date": new[0]["_booking_date"],
            "fetched": True,
        })
    if not checked:
        raise ValueError("Billit has no recent transactions for the accounts in this app. Check the bank link in Billit.")
    return {"previews": previews, "accounts": checked}


def cancel_staged_import(token: str, staging: dict[str, Any]) -> None:
    staging.pop(token, None)


def _booking_span(rows: list[dict[str, str]]) -> tuple[str, str]:
    dates = [row["_booking_date"] for row in rows]
    return min(dates), max(dates)


def _replaced_transactions(
    db: sqlite3.Connection, account_id: int, rows: list[dict[str, str]], existing: set[str]
) -> dict[int, sqlite3.Row]:
    """For each of an export's new rows, by index, the stored transaction that it replaces: the row of a PDF
    statement, when a CSV has the same transaction with more details, or a fetched one."""
    pendings = pending_fingerprints(rows)
    from_pdf = _statement_pdf_rows(db, account_id, rows, existing)
    waiting: dict[tuple[str, int], list[sqlite3.Row]] = {}
    for stored in db.execute(
        f"""
        SELECT id, value_date, source_amount_cents, category_source, counterparty_iban, merchant, fingerprint FROM transactions
        WHERE account_id = ? AND {IS_FETCHED_SQL} ORDER BY id
        """,
        (account_id,),
    ):
        waiting.setdefault(_same_payment(stored["value_date"], stored["source_amount_cents"]), []).append(stored)
    new: dict[tuple[str, int], list[int]] = {}
    for index, (row, pending) in enumerate(zip(rows, pendings)):
        if index in from_pdf or row.get("_known"):
            continue
        payment = _same_payment(_row_value_date(row), int(row["_amount_cents"]))
        if payment in waiting and not _is_known(_row_fingerprint(row), pending, existing):
            new.setdefault(payment, []).append(index)
    return from_pdf | {
        indexes[i]: waiting[payment][j]
        for payment, indexes in new.items()
        for i, j in _pair_equal_payments([rows[index] for index in indexes], waiting[payment])
    }


def _from_statement_pdf(stored: sqlite3.Row) -> bool:
    return stored["fingerprint"].startswith(belfius_statements.FINGERPRINT_PREFIX)


def _take_over(
    db: sqlite3.Connection, stored: sqlite3.Row, account_type: str, import_id: int, row: dict[str, str],
    fingerprint: str, match: Any,
) -> None:
    """Turn a fetched or PDF statement's transaction into the export's row, which has the bank's booking date, balance
    and full texts.

    The transaction stays the same one, with its note, follow-up and bookings. Its category changes only when a rule
    decides it and it wasn't set by hand. A PDF statement's row also keeps its import, its place and the balance the
    bank printed: undoing the CSV leaves it there."""
    if not _from_statement_pdf(stored):
        db.execute(
            "UPDATE transactions SET import_id = ?, row_number = ?, booking_date = ?, balance_date = ?, balance_cents = ? "
            "WHERE id = ?",
            (
                import_id, int(row["_row_number"]), row["_booking_date"], row["_booking_date"],
                int(row["_balance_cents"]) if row["_balance_cents"] else None, stored["id"],
            ),
        )
    db.execute(
        """
        UPDATE transactions SET merchant = ?, description = ?, counterparty_iban = ?, reference = ?, source_json = ?, fingerprint = ?
        WHERE id = ?
        """,
        (
            row.get("Naam tegenpartij", ""), row.get("Vrije mededeling") or row.get("Omschrijving", ""),
            row.get("rekeningnummer tegenpartij", "").replace(" ", "").upper(), row.get("gestructureerde mededeling", ""),
            json.dumps({key: value for key, value in row.items() if not key.startswith("_")}, ensure_ascii=False),
            fingerprint, stored["id"],
        ),
    )
    if match and stored["category_source"] != "manual":
        db.execute(
            "UPDATE transactions SET category_id = ?, flow_type = ?, category_source = 'rule', category_rule_id = ? WHERE id = ?",
            (get_category_id(db, account_type, match.category_name), match.flow_type, match.id, stored["id"]),
        )


def commit_import(
    database_path: Path, token: str, account_type: str, staging: dict[str, Any]
) -> dict[str, Any]:
    """Store a staged import, mapping its account to the chosen type and skipping duplicates."""
    staged = staging.get(token)
    if staged is None or datetime.now().timestamp() - staged["created_at"] > STAGING_TTL_SECONDS:
        staging.pop(token, None)
        raise LookupError("Import preview expired; please select the file again")
    require_account_type(account_type)

    inserted = 0
    duplicates = 0
    taken_over = 0
    completed = 0  # of those, the rows that stay with their PDF statement's import
    fetched = bool(staged.get("fetched"))
    now = datetime.now().astimezone().isoformat()
    with connect(database_path) as db:
        parsed = staged["parsed"]
        account = _find_account(db, staged["iban"])
        if account is None:
            account_id = int(db.execute(
                "INSERT INTO accounts(iban, account_type, created_at, bank, kind) VALUES (?, ?, ?, ?, ?)",
                (staged["iban"], account_type, now, parsed.bank, parsed.kind),
            ).lastrowid)
        else:
            account_id = int(account["id"])
            if account["account_type"] != account_type:
                _remap_account(db, account_id, account_type)
        import_id = int(db.execute(
            """
            INSERT INTO imports(account_id, filename, imported_at, row_count, inserted_count, duplicate_count)
            VALUES (?, ?, ?, ?, 0, 0)
            """,
            (account_id, staged["filename"], now, len(staged["rows"])),
        ).lastrowid)
        statement_ids = store_statements(db, account_id, parsed.statements)
        rules = account_rules(db, account_type)
        known = _known_fingerprints(db, account)
        existing = set(known)
        if staged.get("chained") and staged["rows"]:
            # Chain again against what is stored now: files staged together may have been committed in any order.
            for row in staged["rows"]:
                row["_balance_cents"] = ""
            staged["rows"][0]["_chain_anchor"] = "1"
            fill_chained_balances(db, staged["rows"], account, known)
        if fetched:
            # Check again against what is stored now: an export may have been imported since the preview.
            _mark_known_fetched(db, account_id, staged["fetched"])
        _prepare_statement_pdf(db, account, staged["rows"])  # again, against what is stored now
        replaces = {} if fetched else _replaced_transactions(db, account_id, staged["rows"], existing)
        for index, (row, pending) in enumerate(zip(staged["rows"], pending_fingerprints(staged["rows"]))):
            fingerprint = _row_fingerprint(row)
            if row.get("_known") or _is_known(fingerprint, pending, existing):
                duplicates += 1
                continue
            existing.update(item for item in (fingerprint, pending) if item)
            cents = int(row["_amount_cents"])
            match = matching_rule(rules, row)
            if match:
                category_name, flow_type, source = match.category_name, match.flow_type, "rule"
            else:
                category_name, flow_type, source = UNCATEGORIZED, default_flow_type(cents), "default"
            if index in replaces:
                _take_over(db, replaces[index], account_type, import_id, row, fingerprint, match)
                taken_over += 1
                completed += _from_statement_pdf(replaces[index])
                continue
            try:
                db.execute(
                    """
                    INSERT INTO transactions(
                        account_id, import_id, row_number, booking_date, balance_date, value_date,
                        amount_cents, source_amount_cents, balance_cents, currency, merchant, description,
                        counterparty_iban, reference, category_id, flow_type, source_json, fingerprint,
                        statement_id, category_source, category_rule_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        account_id,
                        import_id,
                        int(row["_row_number"]),
                        row["_booking_date"],
                        row["_booking_date"],
                        _row_value_date(row),
                        cents,
                        cents,
                        int(row["_balance_cents"]) if row["_balance_cents"] else None,
                        row["Munt"],
                        row.get("Naam tegenpartij", ""),
                        row.get("Vrije mededeling") or row.get("Omschrijving", ""),
                        row.get("rekeningnummer tegenpartij", "").replace(" ", "").upper(),
                        row.get("gestructureerde mededeling", ""),
                        get_category_id(db, account_type, category_name),
                        flow_type,
                        json.dumps({key: value for key, value in row.items() if not key.startswith("_")}, ensure_ascii=False),
                        fingerprint,
                        statement_ids.get(row.get("_statement", "")),
                        source,
                        match.id if match else None,
                    ),
                )
                inserted += 1
            except sqlite3.IntegrityError as error:
                if "transactions.account_id, transactions.fingerprint" not in str(error):
                    raise
                duplicates += 1
        db.execute(
            "UPDATE imports SET inserted_count = ?, duplicate_count = ? WHERE id = ?",
            (inserted + taken_over - completed, duplicates + completed, import_id),
        )
        # An export is complete for its period, so a fetched transaction in it that found no row may be a double.
        # One valued shortly before its end may still be booked later.
        _, lag = _exported_until(db, account_id)
        first_day, last_day = _booking_span(staged["rows"])
        last_day = (date.fromisoformat(last_day) - lag).isoformat()
        unconfirmed = 0 if fetched else db.execute(
            f"SELECT COUNT(*) FROM transactions WHERE account_id = ? AND deleted_at IS NULL AND {IS_FETCHED_SQL} "
            "AND value_date >= ? AND value_date < ?",
            (account_id, first_day, last_day),
        ).fetchone()[0]
        _chain_fetched_balances(db, account_id)
        refresh_card_settlements(db)
    staging.pop(token, None)
    if account is not None and account["account_type"] != account_type:
        _move_source_folder(database_path, account, account_type)
    result: dict[str, Any] = {"imported": inserted, "duplicates_skipped": duplicates, "account_type": account_type}
    if taken_over:
        result["taken_over"] = taken_over
    if unconfirmed:
        result["unconfirmed"] = unconfirmed
    if fetched:
        return result
    # The import is already stored; a copy that cannot be saved is reported, never fatal.
    try:
        result["source_file"] = save_source_file(database_path, account_type, parsed, staged["contents"])
    except OSError as error:
        result["source_file_error"] = error.strerror or str(error)
    return result


def remove_transactions_before(database_path: Path, before: str) -> int:
    """Remove transactions booked before an ISO date from all reports and lists.

    Removed transactions are kept as hidden records, so re-importing the same export skips
    them as duplicates and card statements still count them toward the settlement they
    were paid with. Returns how many transactions were removed.
    """
    with connect(database_path) as db:
        removed = db.execute(
            "UPDATE transactions SET deleted_at = ? WHERE booking_date < ? AND deleted_at IS NULL",
            (datetime.now().astimezone().isoformat(), before),
        ).rowcount
        refresh_card_settlements(db)
    return removed
