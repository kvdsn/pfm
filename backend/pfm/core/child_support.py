"""Child support: what the owner pays each month, indexed to the Belgian health index.

Each base is indexed every 1, 3, 6 or 12 months, counted from its start month, and the amount stays
the same in between. At an indexation the amount is the base amount times the health index of the
month before (the latest published when the payment is made) over the base's reference index,
rounded to the cent. Extras (a price times a count, such as lessons) come on top and are never
indexed. Statbel's figures are downloaded only
when the owner clicks for them; nothing of the owner's is sent along, and a figure can always be
typed in by hand instead.
"""

import io
import re
import sqlite3
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Optional, Union

from .database import connect, format_money, parse_money
from .forecast_settings import load_settings
from .recurring import _load_groups, follows

# Statbel's open-data file "CPI All base years" (consumer price index and health index): a ZIP
# holding one pipe-delimited text file, one row per month and base year. See statbel.fgov.be,
# open data, "Consumer price index and health index".
STATBEL_URL = (
    "https://statbel.fgov.be/sites/default/files/files/opendata/"
    "Consumptieprijsindex%20en%20gezondheidsindex/CPI%20All%20base%20years.zip"
)
DOWNLOAD_TIMEOUT = 15  # seconds
USER_AGENT = "Mozilla/5.0 (personal finance manager; health index update)"
BASE_YEAR = "2013"  # the health index figures used are base 2013 = 100
MISSING = "."  # Statbel marks a figure that isn't there with a dot
MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
INDEX_INTERVALS = (1, 3, 6, 12)  # months between indexations a base can have
ACTUAL_FLAG_CENTS = 100  # a difference of a euro or more between paid and expected is flagged


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --- Months --------------------------------------------------------------------------------

def month_number(month: str) -> int:
    """A 'YYYY-MM' month as a plain count: year * 12 + month - 1."""
    year, _, rest = month.partition("-")
    return int(year) * 12 + int(rest) - 1


def month_key(number: int) -> str:
    return f"{number // 12}-{number % 12 + 1:02d}"


def previous_month(month: str) -> str:
    return month_key(month_number(month) - 1)


def _require_month(month: Optional[str], label: str) -> str:
    if month is None or not MONTH_PATTERN.match(month):
        raise ValueError(f"{label} must use YYYY-MM format")
    return month


# --- The health index ----------------------------------------------------------------------

def parse_health_index(text: str) -> dict[str, float]:
    """The health index figures (base 2013 = 100) from Statbel's pipe-delimited text, as {month: value}.

    Raises ValueError when the file no longer looks like Statbel's format or holds no figures.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("Statbel's file is empty; type the health index in by hand instead.")
    header = [name.strip() for name in lines[0].lstrip("\ufeff").split("|")]
    columns = {name: index for index, name in enumerate(header)}
    needed = ("NM_YR", "NM_MTH", "MS_HLTH_IDX", "NM_BASE_YR")
    if not all(name in columns for name in needed):
        raise ValueError(
            "Statbel's file no longer has the expected columns; type the health index in by hand instead."
        )
    figures: dict[str, float] = {}
    for line in lines[1:]:
        parts = line.split("|")
        if len(parts) <= max(columns[name] for name in needed):
            continue
        if parts[columns["NM_BASE_YR"]].strip() != BASE_YEAR:
            continue
        raw = parts[columns["MS_HLTH_IDX"]].strip()
        if raw in ("", MISSING):
            continue
        try:
            year, month = int(parts[columns["NM_YR"]]), int(parts[columns["NM_MTH"]])
            value = float(raw)
        except ValueError as error:
            raise ValueError(
                "Statbel's file holds an unreadable health index figure; type it in by hand instead."
            ) from error
        figures[f"{year}-{month:02d}"] = value
    if not figures:
        raise ValueError(
            "Statbel's file held no health index figures (base 2013 = 100); type the month's figure in by hand instead."
        )
    return figures


def _download(url: str) -> bytes:
    """Statbel's open-data file, downloaded with a timeout; only this function touches the network."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
        return response.read()


def _statbel_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [name for name in archive.namelist() if name.lower().endswith(".txt")]
            if not names:
                raise ValueError("Statbel's download held no text file; type the health index in by hand instead.")
            return archive.read(names[0]).decode("utf-8-sig")
    except ValueError:
        raise
    except (zipfile.BadZipFile, UnicodeDecodeError, KeyError, RuntimeError) as error:
        raise ValueError(
            f"Statbel's download could not be read ({error}); type the health index in by hand instead."
        ) from error


def refresh_health_index(database_path: Path, url: str = STATBEL_URL) -> dict[str, Any]:
    """Download Statbel's health index figures and save them, replacing manual figures for the same month.

    Returns how many months were added or changed and the latest month. Everything is parsed before
    anything is written, and the write is one transaction, so a failure never leaves a partial update.
    """
    try:
        figures = parse_health_index(_statbel_text(_download(url)))
    except ValueError:
        raise
    except (urllib.error.URLError, OSError) as error:
        reason = getattr(error, "reason", error)
        raise ValueError(
            f"Downloading the health index from Statbel failed ({reason}); type the figure in by hand instead."
        ) from error
    latest = max(figures)
    stamp = _now()
    with connect(database_path) as db:
        added = changed = 0
        for month, value in sorted(figures.items()):
            row = db.execute("SELECT value FROM health_index WHERE month = ?", (month,)).fetchone()
            if row is None:
                added += 1
            elif abs(float(row["value"]) - value) > 1e-9:
                changed += 1
            db.execute(
                """
                INSERT INTO health_index(month, value, source, updated_at) VALUES (?, ?, 'statbel', ?)
                ON CONFLICT(month) DO UPDATE SET value = excluded.value, source = 'statbel',
                    updated_at = excluded.updated_at
                """,
                (month, value, stamp),
            )
    return {
        "added": added, "changed": changed,
        "latest_month": latest, "latest_value": figures[latest],
    }


def _parse_index_value(value: Union[str, int, float]) -> float:
    try:
        figure = float(str(value).strip().replace(",", "."))
    except ValueError as error:
        raise ValueError(f"Invalid health index: {value}") from error
    if figure <= 0:
        raise ValueError("The health index must be above zero")
    return figure


def set_health_index(database_path: Path, month: str, value: Union[str, int, float]) -> dict[str, Any]:
    """Save one month's health index figure typed in by hand, replacing whatever was there."""
    _require_month(month, "Month")
    figure = _parse_index_value(value)
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO health_index(month, value, source, updated_at) VALUES (?, ?, 'manual', ?)
            ON CONFLICT(month) DO UPDATE SET value = excluded.value, source = 'manual',
                updated_at = excluded.updated_at
            """,
            (month, figure, _now()),
        )
        row = db.execute("SELECT * FROM health_index WHERE month = ?", (month,)).fetchone()
        return _index_row(row)


def _index_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "month": row["month"], "value": float(row["value"]),
        "source": row["source"], "updated_at": row["updated_at"],
    }


def list_health_index(database_path: Path) -> list[dict[str, Any]]:
    """Every known health index figure, newest month first."""
    with connect(database_path) as db:
        return [_index_row(row) for row in db.execute("SELECT * FROM health_index ORDER BY month DESC")]


def _index_values(db: sqlite3.Connection) -> dict[str, float]:
    return {row["month"]: float(row["value"]) for row in db.execute("SELECT month, value FROM health_index")}


def _trend(values: dict[str, float]) -> Optional[float]:
    """The yearly growth of the health index: the latest figure over the one 12 months earlier, minus 1."""
    if not values:
        return None
    latest = max(values)
    earlier = month_key(month_number(latest) - 12)
    if earlier not in values or values[earlier] <= 0:
        return None
    return values[latest] / values[earlier] - 1


def _estimated(values: dict[str, float], trend: Optional[float], month: str) -> Optional[float]:
    """The estimate for a month whose figure isn't published: the last known figure grown by the trend.

    Rounded to two decimals, like Statbel's own figures. A month at or before the latest known one is
    never estimated: its figure is simply missing.
    """
    if not values:
        return None
    latest = max(values)
    ahead = month_number(month) - month_number(latest)
    if ahead <= 0:
        return None
    return round(values[latest] * (1 + (trend or 0)) ** (ahead / 12), 2)


def _index_for(values: dict[str, float], trend: Optional[float], month: str) -> tuple[Optional[float], bool]:
    """The index figure for a month and whether it is an estimate; None when no figure and no estimate."""
    if month in values:
        return values[month], False
    estimate = _estimated(values, trend, month)
    return estimate, estimate is not None


def _indexed_cents(base_cents: int, index: float, reference: float) -> int:
    """The base amount times the index over the reference index, rounded to the cent."""
    return int(
        (Decimal(base_cents) * Decimal(str(index)) / Decimal(str(reference))).quantize(
            Decimal(1), rounding=ROUND_HALF_UP
        )
    )


# --- Payees and bases ----------------------------------------------------------------------

def _payee_row(db: sqlite3.Connection, payee_id: int) -> sqlite3.Row:
    row = db.execute("SELECT * FROM child_support_payees WHERE id = ?", (payee_id,)).fetchone()
    if row is None:
        raise LookupError("Payee not found")
    return row


def _linked_item(db: sqlite3.Connection, recurring_item_id: Optional[int]) -> Optional[sqlite3.Row]:
    """The linked recurring item; None clears the link. Only a confirmed Personal item can be linked."""
    if recurring_item_id is None:
        return None
    row = db.execute(
        "SELECT id, account_type, status, merchant, kind, cadence FROM recurring_items WHERE id = ?",
        (recurring_item_id,),
    ).fetchone()
    if row is None:
        raise LookupError("Recurring item not found")
    if row["account_type"] != "personal":
        raise ValueError("Link a recurring payment of Personal")
    if row["status"] != "confirmed":
        raise ValueError("Link a confirmed recurring payment")
    return row


def _payee_dict(db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    linked = None
    if row["recurring_item_id"] is not None:
        item = db.execute(
            "SELECT id, merchant, kind, cadence FROM recurring_items WHERE id = ?",
            (row["recurring_item_id"],),
        ).fetchone()
        if item is not None:
            linked = {
                "id": item["id"], "merchant": item["merchant"],
                "kind": item["kind"], "cadence": item["cadence"],
            }
    return {
        "id": row["id"], "label": row["label"],
        "recurring_item_id": row["recurring_item_id"], "linked": linked,
    }


def add_payee(database_path: Path, label: str, recurring_item_id: Optional[int] = None) -> dict[str, Any]:
    """Add a payee the owner pays child support to, optionally linked to a Personal recurring payment."""
    name = " ".join((label or "").split())
    if not name:
        raise ValueError("Enter a label for the payee")
    if len(name) > 80:
        raise ValueError("The label is too long (at most 80 characters)")
    with connect(database_path) as db:
        _linked_item(db, recurring_item_id)
        stamp = _now()
        cursor = db.execute(
            "INSERT INTO child_support_payees(label, recurring_item_id, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (name, recurring_item_id, stamp, stamp),
        )
        return _payee_dict(db, _payee_row(db, int(cursor.lastrowid)))


def update_payee(database_path: Path, payee_id: int, changes: dict[str, Any]) -> dict[str, Any]:
    """Change a payee's label and/or linked recurring item; a null recurring_item_id clears the link."""
    with connect(database_path) as db:
        row = _payee_row(db, payee_id)
        values: dict[str, Any] = {}
        if "label" in changes and changes["label"] is not None:
            name = " ".join(changes["label"].split())
            if not name:
                raise ValueError("Enter a label for the payee")
            if len(name) > 80:
                raise ValueError("The label is too long (at most 80 characters)")
            values["label"] = name
        if "recurring_item_id" in changes:
            _linked_item(db, changes["recurring_item_id"])
            values["recurring_item_id"] = changes["recurring_item_id"]
        if values:
            values["updated_at"] = _now()
            db.execute(
                f"UPDATE child_support_payees SET {', '.join(f'{name} = ?' for name in values)} WHERE id = ?",
                (*values.values(), payee_id),
            )
        return _payee_dict(db, _payee_row(db, payee_id))


def delete_payee(database_path: Path, payee_id: int) -> None:
    """Remove a payee and, with it, its bases."""
    with connect(database_path) as db:
        _payee_row(db, payee_id)
        db.execute("DELETE FROM child_support_payees WHERE id = ?", (payee_id,))


def _positive_cents(amount: Union[str, int, float]) -> int:
    cents = parse_money(str(amount))
    if cents <= 0:
        raise ValueError("The base amount must be above zero")
    return cents


def _base_dict(row: sqlite3.Row, labels: dict[int, str]) -> dict[str, Any]:
    return {
        "id": row["id"], "payee_id": row["payee_id"], "label": labels.get(row["payee_id"], ""),
        "start_month": row["start_month"], "amount": format_money(row["amount_cents"]),
        "reference_month": row["reference_month"], "index_every": row["index_every"], "note": row["note"],
    }


def _payees_and_bases(
    db: sqlite3.Connection,
) -> tuple[list[dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    """The payees as stored and, per payee, its bases oldest first."""
    payees = [dict(row) for row in db.execute("SELECT * FROM child_support_payees ORDER BY id")]
    bases: dict[int, list[dict[str, Any]]] = {}
    for row in db.execute("SELECT * FROM child_support_bases ORDER BY payee_id, start_month"):
        bases.setdefault(row["payee_id"], []).append(dict(row))
    return payees, bases


def add_base(
    database_path: Path, start_month: str, amounts: dict[int, Union[str, int, float]],
    reference_month: Optional[str] = None, note: str = "", index_every: int = 1,
) -> list[dict[str, Any]]:
    """Set a new base for several payees in one call: the same start month, an amount per payee.

    The reference index month defaults to the month before the start month. Earlier bases stay as
    history: the latest base whose start month has begun applies. `index_every` is the number of months
    between indexations, counted from the start month.
    """
    if index_every not in INDEX_INTERVALS:
        raise ValueError("Index the base every 1, 3, 6 or 12 months")
    _require_month(start_month, "Start month")
    reference = _require_month(reference_month, "Reference month") if reference_month else previous_month(start_month)
    if not amounts:
        raise ValueError("Send an amount for at least one payee")
    with connect(database_path) as db:
        parsed: list[tuple[sqlite3.Row, int]] = []
        for payee_id, amount in amounts.items():
            row = _payee_row(db, payee_id)
            if db.execute(
                "SELECT 1 FROM child_support_bases WHERE payee_id = ? AND start_month = ?",
                (payee_id, start_month),
            ).fetchone():
                raise ValueError(f"{row['label']} already has a base starting {start_month}")
            parsed.append((row, _positive_cents(amount)))
        stamp = _now()
        created: list[sqlite3.Row] = []
        for row, cents in parsed:
            cursor = db.execute(
                """
                INSERT INTO child_support_bases(
                    payee_id, start_month, amount_cents, reference_month, index_every, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (row["id"], start_month, cents, reference, index_every, note or "", stamp),
            )
            created.append(db.execute("SELECT * FROM child_support_bases WHERE id = ?", (cursor.lastrowid,)).fetchone())
        labels = {payee["id"]: payee["label"] for payee in _payees_and_bases(db)[0]}
        return [_base_dict(row, labels) for row in created]


# --- Extras --------------------------------------------------------------------------------

def _check_count(count: int) -> int:
    if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= 31:
        raise ValueError("The number of times must be a whole number from 0 to 31")
    return count


def _extra_row(db: sqlite3.Connection, extra_id: int) -> sqlite3.Row:
    row = db.execute("SELECT * FROM child_support_extras WHERE id = ?", (extra_id,)).fetchone()
    if row is None:
        raise LookupError("Extra not found")
    return row


def _extra_dict(row: Union[sqlite3.Row, dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": row["id"], "payee_id": row["payee_id"], "label": row["label"], "price": format_money(row["price_cents"]),
        "default_count": row["default_count"], "start_month": row["start_month"], "end_month": row["end_month"],
    }


def _extras(db: sqlite3.Connection) -> dict[int, list[dict[str, Any]]]:
    """Per payee, its extras in the order they were added, each with its months' own `counts`."""
    counts: dict[int, dict[str, int]] = {}
    for row in db.execute("SELECT extra_id, month, count FROM child_support_extra_counts"):
        counts.setdefault(row["extra_id"], {})[row["month"]] = row["count"]
    extras: dict[int, list[dict[str, Any]]] = {}
    for row in db.execute("SELECT * FROM child_support_extras ORDER BY id"):
        extras.setdefault(row["payee_id"], []).append({**dict(row), "counts": counts.get(row["id"], {})})
    return extras


def _month_extras(extras: list[dict[str, Any]], month: str) -> list[dict[str, Any]]:
    """What a payee's extras come to in a month: the month's own count, or else the default."""
    found = []
    for extra in extras:
        if month < extra["start_month"] or (extra["end_month"] is not None and month > extra["end_month"]):
            continue
        count = extra["counts"].get(month, extra["default_count"])
        found.append({
            "extra_id": extra["id"], "count": count, "own": month in extra["counts"],
            "amount": count * extra["price_cents"],
        })
    return found


def add_extra(
    database_path: Path, payee_id: int, label: str, price: Union[str, int, float], default_count: int, start_month: str,
) -> dict[str, Any]:
    """Add something paid on top of a payee's indexed amount: a price, and how many times a month by default."""
    name = " ".join((label or "").split())
    if not name:
        raise ValueError("Enter a name for the extra")
    if len(name) > 80:
        raise ValueError("The name is too long (at most 80 characters)")
    _require_month(start_month, "Start month")
    _check_count(default_count)
    cents = parse_money(str(price))
    if cents <= 0:
        raise ValueError("The price must be above zero")
    with connect(database_path) as db:
        _payee_row(db, payee_id)
        cursor = db.execute(
            """
            INSERT INTO child_support_extras(payee_id, label, price_cents, default_count, start_month, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (payee_id, name, cents, default_count, start_month, _now()),
        )
        return _extra_dict(_extra_row(db, int(cursor.lastrowid)))


def end_extra(database_path: Path, extra_id: int, end_month: Optional[str]) -> dict[str, Any]:
    """Set an extra's last month, or clear it with None. Earlier months keep their amounts."""
    with connect(database_path) as db:
        row = _extra_row(db, extra_id)
        if end_month is not None and _require_month(end_month, "Last month") < row["start_month"]:
            raise ValueError("The last month cannot be before the start month")
        db.execute("UPDATE child_support_extras SET end_month = ? WHERE id = ?", (end_month, extra_id))
        return _extra_dict(_extra_row(db, extra_id))


def set_extra_count(database_path: Path, extra_id: int, month: str, count: Optional[int]) -> None:
    """Set how many times an extra counts in one month; None goes back to the default."""
    _require_month(month, "Month")
    with connect(database_path) as db:
        _extra_row(db, extra_id)
        if count is None:
            db.execute("DELETE FROM child_support_extra_counts WHERE extra_id = ? AND month = ?", (extra_id, month))
            return
        db.execute(
            """
            INSERT INTO child_support_extra_counts(extra_id, month, count) VALUES (?, ?, ?)
            ON CONFLICT(extra_id, month) DO UPDATE SET count = excluded.count
            """,
            (extra_id, month, _check_count(count)),
        )


def delete_extra(database_path: Path, extra_id: int) -> None:
    with connect(database_path) as db:
        _extra_row(db, extra_id)
        db.execute("DELETE FROM child_support_extras WHERE id = ?", (extra_id,))


def delete_base(database_path: Path, base_id: int) -> None:
    with connect(database_path) as db:
        if db.execute("SELECT 1 FROM child_support_bases WHERE id = ?", (base_id,)).fetchone() is None:
            raise LookupError("Base not found")
        db.execute("DELETE FROM child_support_bases WHERE id = ?", (base_id,))


def list_payees(database_path: Path) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        return [_payee_dict(db, row) for row in db.execute("SELECT * FROM child_support_payees ORDER BY id")]


# --- The monthly amounts ------------------------------------------------------------------

def _base_in_force(bases: list[dict[str, Any]], number: int) -> Optional[dict[str, Any]]:
    """The latest base whose start month has begun by month `number`."""
    in_force = [base for base in bases if month_number(base["start_month"]) <= number]
    return in_force[-1] if in_force else None


def _index_month(base: dict[str, Any], number: int) -> str:
    """The month whose index applies to month `number`: the one before the base's latest indexation."""
    since_indexation = (number - month_number(base["start_month"])) % base["index_every"]
    return month_key(number - since_indexation - 1)


def _payee_month(payee: dict[str, Any], bases: dict[int, list[dict[str, Any]]], number: int,
                 values: dict[str, float], trend: Optional[float], extras: list[dict[str, Any]]) -> dict[str, Any]:
    """One payee's row of a schedule month: the base in force, and the indexed amount plus extras in cents."""
    row: dict[str, Any] = {
        "payee_id": payee["id"], "amount": None, "base_id": None, "index_month": None,
        "indexed": None, "extras": [],
        "state": "no_base", "missing_month": None,
    }
    base = _base_in_force(bases.get(payee["id"], []), number)
    if base is None:
        return row
    row["base_id"], row["index_month"] = base["id"], _index_month(base, number)
    figure, _ = _index_for(values, trend, row["index_month"])
    if figure is None:
        row["state"], row["missing_month"] = "index_missing", row["index_month"]
        return row
    reference = base["reference_month"]
    if reference not in values:
        row["state"], row["missing_month"] = "reference_missing", reference
        return row
    row["indexed"], row["state"] = _indexed_cents(base["amount_cents"], figure, values[reference]), "ok"
    row["extras"] = _month_extras(extras, month_key(number))
    row["amount"] = row["indexed"] + sum(extra["amount"] for extra in row["extras"])
    return row


def monthly_schedule(db: sqlite3.Connection, start: str, end: str) -> tuple[list[dict[str, Any]], Optional[float], str]:
    """The months from `start` to `end`: the health index used and, per payee, the base in force and
    the amount in cents. A month's own index is the one its payees share, or the month before's when they
    differ or none has a base. Returns the rows, the trend used for estimates and 'index_missing' when no
    index figure is known at all."""
    payees, bases = _payees_and_bases(db)
    values = _index_values(db)
    trend = _trend(values)
    extras = _extras(db)
    months: list[dict[str, Any]] = []
    for number in range(month_number(start), month_number(end) + 1):
        rows = [_payee_month(payee, bases, number, values, trend, extras.get(payee["id"], [])) for payee in payees]
        used = {row["index_month"] for row in rows if row["index_month"] is not None}
        index_month = used.pop() if len(used) == 1 else month_key(number - 1)
        figure, estimated = _index_for(values, trend, index_month)
        amounts = [row["amount"] for row in rows if row["amount"] is not None]
        months.append({
            "month": month_key(number), "index_month": index_month, "index": figure,
            "estimated": estimated, "rows": rows,
            "total": sum(amounts) if amounts else None,
        })
    return months, trend, ("index_missing" if not values else "ok")


def _actuals(
    db: sqlite3.Connection, payees: list[dict[str, Any]], months: list[dict[str, Any]], today: date
) -> dict[str, dict[int, dict[str, Any]]]:
    """Per month and payee with a linked recurring item, what its transactions actually paid.

    A payee's payments are the live, counted transactions of its linked recurring item's group, from
    the item's start date on: the same matching the recurring view uses. Nothing paid, or a difference
    of a euro or more from the expected amount, is flagged.
    """
    linked = [payee for payee in payees if payee["recurring_item_id"] is not None]
    items: dict[int, sqlite3.Row] = {}
    if linked:
        ids = [payee["recurring_item_id"] for payee in linked]
        marks = ", ".join("?" for _ in ids)
        items = {
            row["id"]: row
            for row in db.execute(
                f"SELECT id, merchant_key, kind, start_date, match_text FROM recurring_items WHERE id IN ({marks})",
                ids,
            )
        }
    groups = _load_groups(db, "personal")[0] if linked else {}
    paid: dict[int, dict[str, int]] = {}
    for payee in linked:
        item = items.get(payee["recurring_item_id"])
        if item is None:
            continue
        sums: dict[str, int] = {}
        for transaction in groups.get((item["merchant_key"], item["kind"]), []):
            if not follows(item, transaction):
                continue
            key = transaction["date"].strftime("%Y-%m")
            sums[key] = sums.get(key, 0) + transaction["cents"]
        paid[payee["id"]] = sums
    current = today.strftime("%Y-%m")
    result: dict[str, dict[int, dict[str, Any]]] = {}
    for month in months:
        if month_number(month["month"]) >= month_number(current):
            continue
        rows: dict[int, dict[str, Any]] = {}
        for payee in linked:
            expected = next(
                (row["amount"] for row in month["rows"]
                 if row["payee_id"] == payee["id"] and row["amount"] is not None),
                None,
            )
            if expected is None:
                continue
            actual = -paid.get(payee["id"], {}).get(month["month"], 0)
            difference = actual - expected
            rows[payee["id"]] = {
                "payee_id": payee["id"], "expected": expected, "actual": actual,
                "difference": difference,
                "flag": "unpaid" if actual == 0 else ("differs" if abs(difference) >= ACTUAL_FLAG_CENTS else None),
            }
        if rows:
            result[month["month"]] = rows
    return result


def child_support(
    database_path: Path, start: Optional[str] = None, end: Optional[str] = None, today: Optional[date] = None
) -> dict[str, Any]:
    """The payees, their bases and the monthly indexed amounts with actuals, plus the latest health
    index and the trend used for estimates.

    The range defaults to the first base's start month (or 12 months back) through December of the
    forecast's end year.
    """
    today = today or date.today()
    with connect(database_path) as db:
        payees, bases = _payees_and_bases(db)
        if start is None:
            first = min(
                (base["start_month"] for rows in bases.values() for base in rows), default=None
            )
            start = first or month_key(month_number(today.strftime("%Y-%m")) - 12)
        if end is None:
            end = f"{load_settings(db)['forecast_end_year'] or today.year + 1}-12"
        _require_month(start, "Start")
        _require_month(end, "End")
        if month_number(end) < month_number(start):
            raise ValueError("The end month cannot be before the start month")
        months, trend, state = monthly_schedule(db, start, end)
        actuals = _actuals(db, payees, months, today)
        values = _index_values(db)
        latest_month = max(values) if values else None
        labels = {payee["id"]: payee["label"] for payee in payees}
        for month in months:
            found = actuals.get(month["month"])
            month["actual"] = (
                [{**row, "expected": format_money(row["expected"]), "actual": format_money(row["actual"]),
                  "difference": format_money(row["difference"])} for row in found.values()]
                if found else None
            )
        return {
            "payees": [_payee_dict(db, payee) for payee in db.execute(
                "SELECT * FROM child_support_payees ORDER BY id"
            )],
            "bases": [
                _base_dict(base, labels)
                for rows in bases.values() for base in sorted(rows, key=lambda b: (b["start_month"], b["id"]))
            ],
            "extras": [_extra_dict(extra) for rows in _extras(db).values() for extra in rows],
            "start": start, "end": end,
            "latest_index_month": latest_month,
            "latest_index_value": values[latest_month] if latest_month else None,
            "trend": trend, "index_state": state,
            "months": months,
        }


# --- The forecast -------------------------------------------------------------------------

def forecast_amounts(db: sqlite3.Connection, last_month: str) -> dict[int, dict[str, Any]]:
    """Per linked recurring item, the indexed amounts plus extras the forecast should use.

    Each entry holds the payee's first base month and the cents (negative: an expense) for every month
    from there to `last_month` that can be computed. A month that can't be computed (a missing index
    or reference figure) is left out, so the forecast falls back to the item's own amount schedule; a
    payee without a base changes nothing. Several payees may share one item; their amounts add up.
    """
    payees, bases = _payees_and_bases(db)
    if not payees:
        return {}
    values = _index_values(db)
    trend = _trend(values)
    extras = _extras(db)
    result: dict[int, dict[str, Any]] = {}
    for payee in payees:
        rows = bases.get(payee["id"], [])
        if payee["recurring_item_id"] is None or not rows:
            continue
        first = min(month_number(base["start_month"]) for base in rows)
        entry = result.setdefault(payee["recurring_item_id"], {"start": first, "amounts": {}})
        entry["start"] = min(entry["start"], first)
        for number in range(first, month_number(last_month) + 1):
            row = _payee_month(payee, bases, number, values, trend, extras.get(payee["id"], []))
            if row["amount"] is None:
                continue
            entry["amounts"][number] = entry["amounts"].get(number, 0) - row["amount"]
    return result
