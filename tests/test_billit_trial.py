import importlib.util
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "billit_trial.py"
spec = importlib.util.spec_from_file_location("billit_trial", SCRIPT)
trial = importlib.util.module_from_spec(spec)
sys.modules["billit_trial"] = trial
spec.loader.exec_module(trial)

IBAN = "BE00000000000001"
HEADER = (
    "Rekeningnummer;Munt;Datum;Omschrijving;Valuta;Bedrag;Saldo;rekeningnummer tegenpartij;"
    "Naam tegenpartij;Vrije mededeling"
)


def csv_row(day, amount, text, counterparty=""):
    return f"{IBAN};EUR;{day}/05/2026;{text};{day}/05/2026;{amount};100,00;{counterparty};;"


def item(day, amount, kind="Debet", text="SHOP TEST", number=1, **extra):
    return {
        "BankAccountTransactionID": number, "IBAN": IBAN, "TotalAmount": Decimal(amount), "TransactionType": kind,
        "ValueDate": f"2026-05-{day:02d}T00:00:00", "Description": text, **extra,
    }


def entry(day, cents, text="SHOP TEST", reference="1"):
    return trial.Entry(IBAN, date(2026, 5, day), cents, "", text, reference)


class BillitTrialTests(unittest.TestCase):
    def test_sign_comes_from_the_transaction_type(self):
        self.assertEqual(trial.billit_entry(item(4, "12.35")).cents, -1235)
        self.assertEqual(trial.billit_entry(item(4, "12.35", "Credit")).cents, 1235)
        self.assertIn("MEMO TEST", trial.billit_entry(item(4, "12.35", Note="MEMO TEST")).text)
        with self.assertRaises(trial.TrialError):
            trial.billit_entry(item(4, "12.35", "Other"))

    def test_overlapping_exports_count_once_but_equal_payments_stay(self):
        rows = [csv_row("06", "-2,00", "COFFEE TEST"), csv_row("06", "-2,00", "COFFEE TEST")]
        with tempfile.TemporaryDirectory() as folder:
            paths = [Path(folder) / "a.csv", Path(folder) / "b.csv"]
            paths[0].write_text("\n".join([HEADER, *rows]) + "\n")
            paths[1].write_text("\n".join([HEADER, csv_row("07", "5,00", "REFUND TEST"), *rows]) + "\n")
            entries = trial.csv_entries(paths)
        self.assertEqual(sorted(e.cents for e in entries), [-200, -200, 500])

    def test_match_prefers_the_same_day_and_pairs_equal_amounts_by_text(self):
        ours = [entry(4, -500, "BAKERY TEST"), entry(4, -500, "GARAGE TEST"), entry(10, -700)]
        theirs = [entry(4, -500, "GARAGE TEST"), entry(4, -500, "BAKERY TEST"), entry(12, -700), entry(20, -900)]
        pairs, only_ours, only_theirs = trial.match(ours, theirs)
        self.assertEqual(len(pairs), 3)
        self.assertTrue(all(a.text == b.text for a, b in pairs))
        self.assertEqual(only_ours, [])
        self.assertEqual([e.cents for e in only_theirs], [-900])

    def test_report_finds_missing_ones_and_hides_details(self):
        ours = [entry(1, -100), entry(15, -500, "PRIVATE NAME"), entry(16, -600), entry(30, -100)]
        theirs = [entry(1, -100), entry(16, -600), entry(30, -100)]
        report = "\n".join(trial.compare(ours, theirs))
        self.assertIn("In both: 1", report)
        self.assertIn("Only in the CSV: 1", report)
        self.assertNotIn("PRIVATE", report)
        self.assertNotIn(IBAN, report)
        self.assertIn("PRIVATE NAME", "\n".join(trial.compare(ours, theirs, show=True)))

    def test_warns_when_billit_starts_late_or_stops_early(self):
        ours = [entry(day, -100 - day) for day in range(1, 31)]
        report = "\n".join(trial.compare(ours, ours[8:20]))
        self.assertIn("Billit lacks 18 more CSV transactions", report)
        report = "\n".join(trial.compare(ours, ours[:3]))
        self.assertIn("too short a period", report)
        self.assertIn("Billit lacks 27 more CSV transactions", report)
        self.assertNotIn("WARNING", "\n".join(trial.compare(ours, ours)))

    def test_reports_an_account_billit_does_not_have(self):
        self.assertIn("no transactions", "\n".join(trial.compare([entry(1, -100)], [])))

    def test_fetch_reads_every_page_also_when_the_server_caps_them(self):
        stored = [item(4, "1.00", number=n) for n in range(120)]
        asked = []

        def get(url):
            query = parse_qs(urlparse(url).query)
            asked.append(query)
            skip = int(query["$skip"][0])
            return {"Items": stored[skip:skip + 50]}

        self.assertEqual(trial.fetch_transactions(get, date(2026, 5, 1)), stored)
        self.assertEqual(asked[0]["$filter"], ["ValueDate ge DateTime'2026-05-01'"])

    def test_the_key_never_goes_to_another_address(self):
        with self.assertRaises(trial.TrialError):
            trial.billit_get("made-up-key")("https://example.com/v1/x")
        self.assertIsNone(trial._NoRedirects().redirect_request(None, None, 302, "", {}, "https://example.com"))

    def test_keychain_entry_is_the_key_or_a_login(self):
        self.assertEqual(trial.parse_login("made-up-key"), ("made-up-key", None))
        self.assertEqual(trial.parse_login('{"key": "made-up-key", "party": "12"}'), ("made-up-key", 12))
        with self.assertRaises(trial.TrialError) as caught:
            trial.parse_login('{"secret": "made-up-key"}')
        self.assertNotIn("made-up-key", str(caught.exception))

    def test_company_must_be_chosen_when_there_are_several(self):
        two = {"Companies": [{"PartyID": 1}, {"PartyID": 2}]}
        with self.assertRaises(trial.TrialError):
            trial.choose_party(two, None)
        self.assertEqual(trial.choose_party(two, 2), 2)
        self.assertEqual(trial.choose_party({"Companies": [{"PartyID": 7}]}, None), 7)


if __name__ == "__main__":
    unittest.main()
