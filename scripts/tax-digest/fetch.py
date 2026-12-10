#!/usr/bin/env python3
"""Fetch new items from the four tax-news sources and print them as JSON.

Usage: fetch.py STATE_FILE [--baseline]
- STATE_FILE holds {"seen": [urls], "last_run": "YYYY-MM-DD"}.
- Prints {"items": [...], "problems": [...], "since": "YYYY-MM-DD"} to stdout.
- Items older than `since` (last run, or 35 days back on the first run) or already seen are dropped.
- Python 3.9, standard library only. Identifies itself honestly and never works around blocks.
"""
import json, re, sys, time, html, datetime as dt
import urllib.request, urllib.error
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

UA = "pfm-tax-digest/1.0 (monthly personal reader; contact: owner)"
NL_MONTHS = {m: i + 1 for i, m in enumerate(
    "januari februari maart april mei juni juli augustus september oktober november december".split())}


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def rsvz():
    out = []
    for page in range(0, 3):
        url = "https://www.rsvz.be/nl/nieuws" + ("?page=%%2C%d" % page if page else "")
        t = get(url)
        for m in re.finditer(
                r'c-card__date[^>]*>\s*(\d{1,2}) (\w+) (\d{4})\s*</div>\s*<a class="overlay-link" href="([^"]+)" title="\s*([^"]*?)\s*"', t):
            d, mo, y, href, title = m.groups()
            if mo not in NL_MONTHS:
                continue
            out.append(dict(source="RSVZ", date=dt.date(int(y), NL_MONTHS[mo], int(d)).isoformat(),
                            title=html.unescape(title), url="https://www.rsvz.be" + href))
    return out


def fod():
    out = []
    for page in range(0, 2):
        t = get("https://fin.belgium.be/nl/news" + ("?page=%d" % page if page else ""))
        for m in re.finditer(
                r'<a href="(/nl/news/[^"]+)" rel="bookmark">\s*<span>(.*?)</span>.*?<time datetime="(\d{4}-\d\d-\d\d)', t, re.S):
            href, title, d = m.groups()
            out.append(dict(source="FOD Financien", date=d, title=clean(title), url="https://fin.belgium.be" + href))
    return out


def accountable():
    root = ET.fromstring(get("https://www.accountable.eu/nl-be/feed/"))
    out = []
    for it in root.iter("item"):
        d = parsedate_to_datetime(it.findtext("pubDate")).date().isoformat()
        summary = clean(it.findtext("description") or "")[:300]
        out.append(dict(source="Accountable", date=d, title=clean(it.findtext("title")),
                        url=it.findtext("link"), summary=summary))
    return out


def kpmg(seen, since):
    hub = get("https://kpmg.com/be/en/insights/my-tax-compass.html")
    links = []
    for m in re.finditer(r'(?:https://kpmg\.com)?(/be/en/insights/my-tax-compass/[a-z-]+/[a-z0-9-]+\.html)', hub):
        u = "https://kpmg.com" + m.group(1)
        if u not in links:
            links.append(u)
    out = []
    old_in_row = 0
    for u in links:
        if u in seen:
            continue
        try:
            time.sleep(1)
            t = get(u)
        except Exception:
            continue
        d = re.search(r'"datePublished" ?: ?"(\d{4}-\d\d-\d\d)', t)
        title = re.search(r"<title>([^<]*)", t)
        if not d:
            continue
        item = dict(source="KPMG My Tax Compass", date=d.group(1), title=clean(title.group(1)) if title else u, url=u)
        out.append(item)
        # the hub is roughly newest-first; stop after a run of old articles
        old_in_row = old_in_row + 1 if item["date"] < since else 0
        if old_in_row >= 12:
            break
    return out


def main():
    state_file = sys.argv[1]
    try:
        state = json.load(open(state_file))
    except Exception:
        state = {}
    seen = set(state.get("seen", []))
    since = state.get("last_run") or (dt.date.today() - dt.timedelta(days=35)).isoformat()
    items, problems = [], []
    for name, fn in [("RSVZ", rsvz), ("FOD Financien", fod), ("Accountable", accountable),
                     ("KPMG My Tax Compass", lambda: kpmg(seen, since))]:
        try:
            got = fn()
            if not got:
                problems.append("%s: page read but no items found (layout may have changed)" % name)
            items += got
        except Exception as e:
            problems.append("%s: could not be read (%s)" % (name, e))
    new = [i for i in items if i["url"] not in seen and i["date"] >= since]
    new.sort(key=lambda i: i["date"], reverse=True)
    print(json.dumps({"items": new, "problems": problems, "since": since,
                      "all_urls": sorted({i["url"] for i in items} | seen)}, ensure_ascii=False))


main()
