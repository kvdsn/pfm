"""Forecast inputs: settings, salary schedules, day rates and days off, and the Belgian working calendar."""

import calendar
import json
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional, Union

from .database import ACCOUNT_TYPES, connect, format_money
from .recurring import _parse_date, _signed_cents
from .transactions import parse_amount_cents

DEFAULTS: dict[str, Any] = {
    "personal_min_balance": 200000,
    "business_buffer": 200000,
    # Each payment so far arrived at the end of the month after the month of work.
    "payment_delay_months": 1,
    "vat_rate": 21,
    "vat_delay_months": 1,
    "vat_day": 15,
    "baseline_months": 6,
    "baseline_weighted": False,
    "one_off_factor": 3,
    # The share of the salary Personal receives after withholding tax and contributions; 0 derives it from history.
    "salary_net_percent": 0,
    "salary_paid_next_month": False,
    # Days after a reimbursement claim arises that Business is expected to repay it.
    "reimbursement_delay_days": 30,
    # Corporate tax rules (to confirm with the accountant); money in cents, rates in percent.
    "tax_reduced_threshold": 5100000,
    "tax_reduced_rate": 20,
    "tax_reduced_band": 10000000,
    "tax_standard_rate": 25,
    "tax_base_rate": 3,
    "tax_surcharge_applies": True,
    "tax_profit_excluded": [],
    # The tax profit as the accountant books it (each rule is off until filled in):
    # {business category id: percent of the VAT on its costs the company recovers}.
    "tax_vat_recovered": {},
    # {year: cents}; a year without a value takes the latest earlier year's.
    "tax_depreciation": {},
    "tax_loan_interest": {},
    "tax_benefits_in_kind": {},
    "tax_disallowed": {},
    # The director's gross remuneration from the payroll, for the reduced-rate check; a year without one uses the
    # cash paid through the payroll (which includes expense allowances).
    "tax_gross_remuneration": {},
    # Consulting income in the year of its month of work, director remuneration in the month it pays for.
    "tax_by_month_earned": False,
    # The director loan: Entity transfers to Personal from this date on, with simple interest at this rate.
    "loan_start": "2026-01-01",
    "loan_interest_rate": 3.5,
    # Plan each year's interest on 31 December from the forecast, instead of as planned items.
    "loan_interest_auto": False,
    # The last forecast year; 0 means next year. Otherwise next year to the current year + 9.
    "forecast_end_year": 0,
    # Business's year-end target in months of costs: [{"year", "months"}], each in force until the next.
    "buffer_months": [],
    # A fixed cost of one month for the target; 0 derives it from the forecast.
    "buffer_month_cost": 0,
    # The share of a dividend that is withheld, in percent.
    "dividend_withholding_rate": 25,
    # The liquidation reserves already formed: [{"label", "amount" (cents), "payable" (date), "rate" (percent)}].
    "liquidation_reserves": [],
    # The share of each year's profit after corporate tax put into a new reserve, in percent; 0 forms none.
    "reserve_share": 0,
    "reserve_tax_rate": 10,
    "reserve_wait_years": 3,
    # Reserves formed for financial years ending on or after 31 December 2025 (programme law of 2026).
    "reserve_payout_rate": 9.8,
    # The ways to take money out (percentages; the salary route is worked out from them).
    "social_contribution_rate": 20.5,
    "personal_tax_rate": 45,
    "municipal_tax_rate": 7,
    "professional_costs_rate": 3,
    "reserve_early_rate": 30,
    # Interest the company pays on what the director lent it: at most the yearly market rate, then withheld.
    "credit_interest_rate": 6,
    "interest_withholding_rate": 30,
}
MAX_BUFFER_MONTHS = 120
MONEY_SETTINGS = (
    "personal_min_balance", "business_buffer", "tax_reduced_threshold", "tax_reduced_band", "buffer_month_cost",
)
PERCENT_SETTINGS = {
    "tax_reduced_rate": ("Reduced rate", 0, 100),
    "tax_standard_rate": ("Standard rate", 0, 100),
    "tax_base_rate": ("Base rate", 0, 20),
    "loan_interest_rate": ("Loan interest rate", 0, 20),
    "dividend_withholding_rate": ("Dividend withholding rate", 0, 99),
    "reserve_share": ("Reserve share", 0, 100),
    "reserve_tax_rate": ("Reserve tax rate", 0, 100),
    "reserve_payout_rate": ("Reserve payout rate", 0, 100),
    "social_contribution_rate": ("Social contribution rate", 0, 100),
    "personal_tax_rate": ("Personal tax rate", 0, 100),
    "municipal_tax_rate": ("Municipal tax rate", 0, 100),
    "professional_costs_rate": ("Professional costs rate", 0, 100),
    "reserve_early_rate": ("Early reserve payout rate", 0, 100),
    "credit_interest_rate": ("Current account interest rate", 0, 20),
    "interest_withholding_rate": ("Interest withholding rate", 0, 99),
}
# The per-year tax amounts, with the label their errors use.
YEARLY_TAX_SETTINGS = {
    "tax_depreciation": "Depreciation",
    "tax_loan_interest": "Loan interest",
    "tax_benefits_in_kind": "Benefits in kind",
    "tax_disallowed": "Disallowed costs",
    "tax_gross_remuneration": "Gross remuneration",
}
WHOLE_RANGES = {
    "payment_delay_months": (0, 6),
    "vat_delay_months": (0, 6),
    "vat_day": (1, 28),
    "baseline_months": (3, 12),
    "reimbursement_delay_days": (0, 180),
    "reserve_wait_years": (0, 10),
}
# Each model's role: the entity it books in and the default category name there.
ROLES = {
    "consulting_income": ("business", "Consulting income"),
    "vat": ("business", "VAT"),
    "corporate_tax": ("business", "Corporate tax"),
    "salary_business": ("business", "Director remuneration"),
    "salary_personal": ("personal", "Salary"),
    "transfer_business": ("business", "Entity transfer"),
    "transfer_personal": ("personal", "Entity transfer"),
    "loan_interest_business": ("business", "Director loan interest"),
    "loan_interest_personal": ("personal", "Director loan interest"),
    "dividend_business": ("business", "Dividends"),
    "dividend_personal": ("personal", "Dividends"),
    "reserve_tax": ("business", "Liquidation reserve tax"),
    "reserve_withholding": ("business", "Liquidation reserve withholding"),
}
DEFAULT_CLOSED: dict[str, list[str]] = {"personal": [], "business": [], "kids": []}


# --- Settings ----------------------------------------------------------------------------

def _nonnegative_cents(value: Union[str, int, float, None], label: str) -> int:
    """Cents for a Belgian or plain amount that may be zero."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Invalid {label}")
    text = re.sub(r"[\s€]", "", str(value))
    cents = parse_amount_cents(text)
    if cents is None:
        raise ValueError(f"Invalid {label}: {value}")
    return cents


def _whole(value: Any, label: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{label} must be a whole number")
    try:
        number = float(value)
    except ValueError as error:
        raise ValueError(f"{label} must be a whole number") from error
    if number != int(number) or not low <= number <= high:
        raise ValueError(f"{label} must be a whole number from {low} to {high}")
    return int(number)


def _number(value: Any, label: str, low: float, high: Optional[float] = None) -> Union[int, float]:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{label} must be a number")
    try:
        number = float(value)
    except ValueError as error:
        raise ValueError(f"{label} must be a number") from error
    if number < low or (high is not None and number > high):
        raise ValueError(f"{label} must be " + (f"from {low:g} to {high:g}" if high is not None else f"at least {low:g}"))
    return int(number) if number == int(number) else number


def _stored(db: sqlite3.Connection) -> dict[str, Any]:
    return {row["key"]: json.loads(row["value"]) for row in db.execute("SELECT key, value FROM forecast_settings")}


def _save(db: sqlite3.Connection, key: str, value: Any) -> None:
    db.execute(
        "INSERT INTO forecast_settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )


def _category_id_by_name(db: sqlite3.Connection, account_type: str, name: str) -> Optional[int]:
    row = db.execute("SELECT id FROM categories WHERE account_type = ? AND name = ?", (account_type, name)).fetchone()
    return int(row["id"]) if row else None


def load_settings(db: sqlite3.Connection) -> dict[str, Any]:
    """Every setting with defaults filled in; money in cents, `roles`, `closed_categories` and `yearly_categories`
    as category ids."""
    stored = _stored(db)
    settings = {key: stored.get(key, default) for key, default in DEFAULTS.items()}
    settings["tax_profit_excluded"] = list(settings["tax_profit_excluded"])
    settings["tax_vat_recovered"] = {int(cid): share for cid, share in settings["tax_vat_recovered"].items()}
    for key in YEARLY_TAX_SETTINGS:
        settings[key] = {int(year): int(cents) for year, cents in settings[key].items()}
    settings["buffer_months"] = [dict(entry) for entry in settings["buffer_months"]]
    settings["liquidation_reserves"] = [dict(entry) for entry in settings["liquidation_reserves"]]
    saved_roles = stored.get("roles", {})
    settings["roles"] = {
        role: saved_roles[role] if role in saved_roles else _category_id_by_name(db, entity, name)
        for role, (entity, name) in ROLES.items()
    }
    saved_closed = stored.get("closed_categories")
    if saved_closed is None:
        saved_closed = {
            entity: [cid for name in names if (cid := _category_id_by_name(db, entity, name)) is not None]
            for entity, names in DEFAULT_CLOSED.items()
        }
    settings["closed_categories"] = {entity: list(saved_closed.get(entity, [])) for entity in ACCOUNT_TYPES}
    saved_yearly = stored.get("yearly_categories", {})
    settings["yearly_categories"] = {entity: list(saved_yearly.get(entity, [])) for entity in ACCOUNT_TYPES}
    return settings


def get_settings(database_path: Path) -> dict[str, Any]:
    """The settings for the API: amounts formatted, roles as {role: category_id | null}."""
    with connect(database_path) as db:
        settings = load_settings(db)
    reserves = [{**entry, "amount": format_money(entry["amount"])} for entry in settings["liquidation_reserves"]]
    yearly = {key: {str(year): format_money(cents) for year, cents in sorted(settings[key].items())} for key in YEARLY_TAX_SETTINGS}
    return {
        **settings, **{key: format_money(settings[key]) for key in MONEY_SETTINGS}, "liquidation_reserves": reserves,
        **yearly, "tax_vat_recovered": {str(cid): share for cid, share in sorted(settings["tax_vat_recovered"].items())},
    }


def tax_for_year(by_year: dict[int, int], year: int) -> int:
    """A per-year tax amount: the year's own, else the latest earlier year's, else 0."""
    earlier = [known for known in by_year if known <= year]
    return by_year[max(earlier)] if earlier else 0


def _end_year(value: Any) -> int:
    """0 (next year) or a year from next year to the current year + 9."""
    this_year = date.today().year
    year = _whole(value, "Forecast end year", 0, 9999)
    if year != 0 and not this_year + 1 <= year <= this_year + 9:
        raise ValueError(f"Forecast end year must be 0 (next year) or from {this_year + 1} to {this_year + 9}")
    return year


def _buffer_months(value: Any) -> list[dict[str, Any]]:
    """The buffer target as a list of {"year", "months"}, one per year, oldest first."""
    if not isinstance(value, list) or any(not isinstance(entry, dict) for entry in value):
        raise ValueError("Buffer months must be a list of years with months")
    found: dict[int, Union[int, float]] = {}
    for entry in value:
        year = _whole(entry.get("year"), "Buffer year", 2000, 2200)
        if year in found:
            raise ValueError(f"Buffer year {year} is listed twice")
        found[year] = _number(entry.get("months"), "Buffer months", 0, MAX_BUFFER_MONTHS)
    return [{"year": year, "months": found[year]} for year in sorted(found)]


def _reserves(value: Any) -> list[dict[str, Any]]:
    """The reserves already formed, as stored: amount in cents, payable as an ISO date, rate in percent."""
    if not isinstance(value, list) or any(not isinstance(entry, dict) for entry in value):
        raise ValueError("Liquidation reserves must be a list of reserves")
    found = []
    for entry in value:
        label = str(entry.get("label") or "").strip()
        cents = _nonnegative_cents(entry.get("amount"), "Reserve amount")
        payable = _parse_date(entry.get("payable"), "Reserve payable date").isoformat()
        rate = _number(entry.get("rate"), "Reserve withholding rate", 0, 100)
        found.append({"label": label, "amount": cents, "payable": payable, "rate": rate})
    return sorted(found, key=lambda entry: (entry["payable"], entry["label"]))


def _tax_year(value: Any, label: str) -> int:
    text = str(value).strip()
    if not (len(text) == 4 and text.isdigit()) or not 2000 <= int(text) <= 2200:
        raise ValueError(f"{label}: the year must have four digits, from 2000 to 2200 (got {value!r})")
    return int(text)


def _yearly_amounts(value: Any, label: str) -> dict[str, int]:
    """{year: amount} as stored: {"YYYY": cents}; an empty amount drops the year."""
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be listed per year")
    found: dict[int, int] = {}
    for year, amount in value.items():
        number = _tax_year(year, label)
        if amount is None or (isinstance(amount, str) and not amount.strip()):
            continue
        found[number] = _nonnegative_cents(amount, f"{label} for {number}")
        if found[number] < 0:
            raise ValueError(f"{label} for {number} can't be negative")
    return {str(year): found[year] for year in sorted(found)}


def _check_category(db: sqlite3.Connection, account_type: str, category_id: Any, label: str) -> int:
    row = None if isinstance(category_id, bool) or not isinstance(category_id, int) else db.execute(
        "SELECT account_type FROM categories WHERE id = ?", (category_id,)
    ).fetchone()
    if row is None or row["account_type"] != account_type:
        raise ValueError(f"{label} must be a {account_type} category")
    return category_id


def _validated_changes(db: sqlite3.Connection, changes: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """The changes checked and in storage form; roles and closed categories merge over the current ones."""
    valid: dict[str, Any] = {}
    for key, value in changes.items():
        if key in MONEY_SETTINGS:
            valid[key] = _nonnegative_cents(value, key.replace("_", " "))
        elif key in WHOLE_RANGES:
            valid[key] = _whole(value, key.replace("_", " ").capitalize(), *WHOLE_RANGES[key])
        elif key == "vat_rate":
            valid[key] = _number(value, "VAT rate", 0, 100)
        elif key in PERCENT_SETTINGS:
            label, low, high = PERCENT_SETTINGS[key]
            valid[key] = _number(value, label, low, high)
        elif key == "tax_surcharge_applies":
            if not isinstance(value, bool):
                raise ValueError("Surcharge applies must be true or false")
            valid[key] = value
        elif key == "tax_profit_excluded":
            if not isinstance(value, list):
                raise ValueError("Excluded categories must be a list of category ids")
            valid[key] = sorted({_check_category(db, "business", cid, "An excluded category") for cid in value})
        elif key == "tax_vat_recovered":
            if not isinstance(value, dict):
                raise ValueError("Recovered VAT must be a percent per category")
            shares: dict[int, Union[int, float]] = {}
            for cid, share in value.items():
                number = int(cid) if isinstance(cid, str) and cid.strip().isdigit() else cid
                category_id = _check_category(db, "business", number, "A category with recovered VAT")
                shares[category_id] = _number(share, "Recovered VAT (%)", 0, 100)
            valid[key] = {str(cid): shares[cid] for cid in sorted(shares)}
        elif key in YEARLY_TAX_SETTINGS:
            valid[key] = _yearly_amounts(value, YEARLY_TAX_SETTINGS[key])
        elif key == "tax_by_month_earned":
            if not isinstance(value, bool):
                raise ValueError("Count by the month earned must be true or false")
            valid[key] = value
        elif key == "forecast_end_year":
            valid[key] = _end_year(value)
        elif key == "buffer_months":
            valid[key] = _buffer_months(value)
        elif key == "liquidation_reserves":
            valid[key] = _reserves(value)
        elif key == "loan_start":
            valid[key] = _parse_date(value, "Loan start").isoformat()
        elif key == "salary_net_percent":
            valid[key] = _number(value, "Salary net percent", 0, 100)
        elif key == "one_off_factor":
            valid[key] = _number(value, "One-off factor", 1)
        elif key in ("baseline_weighted", "loan_interest_auto", "salary_paid_next_month"):
            if not isinstance(value, bool):
                raise ValueError(f"{key.replace('_', ' ').capitalize()} must be true or false")
            valid[key] = value
        elif key == "roles":
            if not isinstance(value, dict) or any(role not in ROLES for role in value):
                raise ValueError("Roles must name known roles: " + ", ".join(ROLES))
            roles = dict(current["roles"])
            for role, category_id in value.items():
                roles[role] = None if category_id is None else _check_category(db, ROLES[role][0], category_id, role)
            valid[key] = roles
        elif key in ("closed_categories", "yearly_categories"):
            label = "Closed" if key == "closed_categories" else "Yearly"
            if not isinstance(value, dict) or any(entity not in ACCOUNT_TYPES for entity in value):
                raise ValueError(f"{label} categories must be listed per account type")
            listed = {entity: list(ids) for entity, ids in current[key].items()}
            for entity, ids in value.items():
                if not isinstance(ids, list):
                    raise ValueError(f"{label} categories must be lists of category ids")
                listed[entity] = sorted({_check_category(db, entity, cid, f"A {label.lower()} category") for cid in ids})
            valid[key] = listed
        else:
            raise ValueError(f"Unknown setting: {key}")
    return valid


def set_settings(database_path: Path, changes: dict[str, Any]) -> dict[str, Any]:
    """Validate and store any subset of the settings; returns all of them."""
    with connect(database_path) as db:
        for key, value in _validated_changes(db, changes, load_settings(db)).items():
            _save(db, key, value)
    return get_settings(database_path)


def remap_settings_category(db: sqlite3.Connection, source_id: int, target_id: Optional[int]) -> None:
    """Follow a merged (target given) or removed (target None) category in the roles and closed lists.

    A role that rested on a default is stored explicitly when merged, because the default name stops resolving.
    """
    settings = load_settings(db)
    if source_id in settings["roles"].values():
        roles = _stored(db).get("roles", {})
        for role, category_id in settings["roles"].items():
            if category_id == source_id and target_id is None:
                roles.pop(role, None)
            elif category_id == source_id:
                roles[role] = target_id
        _save(db, "roles", roles)
    for key in ("closed_categories", "yearly_categories"):
        listed = settings[key]
        if any(source_id in ids for ids in listed.values()):
            _save(db, key, {
                entity: list(dict.fromkeys(target_id if cid == source_id else cid for cid in ids if cid != source_id or target_id))
                for entity, ids in listed.items()
            })
    if source_id in settings["tax_profit_excluded"]:
        _save(db, "tax_profit_excluded", list(dict.fromkeys(
            target_id if cid == source_id else cid for cid in settings["tax_profit_excluded"] if cid != source_id or target_id
        )))
    shares = settings["tax_vat_recovered"]
    if source_id in shares:
        moved = shares.pop(source_id)
        if target_id is not None:
            shares.setdefault(target_id, moved)  # the target's own share wins
        _save(db, "tax_vat_recovered", {str(cid): share for cid, share in sorted(shares.items())})


# --- Salary schedules --------------------------------------------------------------------

def _valid_year(year: str) -> str:
    if len(year) != 4 or not year.isdigit():
        raise ValueError("Year must use YYYY format")
    return year


def _salary_view(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "year": row["year"], "monthly_amount": format_money(row["monthly_cents"]), "last_month": row["last_month"],
        "minimum_amount": format_money(row["minimum_cents"]),
    }


def list_salary(database_path: Path) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        return [_salary_view(row) for row in db.execute("SELECT * FROM salary_schedules ORDER BY year")]


def set_salary(
    database_path: Path, year: str, monthly_amount: Union[str, int, float], last_month: int,
    minimum_amount: Union[str, int, float, None] = None,
) -> dict[str, Any]:
    """Set or replace a year's salary: the monthly amount, paid up to and including `last_month`, and the
    minimum paid each month after it (empty or 0 for none)."""
    _valid_year(year)
    cents = _signed_cents(monthly_amount)
    if cents < 0:
        raise ValueError("The monthly salary must be positive")
    if isinstance(last_month, bool) or not isinstance(last_month, int) or not 1 <= last_month <= 12:
        raise ValueError("Last month must be between 1 and 12")
    minimum = _nonnegative_cents(minimum_amount, "The minimum salary") if minimum_amount not in (None, "") else 0
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO salary_schedules(year, monthly_cents, last_month, minimum_cents) VALUES (?, ?, ?, ?)
            ON CONFLICT(year) DO UPDATE SET monthly_cents = excluded.monthly_cents, last_month = excluded.last_month,
                minimum_cents = excluded.minimum_cents
            """,
            (year, cents, last_month, minimum),
        )
        return _salary_view(db.execute("SELECT * FROM salary_schedules WHERE year = ?", (year,)).fetchone())


def delete_salary(database_path: Path, year: str) -> None:
    _valid_year(year)
    with connect(database_path) as db:
        if db.execute("DELETE FROM salary_schedules WHERE year = ?", (year,)).rowcount == 0:
            raise LookupError("Salary schedule not found")


def load_salary(db: sqlite3.Connection) -> dict[int, tuple[int, int, int]]:
    """{year: (monthly cents, last month, minimum cents after it)}."""
    return {
        int(row["year"]): (row["monthly_cents"], row["last_month"], row["minimum_cents"])
        for row in db.execute("SELECT * FROM salary_schedules")
    }


def salary_for_year(schedules: dict[int, tuple[int, int, int]], year: int) -> Optional[tuple[int, int, int, int]]:
    """(schedule year, monthly cents, last month, minimum cents) in force for a year: its own, else the latest earlier one."""
    source = year if year in schedules else max((y for y in schedules if y < year), default=None)
    return None if source is None else (source, *schedules[source])


# --- Day rates ---------------------------------------------------------------------------

def _rate_view(row: sqlite3.Row) -> dict[str, Any]:
    return {"effective_date": row["effective_date"], "rate": format_money(row["rate_cents"])}


def list_day_rates(database_path: Path) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        return [_rate_view(row) for row in db.execute("SELECT * FROM day_rates ORDER BY effective_date")]


def set_day_rate(database_path: Path, effective_date: str, rate: Union[str, int, float]) -> dict[str, Any]:
    day = _parse_date(effective_date, "Effective date").isoformat()
    cents = _signed_cents(rate)
    if cents < 0:
        raise ValueError("The day rate must be positive")
    with connect(database_path) as db:
        db.execute(
            "INSERT INTO day_rates(effective_date, rate_cents) VALUES (?, ?) "
            "ON CONFLICT(effective_date) DO UPDATE SET rate_cents = excluded.rate_cents",
            (day, cents),
        )
        return _rate_view(db.execute("SELECT * FROM day_rates WHERE effective_date = ?", (day,)).fetchone())


def delete_day_rate(database_path: Path, effective_date: str) -> None:
    day = _parse_date(effective_date, "Effective date").isoformat()
    with connect(database_path) as db:
        if db.execute("DELETE FROM day_rates WHERE effective_date = ?", (day,)).rowcount == 0:
            raise LookupError("Day rate not found")


def load_day_rates(db: sqlite3.Connection) -> list[tuple[date, int]]:
    return [(date.fromisoformat(row["effective_date"]), row["rate_cents"]) for row in
            db.execute("SELECT * FROM day_rates ORDER BY effective_date")]


def day_rate_on(rates: list[tuple[date, int]], day: date) -> Optional[int]:
    """The rate in force on a day: the latest that has begun, else the earliest; None without any rate."""
    begun = [cents for effective, cents in rates if effective <= day]
    return begun[-1] if begun else (rates[0][1] if rates else None)


# --- Days off ----------------------------------------------------------------------------

def _days_off_view(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "start_date": row["start_date"], "end_date": row["end_date"],
        "fraction": row["fraction"], "note": row["note"],
        "repeat_weeks": row["repeat_weeks"], "repeat_until": row["repeat_until"],
    }


def list_days_off(database_path: Path) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        return [_days_off_view(row) for row in db.execute("SELECT * FROM days_off ORDER BY start_date, id")]


def add_day_off(
    database_path: Path, start_date: str, end_date: str, fraction: Union[int, float] = 1, note: str = "",
    repeat_weeks: int = 0, repeat_until: Optional[str] = None,
) -> dict[str, Any]:
    """Days off from start to end; with repeat_weeks, the same span again every so many weeks, until repeat_until
    (the last day a repeat may start) or for good."""
    start = _parse_date(start_date, "Start date")
    end = _parse_date(end_date, "End date")
    if end < start:
        raise ValueError("End date cannot be before the start date")
    if isinstance(fraction, bool) or fraction not in (0.5, 1):
        raise ValueError("Fraction must be 1 (whole days) or 0.5 (half days)")
    repeat_weeks = _whole(repeat_weeks, "Repeat every (weeks)", 0, 52)
    if repeat_weeks and (end - start).days >= repeat_weeks * 7:
        raise ValueError("A repeating span must be shorter than the repeat interval")
    until = None
    if repeat_until not in (None, ""):
        if not repeat_weeks:
            raise ValueError("Repeat until needs a repeat interval")
        until = _parse_date(repeat_until, "Repeat until")
        if until < start:
            raise ValueError("Repeat until cannot be before the start date")
    with connect(database_path) as db:
        cursor = db.execute(
            "INSERT INTO days_off(start_date, end_date, fraction, note, repeat_weeks, repeat_until) VALUES (?, ?, ?, ?, ?, ?)",
            (start.isoformat(), end.isoformat(), fraction, (note or "").strip(), repeat_weeks,
             None if until is None else until.isoformat()),
        )
        return _days_off_view(db.execute("SELECT * FROM days_off WHERE id = ?", (cursor.lastrowid,)).fetchone())


def delete_day_off(database_path: Path, item_id: int) -> None:
    with connect(database_path) as db:
        if db.execute("DELETE FROM days_off WHERE id = ?", (item_id,)).rowcount == 0:
            raise LookupError("Day off not found")


def load_days_off(db: sqlite3.Connection, through: date) -> list[tuple[date, date, float]]:
    """Every span of days off, with repeating ones expanded up to `through`."""
    spans = []
    for row in db.execute("SELECT * FROM days_off"):
        start, end = date.fromisoformat(row["start_date"]), date.fromisoformat(row["end_date"])
        fraction, step = float(row["fraction"]), row["repeat_weeks"]
        if not step:
            spans.append((start, end, fraction))
            continue
        last = min(through, date.fromisoformat(row["repeat_until"])) if row["repeat_until"] else through
        shift = timedelta(weeks=step)
        while start <= last:
            spans.append((start, end, fraction))
            start, end = start + shift, end + shift
    return spans


# --- Calendar ----------------------------------------------------------------------------

def easter(year: int) -> date:
    """Easter Sunday by the anonymous Gregorian algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def public_holidays(year: int) -> set[date]:
    """Belgian public holidays of a year."""
    paques = easter(year)
    return {
        date(year, 1, 1), paques + timedelta(days=1), date(year, 5, 1), paques + timedelta(days=39),
        paques + timedelta(days=50), date(year, 7, 21), date(year, 8, 15), date(year, 11, 1),
        date(year, 11, 11), date(year, 12, 25),
    }


def working_days(year: int, month: int) -> list[date]:
    """Monday to Friday of a month, minus public holidays."""
    holidays = public_holidays(year)
    days = (date(year, month, number) for number in range(1, calendar.monthrange(year, month)[1] + 1))
    return [day for day in days if day.weekday() < 5 and day not in holidays]


def first_working_day(year: int, month: int) -> date:
    return working_days(year, month)[0]


def last_working_day(year: int, month: int) -> date:
    return working_days(year, month)[-1]


def days_worked(year: int, month: int, days_off: list[tuple[date, date, float]]) -> float:
    """Working days of a month minus days off, each counting as its fraction and only on working days."""
    total = 0.0
    for day in working_days(year, month):
        off = sum(fraction for start, end, fraction in days_off if start <= day <= end)
        total += max(0.0, 1 - off)
    return total
