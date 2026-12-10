# Tax and finance news sources for a monthly digest

Researched 10 December 2026 for a one-person Belgian BV (freelancer, director). Each source was fetched with `curl` using an honest, non-browser client name. "403" below means the site refused that automated fetch. Dates and counts are what the fetch showed that day.

## Shortlist (ranked)

| # | Source | Read it via | Why |
|---|--------|-------------|-----|
| 1 | **Accountable, Dutch blog** (commercial, sells bookkeeping) | RSS `https://www.accountable.eu/nl-be/feed/` (valid, 10 items, dated) | Written for freelancers and BVs in Dutch. Recent titles: personal income tax reform for the self-employed, pay-out through extra-legal benefits for BV directors, social contribution levels. Easy to parse. Slow, roughly 1–3 posts a month, with a sales slant. |
| 2 | **FOD Financiën news** (official, first-hand) | List page `https://fin.belgium.be/nl/news` (HTML, dated `dd.mm.yyyy`, themes per item). Optional: press page `https://fin.belgium.be/nl/over-fod-financien/wie-zijn-we/pers` | The source of deadlines, circulars and scams that affect the user (for example "tax return deadline extended to 31 October 2026"). No login or cookie wall. **The RSS feeds are dead:** `/nl/rss.xml` has items up to 2024 and the old `financien.belgium.be` feed stops in 2021. Use the page, not RSS. Some items are consumer-only noise, and the press page is mostly unrelated (drug seizures). |
| 3 | **RSVZ/INASTI news** (official, the social-insurance regulator) | List page `https://www.rsvz.be/nl/nieuws` (HTML, dates like "7 december 2026", Dutch) | Social contributions, VAPZ rule changes (13 Oct 2026), pension date, VAT-number activation outage. No RSS found (`/nl/rss.xml` is 404). Low volume, about 4–6 items a month. Check it against the user's own social insurance fund's site. |
| 4 | **KPMG Belgium "My Tax Compass"** (firm, English, Dutch and French versions) | Hub `https://kpmg.com/be/en/insights/my-tax-compass.html` (HTML, about 147 article links, server-rendered; fetch works) | Best coverage of the capital gains tax (from 2026), the personal and corporate tax reform and VAT, with fast alerts on circulars. Corporate and international slant (Pillar Two, transfer pricing), so the digest must filter. No RSS found. Article dates are in the article pages, not the hub. |
| 5 | **Forvis Mazars Belgium newsletters** (firm) | List page `https://www.forvismazars.com/be/en/insights/newsletters-client-alerts/newsletters` (HTML, dated items like "30 October 2026") | Practical, SME-relevant items (corporate tax return for tax year 2026, end-of-year bonus, expat rules). About 2–4 items a month. Many PDF attachments. No RSS found. |
| 6 | **European Commission, Taxation and Customs news** | RSS `https://taxation-customs.ec.europa.eu/node/2/rss_en` (valid, 30 items, dated, English) | Reliable first-hand source for EU VAT and e-invoicing changes. Covers all of the EU (customs, CBAM), so most items are irrelevant. Use as a VAT early-warning feed only, with a keyword filter. |

Run order for the digest: 2 and 3 for what is official and binding, 1 for what it means in practice for a BV director, 4 and 5 for early signals and detail, 6 for EU VAT. Keep the digest to items from the last 31 days and rank by relevance to: director pay, corporate tax, VAT, social contributions, prepayments, pension (IPT/VAPZ/POZ), company car and benefits in kind.

## Rejected or parked

| Source | Verdict |
|--------|---------|
| **Orbitax Belgium** | RSS works (`https://www.orbitax.com/news/feed.xml`, dated), but it is a worldwide feed with only a few Belgian items, none practical for a small BV. Reject. |
| **Belgisch Staatsblad (ejustice)** | The site loads, but there is no feed and it is the raw legal text, so there is too much to read for a digest. Laws reach the user earlier via FOD, KPMG and Accountable. Park. Useful only to check the final text of a law. |
| **news.belgium.be** | 403 on both the page and `rss.xml`: blocks automated fetches. Reject. |
| **Fisconetplus** | Redirects to a login (`fediam.minfin.fgov.be`). Not usable unattended. Reject. |
| **Partena Professional** (news and press pages) | 403 on every page tried. Blocks automated fetches. Search results show its content is mostly press releases and surveys. Reject for the digest (the user may still read it by hand if Partena is their fund). |
| **PwC Belgium** (`news.pwc.be`) | 403 on the site, on `/feed/` and on category feeds. Good content, but unreadable by automation. Reject (e-mail sign-up is possible but outside the digest). |
| **EY Belgium tax alerts** | Page loads, but the alert list is loaded by script and was not in the fetched HTML, and the guessed feed URL is 404. Good alerts (reform, Pillar Two). Reject for now. A browser-driven fetch could read it. |
| **Deloitte Belgium tax alerts** (found by search, not on the original list) | Page loads (`https://www.deloitte.com/be/en/services/tax/blogs/tax-alerts.html`), but I found no dated article list or feed in it. Parked. |
| **UNIZO** | `https://www.unizo.be/berichten` loads, but it is a general stream of news, press releases and partner or advertiser posts for members, with no feed (`/rss.xml` is 404) and no dates found in the fetched HTML. Low tax signal. Reject. |
| **SBB** | The "magazine" is customer stories and advertorials, not news. Reject. |
| **BNP Paribas Fortis articles** | 503 on fetch, and a bank's content marketing. Reject. |
| **Accountable (other languages)** | The English or other-country feeds (`/feed/`) mix in other countries. Use `/nl-be/feed/` only. |
| **DLA Piper "Belgian Tax New Year's Letter"** | One letter a year (13 Jan 2026). Not a monthly source. Read it by hand each January. |
| **ITAA** | `https://www.itaa.be/nl/nieuws` is 404. It is also aimed at accountants. Reject. |

## Not confirmed

- Whether the user's own social insurance fund has a feed. Ask which fund it is.
- How often KPMG and Mazars really publish, and the exact dates of KPMG articles (hub dates were not in the HTML).
- Whether EY, PwC, Partena or news.belgium.be allow a browser-based fetch. Test one only if the user wants it.
- The Orbitax feed was only scanned for Belgian items once.

## Notes for the digest builder

- Read and filter: dates, source name, link, and a one-line "does it affect a one-person BV?" check per item.
- Fetch politely (once a month, honest client name). Don't work around 403s.
- FOD, RSVZ, KPMG and Mazars are HTML lists, so a layout change will break the parse. Make the digest report "source could not be read" instead of staying silent.
