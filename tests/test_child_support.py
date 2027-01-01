import io
import sqlite3
import unittest
import zipfile
from contextlib import closing
from datetime import date
from importlib import import_module
from unittest.mock import patch

from backend.pfm import core
from backend.pfm.core.child_support import (
    _estimated,
    _indexed_cents,
    _trend,
    month_key,
    month_number,
    parse_health_index,
)
from backend.pfm.core.database import format_money
from tests.test_core import make_csv, transaction
from tests.test_forecast import PERSONAL, TODAY, ForecastFixture

# core.child_support is the endpoint function and shadows this module in the package namespace,
# so a patch target spelled "backend.pfm.core.child_support" would resolve to the function.
CHILD_SUPPORT = import_module("backend.pfm.core.child_support")

# A made-up slice of Statbel's pipe-delimited file: several base years, a missing value, CRLF and a BOM.
STATBEL_FIXTURE = (
    "\ufeffNM_YR|NM_MTH|MS_CPI_IDX|MS_CPI_INFL|MS_WT_CPI|MS_HLTH_IDX|_FREQ_|NM_BASE_YR|MS_SMOOTH_IDX\r\n"
    "2026|1|143.00000000|.|1000|142.60000000|M|2013|141.50000000\r\n"
    "2026|2|143.50000000|0.30%|1000|143.10000000|M|2013|142.30000000\r\n"
    "2026|2|105.00000000|5.09%|1000|104.68000000|M|2025|102.25000000\r\n"
    "2026|3|144.00000000|.|1000|.|M|2013|.\r\n"
)


def statbel_zip(text: str = STATBEL_FIXTURE) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("CPI All base years.txt", text)
    return buffer.getvalue()


def download(payload: bytes):
    """Mock a successful Statbel download; the transport itself is never touched."""
    return patch.object(CHILD_SUPPORT, "_download", return_value=payload)


def failed_download(error: BaseException):
    return patch.object(CHILD_SUPPORT, "_download", side_effect=error)


class ChildSupportFixture(ForecastFixture):
    """A payee with a base and health index figures, as the endpoints show them."""

    def setUp(self):
        super().setUp()
        self.payee = core.add_payee(self.database, "Co-parent")
        for month, value in {
            "2025-09": 111.00, "2025-12": 110.00, "2026-01": 110.50, "2026-02": 111.00,
            "2026-03": 111.50, "2026-04": 112.00, "2026-05": 112.50, "2026-06": 113.00,
            "2026-07": 113.50, "2026-08": 114.00, "2026-09": 114.50,
        }.items():
            core.set_health_index(self.database, month, value)

    def base(self, payee_id=None, start="2026-01", amount="250,00", reference=None, note=""):
        return core.add_base(self.database, start, {payee_id or self.payee["id"]: amount}, reference, note)

    def schedule(self, **params):
        return core.child_support(self.database, today=TODAY, **params)

    def month(self, key):
        return next(row for row in self.schedule()["months"] if row["month"] == key)


class FormulaTests(unittest.TestCase):
    def test_rounds_to_the_cent_half_up(self):
        self.assertEqual(_indexed_cents(25000, 110.0, 110.0), 25000)
        self.assertEqual(_indexed_cents(25000, 110.5, 110.0), 25114)  # 25113.6363
        self.assertEqual(_indexed_cents(105, 100.5, 100.0), 106)  # 105.525 rounds up
        self.assertEqual(_indexed_cents(5, 100.5, 100.0), 5)  # 5.025 rounds down

    def test_month_helpers(self):
        self.assertEqual(month_number("2026-01"), 2026 * 12)
        self.assertEqual(month_key(month_number("2026-01") - 1), "2025-12")


class StatbelTests(ChildSupportFixture):
    def test_parses_only_the_health_index_of_base_2013(self):
        self.assertEqual(parse_health_index(STATBEL_FIXTURE), {"2026-01": 142.6, "2026-02": 143.1})

    def test_a_changed_format_or_empty_result_raises(self):
        for text in ("", "\ufeffOTHER|COLUMNS\r\n", "NM_YR|NM_MTH|MS_HLTH_IDX|NM_BASE_YR\r\n2026|1|100|2025\r\n"):
            with self.subTest(text=text[:30]):
                with self.assertRaises(ValueError):
                    parse_health_index(text)

    def test_refresh_upserts_and_replaces_a_manual_figure(self):
        core.set_health_index(self.database, "2026-01", 999.0)  # a wrong figure typed in by hand
        payload = statbel_zip(
            "NM_YR|NM_MTH|MS_CPI_IDX|MS_CPI_INFL|MS_WT_CPI|MS_HLTH_IDX|_FREQ_|NM_BASE_YR|MS_SMOOTH_IDX\r\n"
            "2026|1|143.00000000|.|1000|142.60000000|M|2013|141.50000000\r\n"
            "2026|10|145.00000000|.|1000|144.40000000|M|2013|143.20000000\r\n"
        )
        with download(payload):
            result = core.refresh_health_index(self.database)
        self.assertEqual((result["added"], result["changed"]), (1, 1))
        self.assertEqual((result["latest_month"], result["latest_value"]), ("2026-10", 144.4))
        listed = {row["month"]: row for row in core.list_health_index(self.database)}
        self.assertEqual(listed["2026-01"]["value"], 142.6)  # the Statbel figure replaced the manual one
        self.assertEqual([listed[month]["source"] for month in ("2026-01", "2026-10")], ["statbel", "statbel"])

    def test_a_failed_download_writes_nothing_and_explains_how_to_continue(self):
        for cause in (
            OSError("no route to host"),
            statbel_zip("NM_YR|NM_MTH|MS_HLTH_IDX|NM_BASE_YR\r\n"),  # no base-2013 figures at all
            b"not a zip file",
        ):
            with self.subTest(cause=repr(cause)[:30]):
                patcher = download(cause) if isinstance(cause, bytes) else failed_download(cause)
                with patcher:
                    with self.assertRaises(ValueError) as error:
                        core.refresh_health_index(self.database)
                    self.assertIn("by hand", str(error.exception))
        # Never a partial write: the figures typed in earlier are all still there, all manual.
        listed = core.list_health_index(self.database)
        self.assertEqual([row["source"] for row in listed], ["manual"] * len(listed))
        self.assertEqual(len(listed), 11)

    def test_manual_entry_endpoint(self):
        saved = self.client.put("/api/health-index/2026-07", json={"value": "113,50"}).json()
        self.assertEqual((saved["month"], saved["value"], saved["source"]), ("2026-07", 113.5, "manual"))
        listed = self.client.get("/api/health-index").json()
        self.assertEqual(listed[0]["month"], "2026-09")  # newest first
        bad = (
            ("/api/health-index/2026-7", {"value": 110}), ("/api/health-index/nope", {"value": 110}),
            ("/api/health-index/2026-07", {"value": "abc"}), ("/api/health-index/2026-07", {"value": 0}),
        )
        for url, body in bad:
            with self.subTest(url=url):
                self.assertEqual(self.client.put(url, json=body).status_code, 400)


class ScheduleTests(ChildSupportFixture):
    def test_the_formula_and_the_default_reference_month(self):
        self.base()
        row = self.month("2026-02")
        self.assertEqual((row["index_month"], row["index"], row["estimated"]), ("2026-01", 110.5, False))
        payee_row = row["rows"][0]
        self.assertEqual((payee_row["state"], payee_row["amount"]), ("ok", 25114))  # 25000 * 110.5 / 110
        self.assertEqual(self.month("2026-01")["rows"][0]["amount"], 25000)  # 110 / 110

    def test_a_custom_reference_month(self):
        self.base(reference="2026-02")  # instead of the default, the month before the start
        self.assertEqual(self.month("2026-03")["rows"][0]["amount"], 25000)  # 111.00 over 111.00
        self.assertEqual(self.month("2026-01")["rows"][0]["amount"], 24775)  # 110.00 over 111.00

    def test_a_three_monthly_base_keeps_its_amount_between_indexations(self):
        core.add_base(self.database, "2026-02", {self.payee["id"]: "250,00"}, "2025-12", index_every=3)
        expected = {"2026-02": ("2026-01", 25114), "2026-03": ("2026-01", 25114), "2026-04": ("2026-01", 25114),
                    "2026-05": ("2026-04", 25455), "2026-07": ("2026-04", 25455), "2026-08": ("2026-07", 25795)}
        for key, (index_month, cents) in expected.items():
            month = self.month(key)
            self.assertEqual((month["index_month"], month["rows"][0]["amount"]), (index_month, cents), key)
        # A later base counts its own months, from its own start.
        core.add_base(self.database, "2026-06", {self.payee["id"]: "300,00"}, "2026-05", index_every=6)
        self.assertEqual(self.month("2026-05")["rows"][0]["amount"], 25455)
        self.assertEqual(self.month("2026-06")["rows"][0]["amount"], 30000)
        self.assertEqual(self.month("2026-09")["rows"][0]["amount"], 30000)
        self.assertEqual(self.month("2026-12")["index_month"], "2026-11")

    def test_payees_indexed_at_different_times_each_name_their_index_month(self):
        other = core.add_payee(self.database, "Common account")
        self.base()
        core.add_base(self.database, "2026-01", {other["id"]: "100,00"}, index_every=3)
        month = self.month("2026-03")
        self.assertEqual(month["index_month"], "2026-02")
        self.assertEqual([row["index_month"] for row in month["rows"]], ["2026-02", "2025-12"])

    def test_only_the_offered_intervals_are_accepted(self):
        for every in (0, 2, -3):
            with self.assertRaisesRegex(ValueError, "every 1, 3, 6 or 12 months"):
                core.add_base(self.database, "2026-01", {self.payee["id"]: "250,00"}, index_every=every)

    def test_bases_from_before_the_interval_stay_monthly(self):
        self.base()
        before = self.schedule()["months"]
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("ALTER TABLE child_support_bases DROP COLUMN index_every")
            db.commit()
        core.initialize(self.database)
        self.assertEqual(self.schedule()["bases"][0]["index_every"], 1)
        self.assertEqual(self.schedule()["months"], before)

    def test_base_history_the_latest_base_in_force_applies(self):
        self.base()
        second = self.base(start="2026-06", amount="260,00", note="Raise")[0]
        for month, amount in (("2026-05", 25455), ("2026-06", 26000), ("2026-07", 26116)):
            with self.subTest(month=month):
                self.assertEqual(self.month(month)["rows"][0]["amount"], amount)
        self.assertEqual(self.month("2026-07")["rows"][0]["base_id"], second["id"])

    def test_months_before_the_first_base_have_no_amount(self):
        self.base(start="2026-03")
        row = self.schedule(start="2026-02")["months"][0]  # before the default range, which starts at the base
        self.assertEqual((row["rows"][0]["state"], row["rows"][0]["amount"]), ("no_base", None))
        self.assertIsNone(row["total"])

    def test_the_trend_estimate_for_months_without_a_figure(self):
        self.base()
        values = {row["month"]: row["value"] for row in core.list_health_index(self.database)}
        trend = _trend(values)
        self.assertAlmostEqual(trend, 114.5 / 111.0 - 1)
        expected = _estimated(values, trend, "2026-10")
        self.assertEqual(expected, round(114.5 * (114.5 / 111.0) ** (1 / 12), 2))
        row = self.month("2026-11")  # the index of 2026-10 isn't published yet
        self.assertEqual((row["index_month"], row["index"], row["estimated"]), ("2026-10", expected, True))
        self.assertEqual(row["rows"][0]["amount"], _indexed_cents(25000, expected, 110.0))
        self.assertEqual(self.month("2027-09")["index"], _estimated(values, trend, "2027-08"))

    def test_without_a_trend_the_estimate_stays_flat(self):
        self.base()
        with core.connect(self.database) as db:
            db.execute("DELETE FROM health_index WHERE month = '2025-09'")  # nothing 12 months earlier
        body = self.schedule()
        self.assertIsNone(body["trend"])
        self.assertEqual(body["months"][-1]["index"], 114.5)  # the last known figure, estimated

    def test_no_index_at_all_is_a_clear_state(self):
        with core.connect(self.database) as db:
            db.execute("DELETE FROM health_index")
        self.base()
        body = self.schedule()
        self.assertEqual(body["index_state"], "index_missing")
        row = body["months"][0]
        self.assertEqual((row["index"], row["rows"][0]["state"]), (None, "index_missing"))
        self.assertEqual((row["rows"][0]["amount"], row["total"]), (None, None))

    def test_a_missing_reference_index_names_the_month(self):
        self.base(reference="2025-11")  # no figure for it
        row = self.month("2026-02")
        self.assertEqual((row["rows"][0]["state"], row["rows"][0]["missing_month"]), ("reference_missing", "2025-11"))
        self.assertIsNone(row["rows"][0]["amount"])

    def test_the_default_range_and_explicit_bounds(self):
        self.base(start="2026-03")
        body = self.schedule()
        self.assertEqual((body["start"], body["end"]), ("2026-03", "2027-12"))
        self.assertEqual([row["month"] for row in body["months"]][:2], ["2026-03", "2026-04"])
        narrow = self.schedule(start="2026-06", end="2026-07")
        self.assertEqual([row["month"] for row in narrow["months"]], ["2026-06", "2026-07"])
        for params in ({"start": "2026-6"}, {"start": "202606"}, {"start": "2026-08", "end": "2026-07"}, {"start": "x"}):
            with self.subTest(params=params):
                with self.assertRaises(ValueError):
                    self.schedule(**params)
        with core.connect(self.database) as db:
            db.execute("DELETE FROM child_support_bases")
        self.assertEqual(self.schedule()["start"], "2025-10")  # 12 months back without a base


class PayeeAndBaseEndpointTests(ChildSupportFixture):
    def test_payees_can_be_added_linked_changed_and_removed(self):
        second = self.client.post("/api/child-support/payees", json={"label": "  Common  account "}).json()
        self.assertEqual(second["label"], "Common account")
        patched = self.client.patch(
            f"/api/child-support/payees/{second['id']}", json={"label": "Shared account"}
        ).json()
        self.assertEqual(patched["label"], "Shared account")
        item = core.add_recurring(
            self.database, "personal", "Co-parent", "monthly", -250.0, "2026-01-01", today=TODAY
        )
        linked = self.client.patch(
            f"/api/child-support/payees/{self.payee['id']}", json={"recurring_item_id": item["id"]}
        ).json()
        self.assertEqual(linked["linked"]["merchant"], "Co-parent")
        cleared = self.client.patch(
            f"/api/child-support/payees/{self.payee['id']}", json={"recurring_item_id": None}
        ).json()
        self.assertIsNone(cleared["linked"])
        self.assertEqual(self.client.post(
            "/api/child-support/payees", json={"label": "x", "recurring_item_id": 99999}
        ).status_code, 404)
        self.assertEqual(self.client.patch("/api/child-support/payees/999", json={"label": "x"}).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/child-support/payees/{second['id']}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/child-support/payees/{second['id']}").status_code, 404)

    def test_only_a_confirmed_personal_item_links(self):
        ignored = core.add_recurring(
            self.database, "personal", "Gym", "monthly", -30.0, "2026-01-01", today=TODAY, kind=""
        )
        core.update_recurring(self.database, "personal", ignored["id"], {"status": "ignored"})
        self.assertEqual(self.client.post(
            "/api/child-support/payees", json={"label": "x", "recurring_item_id": ignored["id"]}
        ).status_code, 400)

    def test_a_base_is_set_for_every_payee_in_one_call(self):
        second = core.add_payee(self.database, "Common account")
        created = self.client.post("/api/child-support/bases", json={
            "start_month": "2026-01", "note": "After the agreement",
            "amounts": {self.payee["id"]: "250,00", second["id"]: 120.5},
        }).json()
        self.assertEqual([(b["label"], b["amount"], b["reference_month"], b["note"]) for b in created],
                         [("Co-parent", "250.00", "2025-12", "After the agreement"),
                          ("Common account", "120.50", "2025-12", "After the agreement")])
        self.assertEqual(self.schedule()["months"][0]["total"], 37050)
        bad = (
            {"start_month": "2026-1", "amounts": {self.payee["id"]: "250,00"}},
            {"start_month": "2026-01", "amounts": {self.payee["id"]: "0"}},
            {"start_month": "2026-01", "amounts": {self.payee["id"]: "-5"}},
            {"start_month": "2026-01", "amounts": {self.payee["id"]: "x"}},
            {"start_month": "2026-01", "amounts": {self.payee["id"]: "5"}, "reference_month": "2026-13"},
        )
        for body in bad:
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/api/child-support/bases", json=body).status_code, 400)
        self.assertEqual(self.client.post("/api/child-support/bases", json={
            "start_month": "2026-01", "amounts": {99999: "5"},  # an unknown payee id
        }).status_code, 404)
        self.assertEqual(self.client.post("/api/child-support/bases", json={
            "start_month": "2026-01", "amounts": {},  # nothing to set: rejected by the request schema
        }).status_code, 422)
        duplicate = self.client.post("/api/child-support/bases", json={
            "start_month": "2026-01", "amounts": {self.payee["id"]: "260,00"},
        })
        self.assertEqual(duplicate.status_code, 400)
        self.assertIn("already has a base", duplicate.json()["detail"])

    def test_deleting_a_base_and_a_payee(self):
        created = self.base()[0]
        self.assertEqual(len(self.schedule()["bases"]), 1)
        self.assertEqual(self.client.delete(f"/api/child-support/bases/{created['id']}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/child-support/bases/{created['id']}").status_code, 404)
        self.assertEqual(self.schedule()["bases"], [])
        self.base()
        self.client.delete(f"/api/child-support/payees/{self.payee['id']}")  # takes its bases along
        self.assertEqual(self.schedule()["bases"], [])

    def test_the_endpoint_shape(self):
        self.base()
        body = self.client.get("/api/child-support").json()
        self.assertEqual([payee["label"] for payee in body["payees"]], ["Co-parent"])
        self.assertEqual((body["latest_index_month"], body["latest_index_value"]), ("2026-09", 114.5))
        self.assertEqual(body["index_state"], "ok")


class ForecastTests(ChildSupportFixture):
    def setUp(self):
        super().setUp()
        self.item = core.add_recurring(
            self.database, "personal", "Co-parent", "monthly", -250.0, "2026-01-01",
            day_of_month=5, category_id=self.cat["personal", "Groceries"], today=TODAY,
        )

    def recurring_lines(self, month):
        return [line for line in self.lines("personal", month, "recurring") if line["detail"] == "Co-parent"]

    def expected(self, month):
        """The indexed cents the payee's base gives for a month, from the stored index figures."""
        with core.connect(self.database) as db:
            values = {row["month"]: row["value"] for row in db.execute("SELECT month, value FROM health_index")}
        figure, estimated = values.get(month_key(month_number(month) - 1)), False
        if figure is None:
            figure, estimated = _estimated(values, _trend(values), month_key(month_number(month) - 1)), True
        return _indexed_cents(25000, figure, 110.0)

    def test_a_linked_item_pays_the_indexed_amount(self):
        self.base()
        core.update_payee(self.database, self.payee["id"], {"recurring_item_id": self.item["id"]})
        for month in ("2026-11", "2026-12", "2027-01"):
            with self.subTest(month=month):
                found = self.recurring_lines(month)
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["amount"], format_money(-self.expected(month)))
        # The category, day of month and cadence stay the item's.
        line = self.recurring_lines("2026-11")[0]
        self.assertEqual((line["category"], line["date"]), ("Groceries", "2026-11-05"))

    def test_a_linked_item_keeps_the_amount_between_indexations(self):
        core.add_base(self.database, "2026-10", {self.payee["id"]: "250,00"}, "2025-12", index_every=3)
        core.update_payee(self.database, self.payee["id"], {"recurring_item_id": self.item["id"]})
        for month in ("2026-11", "2026-12"):
            self.assertEqual(self.recurring_lines(month)[0]["amount"], "-260.23")  # September's index
        self.assertEqual(self.recurring_lines("2027-01")[0]["amount"], format_money(-self.expected("2027-01")))

    def test_unlinked_payees_and_a_link_without_a_base_change_nothing(self):
        self.base()
        self.assertEqual(self.recurring_lines("2026-11")[0]["amount"], "-250.00")  # the item's own schedule
        other = core.add_payee(self.database, "Common account", self.item["id"])  # linked, but no base
        self.assertEqual(self.recurring_lines("2026-11")[0]["amount"], "-250.00")

    def test_actuals_flag_unpaid_and_differing_months(self):
        core.update_payee(self.database, self.payee["id"], {"recurring_item_id": self.item["id"]})
        self.base(start="2026-07")  # reference 2026-06; 2026-07 expects 113.00 over 113.00
        self.add(PERSONAL, "personal", "Co-parent", [(date(2026, 7, 5), -250.0), (date(2026, 8, 5), -254.0)])
        self.add(PERSONAL, "personal", "Other payment", [(date(2026, 8, 5), -300.0)])  # not the item's group
        rows = {row["month"]: row["actual"] for row in self.schedule(start="2026-06")["months"]}
        self.assertIsNone(rows["2026-06"])  # before the first base
        self.assertEqual(rows["2026-07"][0]["expected"], "250.00")
        self.assertEqual((rows["2026-07"][0]["actual"], rows["2026-07"][0]["flag"]), ("250.00", None))
        self.assertEqual((rows["2026-08"][0]["expected"], rows["2026-08"][0]["actual"]), ("251.11", "254.00"))
        self.assertEqual(rows["2026-08"][0]["flag"], "differs")  # 2.89 more than expected
        self.assertEqual((rows["2026-09"][0]["actual"], rows["2026-09"][0]["flag"]), ("0.00", "unpaid"))
        with core.connect(self.database) as db:
            db.execute("UPDATE transactions SET deleted_at = '2026-10-01' WHERE merchant = 'Co-parent'")
        rows = {row["month"]: row["actual"] for row in self.schedule()["months"]}
        self.assertEqual((rows["2026-07"][0]["flag"], rows["2026-08"][0]["flag"]), ("unpaid", "unpaid"))



class SharedPayeeTests(ChildSupportFixture):
    """A payee paid for several things: only the payments containing the item's text belong to it."""

    def setUp(self):
        super().setUp()
        payments = []
        for month in range(3, 11):
            payments += [(f"01/{month:02d}/2026", -250, "Child  support"), (f"12/{month:02d}/2026", -40, "Shared shopping")]
        rows = [
            transaction(PERSONAL, day, f"{amount},00", f"{1000 - number},00", "Co-parent", text)
            for number, (day, amount, text) in enumerate(payments)
        ]
        preview = core.stage_import(self.database, "export.csv", make_csv(list(reversed(rows))).encode(), self.staging)
        core.commit_import(self.database, preview["token"], "personal", self.staging)
        with core.connect(self.database) as db:
            db.execute("UPDATE transactions SET category_id = ?", (self.cat["personal", "Groceries"],))

    def follow(self, match_text="child SUPPORT"):
        return core.add_recurring(
            self.database, "personal", "Co-parent", "monthly", -250, "2026-03-01", day_of_month=1,
            category_id=self.cat["personal", "Groceries"], match_text=match_text, today=TODAY,
        )

    def test_the_item_follows_only_its_payments_and_the_rest_stays_in_the_baseline(self):
        self.assertEqual([(l["source"], l["amount"]) for l in self.lines("personal", "2026-11")], [("baseline", "-290.00")])
        item = self.follow()
        self.assertEqual((item["match_text"], item["last_date"], item["next_date"]), ("child SUPPORT", "2026-10-01", "2026-11-01"))
        self.assertEqual(item["history"][-1]["amount"], "-250.00")
        found = sorted((l["source"], l["amount"]) for l in self.lines("personal", "2026-11"))
        self.assertEqual(found, [("baseline", "-40.00"), ("recurring", "-250.00")])

    def test_without_a_text_it_follows_the_whole_group_and_the_text_can_change(self):
        item = self.follow("")
        self.assertEqual(item["last_date"], "2026-10-12")
        self.assertEqual([l["source"] for l in self.lines("personal", "2026-11")], ["recurring"])
        changed = core.update_recurring(self.database, "personal", item["id"], {"match_text": " Child support "}, TODAY)
        self.assertEqual((changed["match_text"], changed["last_date"]), ("Child support", "2026-10-01"))

    def test_actuals_count_only_the_matching_payments(self):
        core.add_base(self.database, "2026-09", {self.payee["id"]: 250}, "2026-08", index_every=3)
        core.update_payee(self.database, self.payee["id"], {"recurring_item_id": self.follow()["id"]})
        actual = self.month("2026-09")["actual"][0]
        self.assertEqual((actual["expected"], actual["actual"], actual["flag"]), ("250.00", "250.00", None))
        self.assertEqual(self.lines("personal", "2026-11", "recurring")[0]["amount"], "-250.00")

if __name__ == "__main__":
    unittest.main()


class ExtraTests(ChildSupportFixture):
    def setUp(self):
        super().setUp()
        self.base(start="2026-09", reference="2026-08")
        self.swimming = core.add_extra(self.database, self.payee["id"], "Swimming", "12,50", 4, "2026-10")["id"]

    def row(self, month):
        return self.month(month)["rows"][0]

    def test_extras_come_on_top_unindexed_from_their_start_month(self):
        self.assertEqual((self.row("2026-09")["amount"], self.row("2026-09")["extras"]), (25000, []))
        october = self.row("2026-10")
        self.assertEqual((october["indexed"], october["amount"]), (25110, 30110))  # 250 * 114.5 / 114, plus 4 * 12.50

    def test_a_months_own_count_and_back_to_the_default(self):
        core.set_extra_count(self.database, self.swimming, "2026-10", 0)
        self.assertEqual(self.row("2026-10")["amount"], 25110)
        self.assertEqual(self.row("2026-11")["extras"][0]["count"], 4)
        core.set_extra_count(self.database, self.swimming, "2026-10", 5)
        self.assertEqual(self.row("2026-10")["extras"], [{"extra_id": self.swimming, "count": 5, "own": True, "amount": 6250}])
        core.set_extra_count(self.database, self.swimming, "2026-10", None)
        self.assertFalse(self.row("2026-10")["extras"][0]["own"])

    def test_a_last_month_keeps_earlier_months(self):
        core.end_extra(self.database, self.swimming, "2026-11")
        self.assertEqual([len(self.row(month)["extras"]) for month in ("2026-10", "2026-11", "2026-12")], [1, 1, 0])
        with self.assertRaises(ValueError):
            core.end_extra(self.database, self.swimming, "2026-09")

    def test_the_forecast_pays_the_extras_with_the_linked_item(self):
        item = core.add_recurring(self.database, "personal", "Co-parent", "monthly", -250, "2026-08-05", today=TODAY)
        core.update_payee(self.database, self.payee["id"], {"recurring_item_id": item["id"]})
        core.set_extra_count(self.database, self.swimming, "2026-12", 2)
        for month in ("2026-11", "2026-12"):
            line = self.lines("personal", month, "recurring")[0]
            self.assertEqual(line["amount"], format_money(-self.row(month)["amount"]))

    def test_endpoints_validation_and_deleting(self):
        url = "/api/child-support/extras"
        good = {"payee_id": self.payee["id"], "label": "Judo", "price": "10", "default_count": 4, "start_month": "2026-10"}
        for change in ({"label": " "}, {"price": "0"}, {"default_count": 32}, {"default_count": -1}, {"start_month": "x"}):
            self.assertEqual(self.client.post(url, json={**good, **change}).status_code, 400, change)
        self.assertEqual(self.client.post(url, json={**good, "payee_id": 99}).status_code, 404)
        made = self.client.post(url, json=good)
        self.assertEqual((made.status_code, made.json()["price"]), (201, "10.00"))
        one = f"{url}/{made.json()['id']}"
        self.assertEqual(self.client.put(f"{one}/counts/2026-11", json={"count": 3}).status_code, 200)
        self.assertEqual(self.client.put(f"{one}/counts/2026-11", json={"count": 40}).status_code, 400)
        self.assertEqual(self.client.patch(one, json={"end_month": "2026-12"}).json()["end_month"], "2026-12")
        self.assertEqual(self.client.delete(one).status_code, 200)
        self.assertEqual([e["label"] for e in self.client.get("/api/child-support").json()["extras"]], ["Swimming"])
        core.delete_payee(self.database, self.payee["id"])
        with core.connect(self.database) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM child_support_extras").fetchone()[0], 0)
