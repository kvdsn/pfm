"""Whether an account's transactions of last month are all in, for the accounts page.

Nothing tells this for certain, so it follows from what was imported when: an export or a fetch made on a day holds
everything before that day, and a PDF statement everything up to its closing date."""

import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Optional

from . import belfius_statements, billit

# A card statement arrives some days after it closes.
STATEMENT_DAYS = 5


def note_fetch(db: sqlite3.Connection, account_id: int, day: date) -> None:
    """Remember that Billit had nothing new, which leaves no import behind."""
    db.execute(
        "INSERT INTO account_fetches(account_id, fetched_on) VALUES (?, ?) "
        "ON CONFLICT(account_id) DO UPDATE SET fetched_on = excluded.fetched_on",
        (account_id, day.isoformat()),
    )


def _next_closing(closed: date) -> date:
    year, month = closed.year + closed.month // 12, closed.month % 12 + 1
    for day in range(closed.day, 27, -1):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    return date(year, month, min(closed.day, 28))


def _covered(db: sqlite3.Connection) -> dict[int, date]:
    """Per account, the last day that its exports, fetches and account statements cover."""
    covered: dict[int, date] = {}

    def cover(account_id: int, day: date) -> None:
        covered[account_id] = max(covered.get(account_id, day), day)

    newest: dict[int, str] = {}
    spans: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for row in db.execute(
        """
        SELECT i.account_id, i.filename, i.imported_at, i.inserted_count, MAX(t.booking_date) AS last
        FROM imports i LEFT JOIN transactions t ON t.import_id = i.id GROUP BY i.id
        """
    ):
        spans[row["account_id"]].append(row)
        newest[row["account_id"]] = max(newest.get(row["account_id"], ""), row["last"] or "")
    for account_id, rows in spans.items():
        for row in rows:
            if row["last"]:
                cover(account_id, date.fromisoformat(row["last"]))
            if row["filename"].lower().endswith(".pdf"):
                continue
            # An export that brought only older transactions than are known was of an earlier period.
            if not row["inserted_count"] or not row["last"] or row["last"] >= newest[account_id]:
                cover(account_id, date.fromisoformat(row["imported_at"][:10]) - timedelta(days=1))
    prefix = belfius_statements.FINGERPRINT_PREFIX
    for row in db.execute(
        "SELECT account_id, MAX(substr(fingerprint, ?, 10)) AS closed FROM transactions WHERE fingerprint LIKE ? GROUP BY account_id",
        (len(prefix) + 1, f"{prefix}%"),
    ):
        cover(row["account_id"], date.fromisoformat(row["closed"]))
    for row in db.execute("SELECT account_id, fetched_on FROM account_fetches"):
        cover(row["account_id"], date.fromisoformat(row["fetched_on"]) - timedelta(days=1))
    return covered


def _unmatched_settlement(db: sqlite3.Connection, account: sqlite3.Row, after: str) -> bool:
    """Whether a Belfius bank account paid a card statement that isn't imported."""
    return db.execute(
        f"""
        SELECT 1 FROM transactions t JOIN accounts a ON a.id = t.account_id
        WHERE a.kind = 'bank' AND a.bank = ? AND a.account_type = ? AND t.deleted_at IS NULL
          AND t.replaced_by_statement_id IS NULL AND t.booking_date > ?
          AND (upper(t.description) LIKE '%AFREKENING NUMMER%'
               OR t.fingerprint LIKE '{billit.FINGERPRINT_PREFIX}%' AND upper(t.source_json) LIKE '%AFREKENING NUMMER%')
        """,
        (account["bank"], account["account_type"], after),
    ).fetchone() is not None


def import_statuses(db: sqlite3.Connection, today: Optional[date] = None) -> dict[int, dict[str, Any]]:
    """Per account: `ok`, the month it is about, until when it is `covered`, and the `reason` as a code.

    `complete`: last month is in. `export`: a newer export is due. For Belfius cards: `statement` (the last statement
    is in, `next` is when the following one closes), `no_statement` (no newer one was paid), `unpaid` (one was paid
    but isn't imported) or `statement_due` (a newer one may exist)."""
    today = today or date.today()
    month_end = today.replace(day=1) - timedelta(days=1)
    accounts = db.execute("SELECT id, bank, kind, account_type FROM accounts").fetchall()
    covered = _covered(db)
    result: dict[int, dict[str, Any]] = {}

    def status(ok: bool, reason: str, until: Optional[date], following: Optional[date] = None) -> dict[str, Any]:
        return {
            "ok": ok, "reason": reason, "month": month_end.isoformat()[:7],
            "covered": until.isoformat() if until else None, "next": following.isoformat() if following else None,
        }

    for account in accounts:
        if account["kind"] == "card" and account["bank"] == "Belfius":
            continue
        until = covered.get(account["id"])
        ok = until is not None and until >= month_end
        result[account["id"]] = status(ok, "complete" if ok else "export", until)
    for account in accounts:
        if account["id"] in result:
            continue
        last = db.execute(
            "SELECT statement_key, debit_date FROM card_statements WHERE account_id = ? ORDER BY statement_key DESC LIMIT 1",
            (account["id"],),
        ).fetchone()
        if last is None:
            result[account["id"]] = status(False, "statement_due", None)
            continue
        closed = date.fromisoformat(last["statement_key"])
        following = _next_closing(closed)
        payers = [a["id"] for a in accounts if a["kind"] == "bank" and a["bank"] == "Belfius" and a["account_type"] == account["account_type"]]
        if _unmatched_settlement(db, account, last["debit_date"]):
            result[account["id"]] = status(False, "unpaid", closed)
        elif today <= following + timedelta(days=STATEMENT_DAYS):
            result[account["id"]] = status(True, "statement", closed, following)
        elif payers and all(result[payer]["ok"] for payer in payers):
            result[account["id"]] = status(True, "no_statement", closed)
        else:
            result[account["id"]] = status(False, "statement_due", closed)
    return result
