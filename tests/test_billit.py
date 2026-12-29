import json
import os
import tempfile
import unittest
import urllib.error
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from backend.pfm import core
from backend.pfm.core import billit
from backend.pfm.core.database import connect
from backend.pfm.core.describe import summarize
from backend.pfm.core.statements import _link_settlement
from backend.pfm.server import create_app

IBAN = "BE00000000000001"
PEER = "BE00000000000009"
HEADER = (
    "Rekeningnummer;Munt;Datum;Omschrijving;Valuta;Bedrag;Saldo;rekeningnummer tegenpartij;"
    "Naam tegenpartij;Vrije mededeling"
)


def csv_file(*rows):
    """Rows are (booking day, value day, cents, balance cents, text), newest first; the days are in May 2026."""
    def money(cents):
        return f"{cents / 100:.2f}".replace(".", ",")
    lines = [
        f"{IBAN};EUR;{booked:02d}/05/2026;{text};{valued:02d}/05/2026;{money(cents)};{money(balance)};{PEER};Shop Test;"
        for booked, valued, cents, balance, text in rows
    ]
    return ("\n".join([HEADER, *lines]) + "\n").encode()


def item(number, day, cents, **extra):
    return {
        "BankAccountTransactionID": number, "IBAN": IBAN, "TotalAmount": Decimal(abs(cents)) / 100,
        "TransactionType": "Credit" if cents > 0 else "Debet", "ValueDate": f"2026-05-{day:02d}T00:00:00",
        "Currency": "EUR", "IBANCounterParty": PEER, "NameCounterParty": "Shop Test", "Note": f"note {number}", **extra,
    }


FIRST = csv_file((8, 8, -500, 9000, "COFFEE"), (8, 8, -500, 9500, "COFFEE"), (6, 7, 1000, 10000, "REFUND"))
FIRST_ITEMS = [item(1, 7, 1000), item(2, 8, -500), item(3, 8, -500)]


class FetchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        clean = {key: value for key, value in os.environ.items() if not key.startswith("PFM_")}
        environment = patch.dict(os.environ, clean, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.database = Path(folder.name) / "finance.sqlite3"
        core.initialize(self.database)
        self.staging = {}

    def import_csv(self, contents):
        token = core.stage_import(self.database, "x.csv", contents, self.staging)["token"]
        return core.commit_import(self.database, token, "business", self.staging)

    def stage(self, items):
        def get(url):
            query = parse_qs(urlparse(url).query)
            since, skip = query["$filter"][0].split("'")[1], int(query["$skip"][0])
            return {"Items": [i for i in items if i["ValueDate"][:10] >= since][skip:skip + 2]}
        return core.stage_fetched(self.database, self.staging, get=get, today=date(2026, 5, 20))

    def fetch(self, items):
        return [
            core.commit_import(self.database, preview["token"], "business", self.staging)
            for preview in self.stage(items)["previews"]
        ]

    def rows(self):
        with connect(self.database) as db:
            return db.execute(
                "SELECT t.*, c.name AS category FROM transactions t JOIN categories c ON c.id = t.category_id "
                "ORDER BY t.booking_date, t.amount_cents, t.id"
            ).fetchall()

    def overview(self):
        return core.account_overview(self.database)[0]

    def balances(self, *days):
        history = core.balance_history(self.database, "business", "2026-05", None, today=date(2026, 5, 20))["points"]
        return [point["balance"] for point in history if int(point["date"][-2:]) in days]

    def test_only_new_transactions_are_staged_and_their_balances_follow_the_export(self):
        self.import_csv(FIRST)
        items = [*FIRST_ITEMS, item(4, 11, -250), item(5, 12, 2000)]
        staged = self.stage(items)
        [preview] = staged["previews"]
        self.assertEqual((preview["new_count"], preview["duplicate_count"]), (2, 3))
        self.assertEqual(preview["preview"][0]["merchant"], "Shop Test")
        self.assertEqual(len(self.rows()), 3)  # nothing is stored before the commit
        core.commit_import(self.database, preview["token"], "business", self.staging)
        self.assertEqual([row["balance_cents"] for row in self.rows()][-2:], [8750, 10750])
        self.assertEqual(self.overview()["latest_balance"], "107.50")
        self.assertEqual(self.overview()["balance_check"], {"gaps": [], "unchecked": 0})

    def test_an_equal_extra_payment_is_new(self):
        self.import_csv(FIRST)
        [preview] = self.stage([*FIRST_ITEMS, item(4, 8, -500)])["previews"]
        self.assertEqual(preview["new_count"], 1)

    def test_a_payment_that_billit_has_through_two_links_counts_once(self):
        self.import_csv(FIRST)
        coda, psd2 = {"ExternalProviderTC": "Coda"}, {"ExternalProviderTC": "PSD2"}
        old = [{**entry, **coda} for entry in FIRST_ITEMS]
        # Known from the CSV, and doubled in Billit.
        self.assertEqual(self.stage([*old, item(9, 8, -500, **psd2)])["previews"], [])
        # New: first through one link only, then doubled, then a real second one.
        self.assertEqual(self.fetch([*old, item(10, 11, -250, **psd2)])[0]["imported"], 1)
        doubled = [*old, item(10, 11, -250, **psd2), item(11, 11, -250, **coda)]
        self.assertEqual(self.stage(doubled)["previews"], [])
        self.assertEqual(self.fetch([*doubled, item(12, 11, -250, **coda)])[0]["imported"], 1)
        self.assertEqual(self.overview()["latest_balance"], "85.00")
        both_new = [*doubled, item(12, 11, -250, **coda), item(13, 12, -100, **coda), item(14, 12, -100, **psd2)]
        self.assertEqual(self.stage(both_new)["previews"][0]["new_count"], 1)

    def test_two_links_with_equal_payments_to_different_payees_keep_both(self):
        self.import_csv(FIRST)
        coda = item(4, 11, -500, ExternalProviderTC="Coda", IBANCounterParty="ALPHA1", NameCounterParty="Alpha")
        psd2 = item(5, 11, -500, ExternalProviderTC="PSD2", IBANCounterParty="BETA1", NameCounterParty="Beta")
        self.assertEqual(self.fetch([*FIRST_ITEMS, coda, psd2])[0]["imported"], 2)
        later = item(6, 11, -500, ExternalProviderTC="Coda", IBANCounterParty="BETA1", NameCounterParty="Beta")
        self.assertEqual(self.stage([*FIRST_ITEMS, coda, psd2, later])["previews"], [])
        # A collective payment: one link names the account itself as the other side.
        whole = item(7, 12, -900, ExternalProviderTC="Coda", IBANCounterParty="ALPHA1", NameCounterParty="Alpha")
        double = item(8, 12, -900, ExternalProviderTC="PSD2", IBANCounterParty=IBAN, NameCounterParty="Me")
        self.assertEqual(self.stage([*FIRST_ITEMS, coda, psd2, whole, double])["previews"][0]["new_count"], 1)

    def test_fetching_again_adds_nothing(self):
        self.import_csv(FIRST)
        items = [*FIRST_ITEMS, item(4, 11, -250)]
        self.fetch(items)
        again = self.stage(items)
        self.assertEqual(again["previews"], [])
        self.assertEqual(again["accounts"][0]["new_count"], 0)

    def test_a_late_lower_date_keeps_the_balances_connected(self):
        self.import_csv(FIRST)
        self.fetch([*FIRST_ITEMS, item(4, 14, -250)])
        self.fetch([*FIRST_ITEMS, item(4, 14, -250), item(5, 12, 2000)])
        self.assertEqual(self.overview()["latest_balance"], "107.50")
        self.assertEqual(self.overview()["balance_check"]["gaps"], [])
        history = core.balance_history(self.database, "business", "2026-05", None, today=date(2026, 5, 20))["points"]
        self.assertEqual({p["date"][-2:]: p["balance"] for p in history if p["date"][-2:] in ("08", "12", "14")},
                         {"08": "90.00", "12": "110.00", "14": "107.50"})

    def test_a_csv_takes_the_place_of_fetched_transactions_and_keeps_what_the_owner_did(self):
        self.import_csv(FIRST)
        self.fetch([*FIRST_ITEMS, item(4, 11, -250), item(5, 12, 2000)])
        fetched = next(row for row in self.rows() if row["amount_cents"] == -250)
        with connect(self.database) as db:
            category = db.execute(
                "INSERT INTO categories(account_type, name) VALUES ('business', 'Office Test')").lastrowid
            db.execute("UPDATE transactions SET note = 'mine', category_id = ?, category_source = 'manual' WHERE id = ?",
                       (category, fetched["id"]))
        result = self.import_csv(csv_file(
            (12, 12, -100, 10650, "NOT FETCHED"), (12, 12, 2000, 10750, "SALE"), (9, 11, -250, 8750, "LUNCH"),
            (8, 8, -500, 9000, "COFFEE"),
        ))
        self.assertEqual((result["imported"], result["taken_over"], result["duplicates_skipped"]), (1, 2, 1))
        self.assertNotIn("unconfirmed", result)
        self.assertEqual(len(self.rows()), 6)
        lunch = next(row for row in self.rows() if row["amount_cents"] == -250)
        self.assertEqual((lunch["id"], lunch["booking_date"], lunch["balance_cents"]), (fetched["id"], "2026-05-09", 8750))
        self.assertEqual((lunch["note"], lunch["category"]), ("mine", "Office Test"))
        self.assertEqual(json.loads(lunch["source_json"])["Omschrijving"], "LUNCH")
        self.assertEqual(self.overview()["latest_balance"], "106.50")
        self.assertEqual(self.overview()["balance_check"], {"gaps": [], "unchecked": 0})
        # Billit still has them; they are recognized as rows of the export now.
        self.assertEqual(self.stage([*FIRST_ITEMS, item(4, 11, -250), item(5, 12, 2000), item(6, 12, -100)])["previews"], [])

    def test_fetched_transactions_after_the_csv_continue_from_it(self):
        self.import_csv(FIRST)
        self.fetch([*FIRST_ITEMS, item(4, 11, -250), item(5, 12, 2000)])
        self.import_csv(csv_file((11, 11, -100, 8650, "NOT FETCHED"), (11, 11, -250, 8750, "LUNCH")))
        self.assertEqual(self.overview()["latest_balance"], "106.50")
        self.assertEqual(self.overview()["balance_check"]["gaps"], [])

    def test_warns_about_a_fetched_transaction_the_csv_does_not_have(self):
        self.import_csv(FIRST)
        self.fetch([*FIRST_ITEMS, item(4, 11, -250)])
        result = self.import_csv(csv_file((14, 14, -100, 8650, "LATER"), (9, 9, -250, 8750, "OTHER VALUE DATE")))
        self.assertEqual(result["unconfirmed"], 1)

    def test_leaves_out_what_the_export_should_have_had(self):
        self.import_csv(FIRST)
        staged = self.stage([*FIRST_ITEMS, item(9, 6, -777)])
        self.assertEqual(staged["previews"], [])
        self.assertEqual(staged["accounts"][0]["left_out"], 1)

    def test_a_bank_that_books_after_the_value_date(self):
        # This bank booked one 4 days after its value date, so an unknown one from 3 days before the end is new.
        self.import_csv(csv_file((8, 8, -500, 9000, "COFFEE"), (7, 3, -500, 9500, "SLOW")))
        items = [item(1, 3, -500), item(2, 8, -500), item(3, 5, -250), item(4, 2, -777)]
        staged = self.stage(items)
        self.assertEqual((staged["accounts"][0]["new_count"], staged["accounts"][0]["left_out"]), (1, 1))
        core.commit_import(self.database, staged["previews"][0]["token"], "business", self.staging)
        late = next(row for row in self.rows() if row["amount_cents"] == -250)
        self.assertEqual((late["booking_date"], late["value_date"], late["balance_cents"]), ("2026-05-08", "2026-05-05", 8750))
        # A CSV that ends too soon to have it gives no false warning; the one that has it takes over.
        self.assertNotIn("unconfirmed", self.import_csv(csv_file((9, 9, -100, 8900, "OTHER"))))
        self.assertEqual(self.overview()["latest_balance"], "86.50")
        self.assertEqual(self.import_csv(csv_file((10, 5, -250, 8650, "LATE")))["taken_over"], 1)
        self.assertEqual(self.overview()["balance_check"]["gaps"], [])

    def test_a_csv_that_starts_after_the_fetched_ones_already_includes_them(self):
        self.import_csv(FIRST)
        self.fetch([*FIRST_ITEMS, item(4, 11, -250), item(5, 12, 2000), item(6, 14, -100)])
        self.assertEqual(self.overview()["latest_balance"], "106.50")
        self.import_csv(csv_file((14, 14, -100, 10550, "D"), (13, 13, -100, 10650, "C")))
        self.assertEqual(self.overview()["latest_balance"], "105.50")
        self.assertEqual(self.overview()["balance_check"]["gaps"], [])
        self.assertEqual(self.balances(8, 11, 12, 13, 14), ["90.00", "87.50", "107.50", "106.50", "105.50"])
        self.fetch([*FIRST_ITEMS, item(4, 11, -250), item(5, 12, 2000), item(6, 14, -100), item(7, 15, 300)])
        self.assertEqual(self.overview()["latest_balance"], "108.50")
        # Without the second CSV everything fetched continues from the first again.
        second = next(i for i in core.import_history(self.database, "business") if i["filename"] == "x.csv")
        core.undo_import(self.database, second["id"])
        self.assertEqual(self.overview()["latest_balance"], "110.50")

    def test_a_gap_is_filled_by_what_adds_up_when_the_value_date_is_later(self):
        self.import_csv(FIRST)
        self.fetch([*FIRST_ITEMS, item(4, 11, -250), item(5, 14, 2000)])
        # Booked on 12 May with value date 14 May, so before this CSV, which opens at 107.50.
        self.import_csv(csv_file((13, 13, -100, 10650, "C")))
        self.assertEqual(self.overview()["latest_balance"], "106.50")
        self.assertEqual(self.balances(11, 12, 13), ["87.50", "107.50", "106.50"])

    def test_continues_after_a_csv_that_ends_with_a_late_booked_row(self):
        self.import_csv(csv_file((7, 7, -100, 8900, "LATE"), (8, 8, -500, 9000, "COFFEE")))
        self.fetch([item(1, 7, -100), item(2, 8, -500), item(3, 11, -250)])
        self.assertEqual(self.overview()["latest_balance"], "86.50")

    def test_equal_payments_to_different_payees_stay_apart(self):
        def two(first, second):
            lines = csv_file((11, 11, -500, 8000, "ONE"), (11, 11, -500, 8500, "TWO")).decode().split("\n")
            for number, name in ((1, first), (2, second)):
                lines[number] = lines[number].replace(PEER, name * 3).replace("Shop Test", name)
            return lines
        alpha = item(4, 11, -500, IBANCounterParty="ALPHA" * 3, NameCounterParty="ALPHA")
        beta = item(5, 11, -500, IBANCounterParty="BETA" * 3, NameCounterParty="BETA")
        self.import_csv(FIRST)
        # A CSV with only Beta: Alpha is the new one.
        lines = two("BETA", "BETA")
        only_beta = "\n".join([lines[0], lines[2], ""]).encode()
        self.import_csv(only_beta)
        self.fetch([*FIRST_ITEMS, alpha, beta])
        names = lambda: sorted(row["merchant"] for row in self.rows() if row["booking_date"] == "2026-05-11")
        self.assertEqual(names(), ["ALPHA", "BETA"])
        for imported in core.import_history(self.database, "business")[:2]:
            core.undo_import(self.database, imported["id"])
        # Both fetched, a note on Alpha, and a CSV in the other order.
        self.fetch([*FIRST_ITEMS, alpha, beta])
        with connect(self.database) as db:
            db.execute("UPDATE transactions SET note = 'mine' WHERE merchant = 'ALPHA'")
        self.import_csv("\n".join(two("BETA", "ALPHA")).encode())
        self.assertEqual(names(), ["ALPHA", "BETA"])
        self.assertEqual([row["merchant"] for row in self.rows() if row["note"]], ["ALPHA"])

    def test_a_belfius_csv_without_a_final_balance_chains_over_the_fetched_ones(self):
        def belfius(*rows, saldo=""):
            head = [f"Laatste saldo;{saldo}", "Datum/uur van het laatste saldo;08/05/2026 10:00:00",
                    "Boekingsdatum tot en met;08/05/2026"] if saldo else []
            columns = ("Rekening;Boekingsdatum;Rekeninguittrekselnummer;Transactienummer;Rekening tegenpartij;"
                       "Naam tegenpartij bevat;Straat en nummer;Postcode en gemeente;Transactie;Valutadatum;Bedrag;"
                       "Devies;BIC;Landcode;Mededelingen")
            lines = [f"{IBAN};{booked:02d}/05/2026;;;{PEER};Shop Test;;;{text};{valued:02d}/05/2026;{amount};EUR;;;"
                     for booked, valued, amount, text in rows]
            return ("\n".join([*head, columns, *lines]) + "\n").encode()

        self.import_csv(belfius((8, 8, "-5,00", "A"), (8, 4, "10,00", "B"), saldo="90,00 EUR"))
        known = [item(1, 8, -500), item(2, 4, 1000)]
        self.fetch([*known, item(3, 9, -250), item(4, 7, 2000)])
        self.assertEqual(self.overview()["latest_balance"], "107.50")
        # The one valued on the 7th was booked on the 12th: it is in this CSV, the one of the 9th came before it.
        result = self.import_csv(belfius((12, 7, "20,00", "D"), (11, 11, "-1,00", "C")))
        self.assertEqual((result["imported"], result["taken_over"]), (1, 1))
        self.assertEqual(self.overview()["latest_balance"], "106.50")
        self.assertEqual(self.overview()["balance_check"]["gaps"], [])

    def test_a_second_fetch_can_bring_an_earlier_value_date(self):
        self.import_csv(csv_file((8, 8, -500, 9000, "COFFEE"), (7, 3, -500, 9500, "SLOW")))
        known = [item(1, 3, -500), item(2, 8, -500)]
        self.fetch([*known, item(3, 8, -1000, NameCounterParty="Other")])
        self.fetch([*known, item(3, 8, -1000, NameCounterParty="Other"), item(4, 6, -200)])
        self.assertEqual(self.overview()["latest_balance"], "78.00")
        self.assertEqual(self.balances(8, 9), ["78.00", "78.00"])

    def test_texts_read_like_the_banks_exports(self):
        def row(note, name="", amount=-500, link="BillitPSD2", details="", number=""):
            fields = {"Note": note, "NameCounterParty": name, "Description": details, "IBANCounterParty": number}
            made = billit.export_row(item(1, 8, amount, ExternalProviderTC=link, **fields))
            texts = made["Naam tegenpartij"], made["Omschrijving"], made["Vrije mededeling"]
            return summarize(*texts, "KBC")[0], made["Vrije mededeling"], made["Omschrijving"]

        card = "TEST CAFE BE9000 GENT Payment with Kate Wallet via Debit Mastercard 07-05-2026 at 11.55 time 5000 00XX XXXX 0000"
        self.assertEqual(row(card)[0], "Test Cafe")
        cash = "Cash withdrawal via Bancontact CASH Teststraat Gent 07-05-2026 at 11.55 time 5000 00XX XXXX 0000 KBC Debit Card"
        self.assertEqual(row(cash)[0], "Cash withdrawal")
        sent = "A TESTER Sending money instantly BE00 0000 0000 0000 BIC: TESTBEBBXXX Pocket money 09.03 KBC Mobile"
        self.assertEqual(row(sent, "A TESTER")[:2], ("A Tester", "Pocket money"))
        standing = "A TESTER Standing order BE00 0000 0000 0000 BIC: TESTBEB2 SAVING"
        self.assertEqual(row(standing, "A TESTER")[1], "SAVING")
        self.assertIn("OVERSCHRIJVING VAN", row(sent, "A TESTER", 500)[2])
        coda = row("RC", "A TESTER", link="Coda", details="A TESTER 9000 GENT", number="BE00000000000000")
        self.assertEqual(coda[1], "RC")
        self.assertIn("BE00 0000 0000 0000", coda[2])
        shop = "5000000000000000" + "5" + "000000000001" + "070526" + "1155" + "0" + "TEST SHOPGENT " + "0" * 30 + "EUR000"
        self.assertEqual(row(shop, link="Coda")[0], "Test Shopgent")
        belfius = "Rent, INSTANT STORTING VAN BE00 0000 0000 0000 A TESTER Rent REF. : 000 VAL. 08-05"
        self.assertEqual(row(belfius, "A TESTER")[1], "Rent")
        self.assertEqual(row("Something new")[2], "Something new")

    def test_a_fetched_settlement_is_replaced_by_its_card_statement(self):
        self.import_csv(FIRST)
        for number, note in enumerate(("KBC Credit Card Settlement 12 5000 00XX XXXX 4321", "5000000000004321 12")):
            with self.subTest(note):
                self.fetch([*FIRST_ITEMS, item(20 + number, 11 + number, -3000 - number, Note=note, Description="",
                                               NameCounterParty="", IBANCounterParty="")])
                with connect(self.database) as db:
                    account = db.execute(
                        "INSERT INTO accounts(iban, bank, account_type, kind, created_at) VALUES (?, 'KBC', 'business', 'card', '')",
                        (f"KBC-CARD-{number}-4321",)).lastrowid
                    statement = db.execute(
                        "INSERT INTO card_statements(account_id, statement_key, debit_date) VALUES (?, 'x', ?)",
                        (account, f"2026-05-{11 + number}")).lastrowid
                    row = db.execute("SELECT * FROM transactions WHERE fingerprint = ?", (f"billit:{20 + number}",)).fetchone()
                    linked = _link_settlement(db, {"id": statement, "account_type": "business", "bank": "KBC",
                                              "card": "4321", "debit_date": f"2026-05-{11 + number}"}, row["amount_cents"])
                self.assertTrue(linked)

    def test_a_fetched_belfius_settlement_is_replaced_by_its_card_statement(self):
        self.import_csv(FIRST)
        note = "VISA REF 12, VISA AFREKENING NUMMER 12 REF. : 000 VAL. 11-05"
        self.fetch([*FIRST_ITEMS, item(20, 11, -3000, Note=note, Description="", NameCounterParty="", IBANCounterParty="")])
        for stored in ("VISA AFREKENING NUMMER 12 REF. : 000 VAL. 11-05", "VISA REF 12"):  # the second: as first stored
            with self.subTest(stored), connect(self.database) as db:
                if stored == "VISA REF 12":
                    db.execute("UPDATE transactions SET description = ?, replaced_by_statement_id = NULL "
                               "WHERE fingerprint = 'billit:20'", (stored,))
                row = db.execute("SELECT * FROM transactions WHERE fingerprint = 'billit:20'").fetchone()
                self.assertEqual(row["description"], stored)
                account = db.execute(
                    "INSERT INTO accounts(iban, bank, account_type, kind, created_at) VALUES (?, 'Belfius', 'business', 'card', '')",
                    (f"CARD-{stored}",)).lastrowid
                statement = db.execute(
                    "INSERT INTO card_statements(account_id, statement_key, debit_date) VALUES (?, 'x', '2026-05-11')",
                    (account,)).lastrowid
                self.assertTrue(_link_settlement(db, {"id": statement, "account_type": "business", "bank": "Belfius",
                                                      "card": "0000", "debit_date": "2026-05-11"}, row["amount_cents"]))

    def test_a_dropped_connection_is_tried_once_more_but_a_refusal_is_not(self):
        address = billit.API + billit.PATHS[0]
        for error, calls in ((TimeoutError(), 2), (urllib.error.HTTPError(address, 401, "", {}, None), 1)):
            with patch("urllib.request.OpenerDirector.open", side_effect=error) as opened:
                with self.assertRaises(billit.BillitError):
                    billit.client("key")(address)
                self.assertEqual(opened.call_count, calls)

    def test_undo_removes_the_fetched_ones_only(self):
        self.import_csv(FIRST)
        self.fetch([*FIRST_ITEMS, item(4, 11, -250)])
        newest = core.import_history(self.database, "business")[0]
        self.assertEqual(newest["filename"], "Billit 2026-05-20")
        self.assertEqual(core.undo_import(self.database, newest["id"])["removed_transactions"], 1)
        self.assertEqual(self.overview()["latest_balance"], "90.00")

    def test_a_removed_fetched_transaction_stays_removed(self):
        self.import_csv(FIRST)
        items = [*FIRST_ITEMS, item(4, 11, -250)]
        self.fetch(items)
        with connect(self.database) as db:
            db.execute("UPDATE transactions SET deleted_at = 'x' WHERE amount_cents = -250")
        self.assertEqual(self.stage(items)["previews"], [])
        self.import_csv(csv_file((11, 11, -250, 8750, "LUNCH")))
        self.assertEqual(sum(row["deleted_at"] is None for row in self.rows()), 3)

    def test_needs_an_export_first_and_a_linked_account(self):
        with self.assertRaisesRegex(ValueError, "Import a CSV"):
            self.stage(FIRST_ITEMS)
        self.import_csv(FIRST)
        with self.assertRaisesRegex(ValueError, "bank link"):
            self.stage([item(1, 9, 100, IBAN="BE00000000000077")])

    def test_endpoints(self):
        client = TestClient(create_app(self.database))
        self.assertEqual(client.get("/api/import/billit").json(), {"available": False})
        json_header = {"content-type": "application/json"}
        self.assertEqual(client.post("/api/import/billit", headers=json_header).status_code, 409)
        self.import_csv(FIRST)
        with patch.dict(os.environ, {billit.KEYCHAIN_VARIABLE: "made-up"}), \
                patch.object(billit, "connect_billit", side_effect=billit.BillitError("No key.")):
            self.assertEqual(client.get("/api/import/billit").json(), {"available": True})
            answer = client.post("/api/import/billit", headers=json_header)
        self.assertEqual((answer.status_code, answer.json()["detail"]), (400, "No key."))


class ClientTests(unittest.TestCase):
    def test_rows_keep_sign_and_refuse_what_they_cannot_read(self):
        self.assertEqual(billit.export_row(item(1, 4, -1235))["Bedrag"], "-12,35")
        self.assertEqual(billit.amount_cents(item(1, 4, 1235)), 1235)
        for broken in ({"TransactionType": "Other"}, {"ValueDate": None}, {"TotalAmount": None}, {"Currency": "USD"}):
            with self.assertRaises(billit.BillitError):
                billit.export_row(item(1, 4, -1235, **broken))

    def test_reads_every_page_once(self):
        stored = [item(n, 4, -100) for n in range(1, 121)]

        def get(url):
            skip = int(parse_qs(urlparse(url).query)["$skip"][0])
            return {"Items": stored[skip:skip + 50]}

        self.assertEqual(billit.fetch_transactions(get, date(2026, 5, 1)), stored)

    def test_the_key_only_goes_to_the_known_addresses(self):
        get = billit.client("made-up-key")
        for url in ("https://example.com/v1/financialTransactions", billit.API + "/v1/orders", billit.API + ".example.com/"):
            with self.assertRaises(billit.BillitError):
                get(url)
        self.assertIsNone(billit._NoRedirects().redirect_request(None, None, 302, "", {}, "https://example.com"))

    def test_keychain_entry_is_the_key_or_a_login(self):
        self.assertEqual(billit.parse_login("made-up-key"), ("made-up-key", None))
        self.assertEqual(billit.parse_login('{"key": "made-up-key", "party": "12"}'), ("made-up-key", 12))
        with self.assertRaises(billit.BillitError) as caught:
            billit.parse_login('{"secret": "made-up-key"}')
        self.assertNotIn("made-up-key", str(caught.exception))

    def test_company_must_be_clear(self):
        two = {"Companies": [{"PartyID": 1}, {"PartyID": 2}]}
        with self.assertRaises(billit.BillitError):
            billit.choose_party(two)
        self.assertEqual(billit.choose_party(two, 2), 2)


if __name__ == "__main__":
    unittest.main()
