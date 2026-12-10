# Tax and finance news sources for a monthly digest

Researched 10 December 2026 for a one-person Belgian BV (freelancer, director). Each source was fetched with `curl` using an honest, non-browser client name. "403" below means the site refused that automated fetch. Dates and counts are what the fetch showed that day.

## Shortlist (ranked)

Trimmed on 10 December 2026 after reading about a year of items from each source (see "What a year of items showed" below). Four sources stay.

| # | Source | Read it via | Why |
|---|--------|-------------|-----|
| 1 | **RSVZ/INASTI news** (official, the social-insurance regulator) | List page `https://www.rsvz.be/nl/nieuws` (HTML, dates like "7 december 2026", Dutch). Older items: `?page=%2C1`, `?page=%2C2`, and so on. | Only source for social contributions, VAPZ and pension-reform changes, and the withholding duty on invoices. About 19 items since December 2025, roughly 6 of them relevant to the user. No RSS found (`/nl/rss.xml` is 404). |
| 2 | **KPMG Belgium "My Tax Compass"** (firm, English; Dutch and French versions exist) | Hub `https://kpmg.com/be/en/insights/my-tax-compass.html` (HTML, about 147 article links, fetch works) | The fastest and most reliable source for the capital gains tax (from 2026), the coalition agreement and program laws, investment deduction and year-end tips. Most of the hub is Pillar Two and transfer pricing, so the digest must filter. No RSS found. Dates are in the article pages, not the hub. |
| 3 | **Accountable, Dutch blog** (commercial, sells bookkeeping) | RSS `https://www.accountable.eu/nl-be/feed/` (valid, but only the 10 latest items) | The only plain-Dutch explainer written for BV directors (director pay, dividend, extra-legal benefits, company car, the personal tax reform). Mostly evergreen guides that get re-dated, so it is an explainer, not a news source. Has a sales slant. |
| 4 | **FOD Financiën news** (official) | List page `https://fin.belgium.be/nl/news` (HTML, dated `dd.mm.yyyy`; older items `?page=1`, `?page=2`, and so on) | Deadlines, outages and phishing warnings, and the occasional Fisconetplus documentation update (car tax, e-invoicing). It does not announce law changes. **The RSS feeds are dead** (`/nl/rss.xml` stops in 2024, the old `financien.belgium.be` feed in 2021), so the digest reads the page. About 30 items in 20 months, a few relevant. |

Run order for the digest: 1 and 4 for what is official and binding, 2 for early signals and detail on law changes, 3 for what it means in practice for a BV director. Keep the digest to items from the last 31 days and rank by relevance to: director pay, corporate tax, VAT, social contributions, prepayments, pension (IPT/VAPZ/POZ), company car and benefits in kind.

## What a year of items showed

- **RSVZ** (19 items since December 2025): contribution rates for 2026, the withholding duty on invoices (December 2025 and September 2026), pension reform (March and June 2026), VAPZ changes (13 October 2026), VAT-number activation problems, student-self-employed status, maternity leave. Nothing in other sources covers this. Keep.
- **KPMG** (hub): capital gains tax (several articles, from the draft to approval), coalition agreement, draft program laws, investment deduction. The rest is Pillar Two, transfer pricing and CBCR, which do not apply to a one-person BV. Keep, with a topic filter.
- **Accountable** (feed holds only 10 items, September to December 2026; the sitemap shows about 80 re-dated pages in the year): useful explainers on director pay, dividend, extra-legal benefits, the personal tax reform and the withholding duty. Real news posts are rare. It overlaps KPMG and RSVZ on the same topics, but in plain language. Keep as the explainer.
- **FOD** (about 30 items since March 2025): deadline extensions (for specific-income returns, not a BV director's own return), phishing warnings, the "uittreksels van voorafbetalingen" notice (28 November 2025), the e-invoicing documentation map (18 September 2025), car-tax documentation (1 September 2026), and the BNP Paribas Fortis switch for refunds. Little overlap with the others. Keep, but expect a few relevant items a quarter.
- **Forvis Mazars** (about 20 items since January 2026): the corporate tax return for tax year 2026 (21 May), the capital gains tax (two items, December 2025) and an end-of-year bonus note. The rest is quarterly payroll newsletters, transfer pricing, expat regimes and labour law. The relevant items repeat what KPMG, Accountable and FOD carry. **Dropped as a duplicate.**
- **European Commission tax news** (30 items, 24 August to 10 December 2026): almost all CBAM, customs and e-commerce imports. None applies to a Belgian one-person BV selling services. The relevant EU VAT changes (e-invoicing, VAT reform) reach the user earlier through KPMG and FOD. **Dropped.**

## Rejected or parked

| Source | Verdict |
|--------|---------|
| **Forvis Mazars Belgium newsletters** | Dropped after the one-year check: about 3 relevant items in 20, all repeated by KPMG, Accountable or FOD. HTML list `https://www.forvismazars.com/be/en/insights/newsletters-client-alerts/newsletters` if wanted later. |
| **European Commission Taxation and Customs news** | Dropped after the one-year check: RSS `https://taxation-customs.ec.europa.eu/node/2/rss_en` works but 30 of 30 items are customs, CBAM or e-commerce imports. |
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
- The exact dates of KPMG articles (hub dates were not in the HTML), so how many fall in the past year is a rough read from titles.
- Whether EY, PwC, Partena or news.belgium.be allow a browser-based fetch. Test one only if the user wants it.
- The Orbitax feed was only scanned for Belgian items once.

## Notes for the digest builder

- Read and filter: dates, source name, link, and a one-line "does it affect a one-person BV?" check per item.
- Fetch politely (once a month, honest client name). Don't work around 403s.
- FOD, RSVZ and KPMG are HTML lists, so a layout change will break the parse. Make the digest report "source could not be read" instead of staying silent.

## The monthly digest (set up 11 December 2026)

- **Runs on:** the Mac Mini, on the 3rd of each month at 08:00, as a launchd job in the logged-in session. The job is `be.vdsn.pfm.tax-digest`. The scripts are in `scripts/tax-digest/` and are installed into a `tax-digest` folder in the Mini's home folder.
- **How:** a Python script reads RSVZ, FOD, KPMG and the Accountable feed (honest client name, no workarounds for blocks). Claude Code then writes the digest from those items with no tools: relevant items first, a short "also seen" list, and a "source problems" section that says when a source could not be read.
- **Where it goes:** one Markdown file per month (for example `2026-12.md`) in a Proton Drive folder, so Proton backs it up. The folder is not in the repo.
- **Memory:** a small state file lists the links already reported, so each digest only has new items. The first run (December 2026) covered 6 November to 11 December.
- **Reinstall on the Mini:** copy `scripts/tax-digest/` there and run `./install.sh <digest folder>`. It copies the scripts, stores the folder in a local `config.zsh` (not in the repo), and loads the launchd job without running it.
- **Not done:** checking items against the user's own figures (for example the 2026 tax reform).
