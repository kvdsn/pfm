import importlib.util
import plistlib
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "billit_documents.py"
spec = importlib.util.spec_from_file_location("billit_documents", SCRIPT)
docs = importlib.util.module_from_spec(spec)
sys.modules["billit_documents"] = docs
spec.loader.exec_module(docs)

START, END = date(2026, 10, 1), date(2026, 12, 31)
IBAN = "BE00000000000001"


def payment(number, day, cents, text, transfer=False, payee=""):
    day = date.fromisoformat(day)
    return docs.Payment(number, day, day, cents, text, text, "Costs", transfer, payee or text.upper())


def order(number, day, amount, supplier, **extra):
    return {"OrderID": number, "OrderDate": f"{day}T00:00:00", "TotalIncl": amount, "OrderType": "Invoice", "Currency": "EUR",
            "OrderDirection": "Cost", "CounterParty": {"DisplayName": supplier}, **extra}


def found(payments, orders):
    return {m.payment.id: (m.document.id, m.sure) for m in docs.match(payments, [docs.document(o) for o in orders])}


class BillitDocumentsTests(unittest.TestCase):
    def test_the_last_full_quarter_or_a_given_one(self):
        self.assertEqual(docs.quarter(None, date(2027, 1, 1)), (START, END))
        self.assertEqual(docs.quarter(None, date(2026, 12, 31)), (date(2026, 7, 1), date(2026, 9, 30)))
        self.assertEqual(docs.quarter("2026q1", date(2027, 1, 1)), (date(2026, 1, 1), date(2026, 3, 31)))
        with self.assertRaises(ValueError):
            docs.quarter("2026Q5", date(2027, 1, 1))

    def test_a_reference_a_number_or_a_name_makes_it_sure(self):
        payments = [
            payment(1, "2026-10-13", -1000, "MEDEDELING : SCOR BBA 123456789012"),
            payment(2, "2026-10-14", -1000, "BETALING LEASING 0001/0001/BE/1234567890"),
            payment(3, "2026-10-15", -1000, "Payroll Test 1AB234 55566677 FACTUUR"),
            payment(4, "2026-10-16", -1000, "BIKESHOP TEST LEUVEN"),
            payment(5, "2026-10-17", -1000, "CARD 999"),
        ]
        orders = [
            order(15, "2026-10-12", 10, "Something else"),
            order(14, "2026-10-09", 10, "The Bikeshop"),
            order(13, "2026-10-01", 10, "Payco", PaymentReference="1AB234/5556667"),
            order(12, "2026-10-01", 10, "Leaseco", OrderNumber="0001/0001/BE/1234567890", PaymentReference="By direct debit on 2026-10-14."),
            order(11, "2026-10-01", 10, "Officeco", PaymentReference="+++123/4567/89012+++"),
        ]
        self.assertEqual(found(payments, orders), {1: (11, True), 2: (12, True), 3: (13, True), 4: (14, True), 5: (15, False)})

    def test_equal_monthly_invoices_each_go_to_their_own_month(self):
        payments = [payment(n, f"2026-{m}-16", -4400, "PHONECO TEST") for n, m in ((1, 10), (2, 11), (3, 12))]
        orders = [order(10 + n, f"2026-{m}-06", "44.00", "Phoneco", PaidDate=f"2026-{m}-16") for n, m in ((1, 10), (2, 11), (3, 12))]
        self.assertEqual(found(payments, orders), {1: (11, True), 2: (12, True), 3: (13, True)})
        self.assertEqual(found(payments, orders[:2]), {1: (11, True), 2: (12, True)})

    def test_an_unpaid_invoice_goes_to_its_own_month_not_to_the_one_near_its_due_date(self):
        payments = [payment(n, f"2026-{m}-16", -4400, "PHONECO TEST") for n, m in ((1, 10), (2, 11), (3, 12))]
        october = order(11, "2026-10-06", 44, "Phoneco", ExpiryDate="2026-11-15")
        self.assertEqual(found(payments, [october]), {1: (11, False)})  # it could be another month's, so it is to check
        self.assertEqual(found(payments, [{**october, "PaidDate": "2026-10-16"}]), {1: (11, True)})
        self.assertEqual(found(payments[:1], [october]), {1: (11, True)})

    def test_a_client_who_pays_just_before_the_next_invoice(self):
        payments = [payment(1, "2026-10-29", 500000, "CLIENT TEST"), payment(2, "2026-11-30", 500000, "CLIENT TEST")]
        orders = [order(n, day, 5000, "Client Test", OrderDirection="Income") for n, day in ((11, "2026-10-01"), (12, "2026-11-01"), (13, "2026-12-01"))]
        self.assertEqual(found(payments, orders), {1: (11, False), 2: (12, False)})

    def test_last_months_invoice_never_hides_a_missing_one_as_certain(self):
        payments = [payment(n, f"2026-{m}-16", -4400, "PHONECO TEST") for n, m in ((1, 10), (2, 11), (3, 12))]
        orders = [order(10 + n, f"2026-{m}-06", 44, "Phoneco") for n, m in ((1, "09"), (2, 11), (3, 12))]
        self.assertEqual(found(payments, orders)[1], (11, False))

    def test_direction_credit_notes_and_what_is_no_invoice(self):
        refund = payment(1, "2026-10-25", 1499, "SOFTWARE TEST")
        self.assertEqual(found([refund], [order(11, "2026-10-20", 14.99, "Software Test")]), {})
        self.assertEqual(found([refund], [order(11, "2026-10-20", -14.99, "Software Test", OrderType="CreditNote")]), {1: (11, True)})
        self.assertEqual(found([refund], [order(11, "2026-10-20", -14.99, "Software Test")]), {1: (11, True)})
        income = payment(2, "2026-10-29", 500000, "CLIENT TEST")
        self.assertEqual(found([income], [order(12, "2026-10-01", 5000, "Client Test", OrderDirection="Income")]), {2: (12, True)})
        self.assertIsNone(docs.document(order(13, "2026-10-01", 5, "X", OrderType="Offer")))
        self.assertIsNone(docs.document(order(14, "2026-10-01", 5, "X", Currency="USD")))

    def test_equal_subscriptions_with_an_invoice_of_the_same_days_are_certain(self):
        payments = [payment(n, f"2026-{m}-18", -900, "SOFTWARE TEST") for n, m in ((1, 10), (2, 11))]
        orders = [order(10 + n, f"2026-{m}-17", 9, "Software Test") for n, m in ((1, 10), (2, 11))]
        self.assertEqual(found(payments, orders), {1: (11, True), 2: (12, True)})

    def test_several_invoices_of_one_order_make_one_payment(self):
        bought = payment(1, "2026-12-01", -7000, "MARKET TEST 111-2223334-5556667")
        parts = [order(11, "2026-11-27", 66, "Market Test", Reference="111-2223334-5556667"), order(12, "2026-11-27", 4, "Seller", Reference="111-2223334-5556667")]
        whole = docs.match([bought], [docs.document(o) for o in parts])
        self.assertEqual([(m.document.parts, m.sure) for m in whole], [((11, 12), True)])
        text = "\n".join(docs.report(START, END, [bought], [docs.document(o) for o in parts], 0, []))
        self.assertIn("1 with a document, 0 without", text)
        self.assertTrue(text.endswith("WITHOUT A PAYMENT ON THIS ACCOUNT"))
        self.assertEqual(found([bought], parts[:1]), {})  # a part alone doesn't cover it

    def test_an_own_transfer_or_a_far_date_is_no_match_on_amount_alone(self):
        orders = [order(11, "2026-10-01", 50, "Shop")]
        self.assertEqual(found([payment(1, "2026-10-02", -5000, "RC", transfer=True)], orders), {})
        self.assertEqual(found([payment(1, "2026-12-20", -5000, "CARD 1")], orders), {})
        self.assertEqual(found([payment(1, "2026-12-20", -5000, "SHOP")], orders), {1: (11, True)})

    def test_report_names_what_is_missing_and_the_warnings(self):
        payments = [
            payment(1, "2026-07-10", -2000, "SHOP TEST"), payment(2, "2026-08-10", -2100, "SHOP TEST"),
            payment(3, "2026-10-10", -2200, "SHOP TEST"), payment(4, "2026-10-12", -3300, "GARAGE TEST"),
        ]
        orders = [order(11, "2026-07-09", 20, "Shop Test"), order(12, "2026-10-11", 33, "Garage Test"), order(13, "2026-11-01", 7, "Other")]
        text = "\n".join(docs.report(START, END, payments, [docs.document(o) for o in orders], 2, ["2026-12-30  -5.00  LATE TEST"]))
        self.assertIn("2 transactions, 1 with a document, 1 without", text)
        self.assertRegex(text, r"2026-10-10 +-22\.00  SHOP TEST  \[Costs\]  earlier: 1 of 2")
        self.assertIn("is the bank data complete?", text)
        self.assertIn("LATE TEST", text)
        self.assertIn("2 files wait", text)
        self.assertIn("Garage Test  of 2026-10-11  (Billit still shows it as unpaid)", text)
        self.assertRegex(text, r"2026-11-01 +-7\.00  Other")

    def test_reads_all_pages_of_both_directions(self):
        stored = {"Cost": [order(n, "2026-10-01", 1, "X") for n in range(1, 121)], "Income": [order(500, "2026-10-01", 1, "Y")]}

        def get(url):
            query = parse_qs(urlparse(url).query)
            skip = int(query["$skip"][0])
            return {"Items": stored["Cost" if "'Cost'" in query["$filter"][0] else "Income"][skip:skip + 50]}

        self.assertEqual(len(docs.fetch_orders(get)), 121)
        with self.assertRaises(docs.billit.BillitError):
            docs.fetch_orders(lambda url: {"Message": "no"})

    def test_only_the_named_paths_are_allowed(self):
        get = docs.billit.client("made-up-key", 1, (docs.ORDERS, docs.FAST_INPUT))
        for path in ("/v1/financialTransactions", "/v1/orders/1", "/v1/files/1", "/v1/documents"):
            with self.assertRaises(docs.billit.BillitError):
                get(docs.billit.API + path)

    def test_what_finance_lacks_is_told_and_a_double_link_is_not(self):
        def item(day, amount):
            return {"IBAN": IBAN, "ValueDate": f"{day}T00:00:00", "TotalAmount": amount, "TransactionType": "Debet", "NameCounterParty": "P"}
        ours = [payment(1, "2026-10-01", -500, "P")]
        items = [item("2026-10-01", "5.00"), item("2026-10-01", "5.00"), item("2026-12-31", "6.00"), item("2027-01-01", "7.00")]
        self.assertEqual(docs.not_in_finance(ours, items, IBAN, START, END), ["2026-12-31  -6.00  P"])

    def test_a_payment_booked_after_the_quarter_is_not_lacking_and_not_counted(self):
        late = docs.Payment(1, date(2027, 1, 2), date(2026, 12, 30), -500, "P", "P", "Costs", False, "P")
        item = {"IBAN": IBAN, "ValueDate": "2026-12-30T00:00:00", "TotalAmount": "5.00", "TransactionType": "Debet"}
        self.assertEqual(docs.not_in_finance([late], [item], IBAN, START, END), [])
        text = "\n".join(docs.report(START, END, [late], [], 0, []))
        self.assertIn("0 transactions", text)
        self.assertNotIn("is the bank data complete?", text)

    def test_reads_the_business_account_only_and_cannot_write(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "finance.sqlite3"
            from backend.pfm.core.database import initialize
            initialize(path, Path(folder) / "backups")
            db = sqlite3.connect(path)
            db.execute("INSERT INTO accounts (id, iban, account_type, created_at, bank) VALUES (1, ?, 'business', '', 'KBC'), (2, 'BE2', 'personal', '', 'KBC')", (IBAN,))
            columns = [(r[1], r[2]) for r in db.execute("PRAGMA table_info(imports)") if r[3] and r[4] is None and not r[5]]
            db.execute(f"INSERT INTO imports (id, {', '.join(c for c, _ in columns)}) VALUES (1, {', '.join('1' for _ in columns)})")
            for n, account, deleted in ((1, 1, None), (2, 2, None), (3, 1, "2026-10-03")):
                db.execute(
                    "INSERT INTO transactions (id, account_id, import_id, row_number, booking_date, balance_date, amount_cents, source_amount_cents,"
                    " currency, merchant, flow_type, source_json, fingerprint, deleted_at) VALUES (?, ?, 1, 1, '2026-10-02', '2026-10-02', -500, -500,"
                    " 'EUR', 'SHOP TEST', 'expense', '{}', ?, ?)", (n, account, str(n), deleted))
            db.commit()
            db.close()
            iban, payments = docs.load_payments(path, "KBC", START, END)
            self.assertEqual((iban, [p.id for p in payments]), (IBAN, [1]))
            self.assertEqual(payments[0].cents, -500)
            with self.assertRaises(ValueError):
                docs.load_payments(path, "Belfius", START, END)
            with self.assertRaises(ValueError):
                docs.load_payments(Path(folder) / "none.sqlite3", "KBC", START, END)

    def test_keychain_entry_comes_from_the_environment_or_the_live_app(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict("os.environ", clear=False) as env:
            env.pop(docs.billit.KEYCHAIN_VARIABLE, None)
            plist = Path(folder) / "app.plist"
            with self.assertRaises(ValueError):
                docs.keychain_entry(plist)
            plist.write_bytes(plistlib.dumps({"EnvironmentVariables": {docs.billit.KEYCHAIN_VARIABLE: "made/up"}}))
            self.assertEqual(docs.keychain_entry(plist), "made/up")


if __name__ == "__main__":
    unittest.main()
