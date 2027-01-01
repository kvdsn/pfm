import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from backend.pfm import core
from backend.pfm.core.database import connect
from backend.pfm.core.import_status import note_fetch

TODAY = date(2027, 1, 1)


class ImportStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "finance.sqlite3"
        core.initialize(self.database)
        self.count = 0

    def account(self, bank="KBC", kind="bank"):
        self.count += 1
        with connect(self.database) as db:
            return db.execute(
                "INSERT INTO accounts (iban, account_type, created_at, bank, kind) VALUES (?, 'personal', '2026-01-01', ?, ?)",
                (f"BE{self.count:014d}", bank, kind),
            ).lastrowid

    def add_import(self, account, imported, *days, filename="x.csv", prefix="", description="", statement=None):
        with connect(self.database) as db:
            import_id = db.execute(
                "INSERT INTO imports (account_id, filename, imported_at, row_count, inserted_count, duplicate_count) VALUES (?, ?, ?, 1, ?, 0)",
                (account, filename, f"{imported}T10:00:00+01:00", len(days)),
            ).lastrowid
            for day in days:
                self.count += 1
                db.execute(
                    """
                    INSERT INTO transactions (account_id, import_id, row_number, booking_date, balance_date, amount_cents,
                        source_amount_cents, currency, flow_type, description, source_json, fingerprint, statement_id)
                    VALUES (?, ?, 1, ?, ?, -100, -100, 'EUR', 'expense', ?, ?, ?, ?)
                    """,
                    (account, import_id, day, day, description, json.dumps({}), f"{prefix}{self.count}", statement),
                )

    def add_statement(self, card, closed, debit):
        with connect(self.database) as db:
            return db.execute(
                "INSERT INTO card_statements (account_id, statement_key, debit_date) VALUES (?, ?, ?)", (card, closed, debit)
            ).lastrowid

    def status(self, account, today=TODAY):
        found = next(item for item in core.account_overview(self.database, today) if item["id"] == account)["import_status"]
        return found["ok"], found["reason"], found["covered"]

    def test_an_export_covers_until_the_day_before_it_was_imported(self):
        account = self.account()
        self.assertEqual(self.status(account), (False, "export", None))
        self.add_import(account, "2026-12-31", "2026-12-30")
        self.assertEqual(self.status(account), (False, "export", "2026-12-30"))
        self.add_import(account, "2027-01-01")  # a newer export without anything new
        self.assertEqual(self.status(account), (True, "complete", "2026-12-31"))

    def test_an_export_of_an_earlier_period_does_not_count_as_recent(self):
        account = self.account()
        self.add_import(account, "2026-12-01", "2026-11-30")
        self.add_import(account, "2027-01-01", "2026-05-01")
        self.assertEqual(self.status(account), (False, "export", "2026-11-30"))

    def test_a_pdf_statement_covers_until_its_closing_date(self):
        account = self.account("Belfius")
        self.add_import(account, "2027-01-01", "2026-12-23", filename="s.pdf", prefix="belfius-pdf:2026-12-31:00012:")
        self.assertEqual(self.status(account), (True, "complete", "2026-12-31"))
        old = self.account("Belfius")
        self.add_import(old, "2026-12-01", "2026-11-30")
        self.add_import(old, "2027-01-01", filename="old.pdf")
        self.assertEqual(self.status(old), (False, "export", "2026-11-30"))

    def test_a_fetch_without_anything_new_counts(self):
        account = self.account()
        self.add_import(account, "2026-12-30", "2026-12-04")
        with connect(self.database) as db:
            note_fetch(db, account, date(2026, 12, 31))
            note_fetch(db, account, TODAY)
        self.assertEqual(self.status(account), (True, "complete", "2026-12-31"))

    def test_belfius_card_follows_its_statements_and_their_payments(self):
        bank, card = self.account("Belfius"), self.account("Belfius", "card")
        self.add_import(bank, "2026-12-15", "2026-12-14")
        self.assertEqual(self.status(card), (False, "statement_due", None))
        self.add_import(card, "2026-11-01", "2026-10-02", filename="c.pdf", statement=self.add_statement(card, "2026-10-07", "2026-10-16"))
        self.assertEqual(self.status(card, date(2026, 11, 12))[:2], (True, "statement"))
        self.assertEqual(self.status(card), (False, "statement_due", "2026-10-07"))
        self.add_import(bank, "2027-01-01")
        self.assertEqual(self.status(card), (True, "no_statement", "2026-10-07"))
        self.add_import(bank, "2027-01-01", "2026-12-16", description="MASTERCARD AFREKENING NUMMER 350")
        self.assertEqual(self.status(card), (False, "unpaid", "2026-10-07"))


if __name__ == "__main__":
    unittest.main()
