"""Rewrites Billit's texts to the wording of the banks' own exports.

Rules, merchant names and the recognition of card settlements all read that wording. A text of an unknown form stays
as it is."""

import re
from datetime import date

_IBAN = r"[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?"
_WHEN = r"(?P<day>\d{2}-\d{2}-\d{4}) (?:at|om) (?P<time>\d{2}\.\d{2})(?: (?:time|uur))?"
_CARD = re.compile(rf"^(?P<place>.+) Payment with (?P<method>.+?) via (?P<scheme>Debit Mastercard|Bancontact|Maestro) {_WHEN}(?P<rest>.*)$", re.I)
_CASH = re.compile(rf"^Cash withdrawal via Bancontact (?P<place>.+?) {_WHEN}(?P<rest>.*)$", re.I)
_SETTLEMENT = re.compile(r"^KBC Credit Card Settlement (?P<number>\d+) (?P<card>[\dX ]+)$", re.I)
_TRANSFER = re.compile(
    rf"^(?P<kind>Sending money instantly|Sending money|Instant credit transfer|Credit transfer|Standing order"
    rf"|Instantoverschrijving|Overschrijving) (?P<iban>{_IBAN}) BIC: (?P<bic>\S+)(?P<rest>.*)$", re.I)
_TRANSFER_TAIL = re.compile(
    r"(?: (?:Order ref\.|Opdrachtref\.): \S+)?(?: \d{2}\.\d{2})?(?: KBC Mobile| KBC-Payment button)?$", re.I)
_DIRECT_DEBIT = re.compile(r"^Direct debit (?P<rest>.*)$", re.I)
_PENSION = re.compile(r"^(?P<fund>KBC Pension Savings Fund.*?) Subscription acc to purchasing plan (?P<plan>\S+)$", re.I)
# CODA: the card, the network, a sequence number, the date and time, then the shop and city without a separator.
_CODA_CARD = re.compile(r"^\d{16}(?P<scheme>[15])\d{12}(?P<day>\d{6})(?P<time>\d{4})\d(?P<place>.*?[^\d\s].*?)(?: \d{12,}.*)?$")
_CODA_SETTLEMENT = re.compile(r"^(?P<card>\d{16}) (?P<number>\d{1,4})$")
# Belfius: the memo, a comma, and the text of the export.
_BELFIUS = re.compile(r"^(?P<memo>.+?), (?P<text>.+ REF\. : .+)$")


def _grouped(number: str) -> str:
    return " ".join(re.findall(r".{1,4}", number.replace(" ", "")))


def bank_texts(note: str, details: str, name: str, number: str, link: str, cents: int, day: date) -> tuple[str, str]:
    """The description and the memo as an export has them, from Billit's Note and Description."""
    booked = day.strftime("%d-%m")
    if match := _CARD.match(note):
        return (f"BETALING VIA {match['scheme'].upper()} {booked} {match['day']} OM {match['time']} UUR "
                f"{match['place']} MET {match['method']}{match['rest']}"), ""
    if match := _CASH.match(note):
        return (f"GELDOPNEMING VIA BANCONTACT {booked} {match['day']} OM {match['time']} UUR "
                f"{match['place']} MET{match['rest']}"), ""
    if match := _SETTLEMENT.match(note):
        return f"AFREKENING {booked} KBC-KREDIETKAART UITGAVENSTAAT {match['number']} KAARTNUMMER {match['card']}", ""
    if match := _PENSION.match(note):
        return f"{match['fund']} {booked} STORTING VIA AANKOOPPLAN PENSIOENSPAARREKENING {match['plan']}", ""
    if match := _BELFIUS.match(note):
        # Without another side it is the bank's own text, and what comes first is only a reference.
        return match["text"], match["memo"] if name else ""
    if not name:
        if match := _CODA_CARD.match(note):
            scheme = "BANCONTACT" if match["scheme"] == "1" else "DEBIT MASTERCARD"
            d, t = match["day"], match["time"]
            return (f"BETALING VIA {scheme} {booked} {d[:2]}-{d[2:4]}-20{d[4:]} OM {t[:2]}.{t[2:]} UUR "
                    f"{match['place']} MET KBC-DEBETKAART"), ""
        if match := _CODA_SETTLEMENT.match(note):
            return (f"AFREKENING {booked} KBC-KREDIETKAART UITGAVENSTAAT {match['number']} "
                    f"KAARTNUMMER {_grouped(match['card'])}"), ""
        return note, details

    direction, role = ("NAAR", "BEGUNSTIGDE") if cents < 0 else ("VAN", "OPDRACHTGEVER")
    rest = note[len(name):].strip() if note.casefold().startswith(name.casefold()) else note
    if match := _TRANSFER.match(rest):
        memo = _TRANSFER_TAIL.sub("", match["rest"]).strip()
        kind = match["kind"].lower()
        start = (f"DOORLOPENDE BETALINGSOPDRACHT {booked} OVERSCHRIJVING {direction}" if kind == "standing order"
                 else f"{'INSTANTOVERSCHRIJVING' if 'instant' in kind else 'OVERSCHRIJVING'} {direction} {booked}")
        return f"{start} {_grouped(match['iban'])} BANKIER {role}: {match['bic']} {name} {memo}".strip(), memo
    if match := _DIRECT_DEBIT.match(rest):
        return (f"EUROPESE DOMICILIERING {booked} SCHULDEISER : {name} REF. SCHULDEISER: "
                f"MEDEDELING : {match['rest']}"), ""
    if details and number and "PSD2" not in link.upper():
        # CODA gives the memo as the note, and the other side's name and address as the description.
        return f"OVERSCHRIJVING {direction} {booked} {_grouped(number)} BANKIER {role}: {details} {note}".strip(), note
    return note, details
