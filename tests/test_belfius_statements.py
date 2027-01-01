import tempfile
import unittest
from pathlib import Path

from backend.pfm import core
from tests.test_cards import belfius_statement_pdf
from tests.test_core import belfius_csv

IBAN = "BE00 0000 0000 0101"
SHOP = ["DEBITMASTERCARD-BETALING VIA Apple Pay 02/11 BAKKERIJ", "VOORBEELD GENT BE 5,00 EUR KAART NR 5200 0000 0000", "1234 - Peeters Jan"]
SALARY = ["STORTING VAN BE00 0000 0000 0202 VOORBEELD BV Loon", "november NAAR BE00 0000 0000 0101 JAN PEETERS"]
FEE = ["AANVULLENDE BIJDRAGE VOOR UW REKENING"]


def statement(items, opening="+  100,00", closing="+1.088,00", number=11, closing_day="30-11-2026", page_break=None):
    """Items of (number, booked, valued, signed amount, text lines), oldest first."""
    lines = [
        "Belfius Bank NV", "IBAN: BE11 1111 1111 1111 - BIC: GKCCBEBB", f"                   BLZ. :             {number}/1 ",
        f"-----------------  {IBAN}  BIC: GKCCBEBB  ------------------ ",
        f"SALDO OP   31-10-2026                    EUR                    {opening} ", " ",
    ]
    for index, (item, booked, valued, amount, text) in enumerate(items):
        lines.append(f"{item:04d}  {booked}  (VAL. {valued})                             {amount} ")
        for position, line in enumerate(text):
            if page_break == (index, position):
                lines += [
                    " ", "Belfius Bank NV", "0123456789abcdef", f"                    {closing_day}                 {number}/2 ",
                    f"-------------------------  {IBAN}  ------------------------- ", " ",
                ]
            lines.append(f"  {line} ")
        lines.append(" ")
    lines += [
        f"SALDO OP   {closing_day} 20:55              EUR                    {closing} ",
        "DIT PRODUCT IS BESCHERMD DOOR HET GARANTIEFONDS. ", "   DE TARIEVEN ZIJN GEWIJZIGD. ", "  EN DIT HOORT NERGENS BIJ. ",
    ]
    return belfius_statement_pdf(lines)


ITEMS = [
    (262, "03-11-2026", "02-11-2026", "-    5,00", SHOP),
    (263, "03-11-2026", "02-11-2026", "-    5,00", SHOP),
    (264, "05-11-2026", "05-11-2026", "+1.000,00", SALARY),
    (265, "06-11-2026", "01-11-2026", "-    2,00", FEE),
]


def csv_row(item, numbered=True):
    number, booked, valued, amount, text = item
    words = (" " * 7).join(text) + f"     REF. : 0801AB{number} VAL. {valued[:5]}"
    row = {
        "Boekingsdatum": booked.replace("-", "/"), "Valutadatum": valued.replace("-", "/"),
        "Rekeninguittrekselnummer": "00011" if numbered else "", "Transactienummer": str(number) if numbered else "",
        "Bedrag": amount.replace(" ", "").lstrip("+"), "Transactie": words, "Mededelingen": words,
    }
    if text is SALARY:
        row |= {"Rekening tegenpartij": "BE00 0000 0000 0202", "Naam tegenpartij bevat": "VOORBEELD BV", "Mededelingen": "Loon november"}
    return row


def csv_export(items, numbered=True, saldo="1088,00 EUR"):
    return belfius_csv([csv_row(item, numbered) for item in reversed(items)], "30/11/2026", saldo, "30/11/2026 21:00:00")


class BelfiusStatementTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "finance.sqlite3"
        core.initialize(self.database)
        self.staging = {}

    def tearDown(self):
        self.temp_dir.cleanup()

    def import_file(self, contents, filename="file.pdf"):
        preview = core.stage_import(self.database, filename, contents, self.staging)
        return preview, core.commit_import(self.database, preview["token"], "personal", self.staging)

    def rows(self):
        with core.connect(self.database) as db:
            return [dict(row) for row in db.execute("SELECT * FROM transactions ORDER BY booking_date, row_number DESC")]

    def account(self):
        return core.account_overview(self.database)[0]

    def test_parses_dates_amounts_texts_and_balances(self):
        parsed = core.parse_export(statement(ITEMS, page_break=(2, 1)))
        self.assertEqual((parsed.account, parsed.bank, parsed.kind), ("BE00000000000101", "Belfius", "bank"))
        newest, salary, *_, oldest = parsed.rows
        self.assertEqual((newest["_booking_date"], newest["_value_date"]), ("2026-11-06", "2026-11-01"))
        self.assertEqual(newest["Omschrijving"], FEE[0])
        self.assertEqual(salary["Omschrijving"], " ".join(SALARY))
        self.assertEqual(salary["rekeningnummer tegenpartij"], "BE00000000000202")
        self.assertEqual([row["_balance_cents"] for row in parsed.rows], ["108800", "109000", "9000", "9500"])
        self.assertEqual(oldest["_amount_cents"], "-500")

    def test_refuses_a_statement_that_does_not_add_up_or_cannot_be_read(self):
        with self.assertRaisesRegex(ValueError, "do not add up"):
            core.parse_export(statement(ITEMS[1:]))
        with self.assertRaisesRegex(ValueError, "Could not read this line"):
            core.parse_export(statement([(262, "03-11-2026", "02-11-2026", "-    5,0", SHOP), *ITEMS[1:]]))

    def test_explains_which_file_to_use_for_other_pdfs(self):
        with self.assertRaisesRegex(ValueError, "KBC as CSV"):
            core.parse_export(belfius_statement_pdf(["KBC Mastercard", "Billing statement", "Billing statement number: 12345"]))
        with self.assertRaisesRegex(ValueError, "CSV export"):
            core.parse_export(belfius_statement_pdf(["Something else"]))

    def test_imports_equal_payments_both_and_skips_a_second_import(self):
        _, result = self.import_file(statement(ITEMS))
        self.assertEqual((result["imported"], result["duplicates_skipped"]), (4, 0))
        self.assertEqual(self.account()["latest_balance"], "1088.00")
        self.assertEqual(self.account()["balance_check"], {"gaps": [], "unchecked": 0})
        preview, result = self.import_file(statement(ITEMS))
        self.assertEqual((preview["new_count"], result["imported"], result["duplicates_skipped"]), (0, 0, 4))

    def test_skips_what_a_csv_already_brought_numbered_or_not(self):
        for numbered in (True, False):
            with self.subTest(numbered=numbered):
                self.tearDown()
                self.setUp()
                self.import_file(csv_export(ITEMS[:3], numbered, "1090,00 EUR"), "export.csv")
                preview, result = self.import_file(statement(ITEMS))
                self.assertEqual((preview["new_count"], result["imported"], result["duplicates_skipped"]), (1, 1, 3))
                self.assertEqual(len(self.rows()), 4)
                self.assertEqual(self.account()["latest_balance"], "1088.00")

    def test_one_of_two_equal_payments_in_an_earlier_csv_leaves_the_other_new(self):
        self.import_file(csv_export(ITEMS[:1], False, "95,00 EUR"), "export.csv")
        _, result = self.import_file(statement(ITEMS))
        self.assertEqual((result["imported"], result["duplicates_skipped"]), (3, 1))

    def test_a_later_csv_takes_the_rows_over_and_keeps_note_category_and_balance(self):
        for numbered in (True, False):
            with self.subTest(numbered=numbered):
                self.tearDown()
                self.setUp()
                self.import_file(statement(ITEMS))
                salary = next(row for row in self.rows() if row["amount_cents"] == 100000)
                category = core.add_category(self.database, "personal", "Salary")["id"]
                core.update_transaction(self.database, salary["id"], {"category_id": category})
                with core.connect(self.database) as db:
                    db.execute("UPDATE transactions SET note = 'checked' WHERE id = ?", (salary["id"],))
                _, result = self.import_file(csv_export(ITEMS, numbered, "9999,00 EUR"), "export.csv")
                self.assertEqual((result["imported"], result["taken_over"], result["duplicates_skipped"]), (0, 4, 0))
                after = next(row for row in self.rows() if row["id"] == salary["id"])
                self.assertEqual(
                    (after["merchant"], after["note"], after["category_id"], after["balance_cents"]),
                    ("VOORBEELD BV", "checked", category, 109000),
                )
                self.assertEqual(len(self.rows()), 4)
                _, result = self.import_file(statement(ITEMS))
                self.assertEqual((result["imported"], result["duplicates_skipped"]), (0, 4))

    def test_early_csv_with_the_first_of_two_equal_payments_in_any_order(self):
        early, pdf = csv_export(ITEMS[:1], False, "95,00 EUR"), statement(ITEMS)
        for files in ((early, pdf), (pdf, early)):
            with self.subTest(first="csv" if files[0] is early else "pdf"):
                self.tearDown()
                self.setUp()
                for contents in files:
                    self.import_file(contents)
                self.assertEqual(self.account()["balance_check"], {"gaps": [], "unchecked": 0})
                self.assertEqual(self.account()["latest_balance"], "1088.00")
                self.import_file(csv_export(ITEMS), "export.csv")
                self.assertEqual(len(self.rows()), 4)
                self.assertEqual(self.account()["balance_check"], {"gaps": [], "unchecked": 0})

    def test_a_csv_without_final_balance_continues_from_the_printed_ones(self):
        december = (266, "04-12-2026", "04-12-2026", "-   18,00", FEE)
        september = (200, "10-09-2026", "10-09-2026", "+  500,00", FEE)
        for earlier in ([], [september]):
            with self.subTest(earlier=len(earlier)):
                self.tearDown()
                self.setUp()
                if earlier:
                    self.import_file(csv_export(earlier, True, "500,00 EUR"), "export.csv")
                self.import_file(statement(ITEMS))
                rows = [csv_row(item) for item in reversed([*ITEMS, december])]
                self.import_file(belfius_csv(rows, ""), "export.csv")
                self.assertEqual(self.rows()[-1]["balance_cents"], 107000)
                self.assertEqual(self.account()["latest_balance"], "1070.00")

    def test_an_older_csv_of_part_of_a_day_keeps_the_order(self):
        later = (266, "06-11-2026", "06-11-2026", "-   20,00", SHOP)
        self.import_file(statement([*ITEMS, later], closing="+1.068,00"))
        self.import_file(csv_export(ITEMS, False), "export.csv")
        self.assertEqual(self.account()["latest_balance"], "1068.00")
        self.assertEqual(self.account()["balance_check"], {"gaps": [], "unchecked": 0})

    def test_undoing_the_csv_leaves_the_statements_transactions(self):
        self.import_file(statement(ITEMS))
        with core.connect(self.database) as db:
            db.execute("UPDATE transactions SET note = 'checked'")
        self.import_file(csv_export(ITEMS), "export.csv")
        newest = max(record["id"] for record in core.import_history(self.database, "personal"))
        self.assertEqual(core.undo_import(self.database, newest)["removed_transactions"], 0)
        self.assertEqual([row["note"] for row in self.rows()], ["checked"] * 4)
        _, result = self.import_file(statement(ITEMS))
        self.assertEqual((result["imported"], result["duplicates_skipped"]), (0, 4))

    def test_names_a_counterparty_known_from_earlier_transactions(self):
        self.import_file(csv_export(ITEMS), "export.csv")
        december = [(266, "04-12-2026", "04-12-2026", "+1.000,00", [SALARY[0], "december NAAR BE00 0000 0000 0101 JAN PEETERS"])]
        self.import_file(statement(december, "+1.088,00", "+2.088,00", 12, "31-12-2026"))
        newest = self.rows()[-1]
        self.assertEqual((newest["merchant"], newest["counterparty_iban"]), ("VOORBEELD BV", "BE00000000000202"))
        self.assertIn('"Mededelingen": "Loon december"', newest["source_json"])


if __name__ == "__main__":
    unittest.main()
