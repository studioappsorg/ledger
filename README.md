# StudioApps Ledger

Free, self-hosted bookkeeping for new startups, sole traders, side businesses, clubs and
community groups that don't have an accounting system yet. Built for Australia and New
Zealand first, with a US pack for businesses that sell locally. MIT licensed. Part of
[Studio Apps](https://getstudioapps.com), with MailStudio.

Everything a small business or club needs, and nothing it doesn't: quotes and invoices,
bills and expenses, bank reconciliation, a GST or sales tax worksheet, and clean books to
hand to the accountant. Plain words on top, a proper double-entry ledger underneath.

**Status: 0.9.17.** Everything in the plan's version 1 is in; what's left
before 1.0 is an accountant's review of the test years and fixes from the first real users.
See the [product plan](docs/Ledger-Product-Plan.md) and its iteration plan.

## Install

On a fresh Ubuntu or Debian server, with an address such as `books.yourbusiness.com`
pointing at it:

```sh
curl -fsSL https://getstudioapps.com/ledger | sudo bash
```

It installs Docker if needed, runs Ledger behind the server's shared Caddy for HTTPS
(so other Studio apps can share the server), and adds a `ledger` command for updates,
backups and restores. Details: [install/](install/README.md).

## Behind StudioHub

Ledger can also run as one of the Studio Apps behind
[StudioHub](https://getstudioapps.com), which installs it from Account > Apps. StudioHub then
signs people in, and its accounts and roles (Owner, Bookkeeper and Accountant) are
Ledger's. Set `STUDIO_HUB=on` and Ledger:

- serves everything under `STUDIO_BASE_PATH` (e.g. `/ledger`), with StudioHub's bar on top;
- takes the account and person from the gateway's `X-Studio-*` headers, and believes them, and
  `X-Forwarded-For`, only from `STUDIO_GATEWAY_IPS`. Its own login, two-factor login, password
  changes, sign-up, invitations and the install's administration are off; people are added,
  removed and given roles in StudioHub;
- applies a person's StudioHub role to every set of books in the account: an Owner owns the
  account and all its books (and can start more), a Bookkeeper keeps them, an Accountant can
  read them. Books started later are theirs too, with the same role;
- shows each request only the account the gateway names: its books, its people, its API keys;
- keeps each account's books in StudioHub's account folder,
  `LEDGER_DATA_DIR/<account>/ledger/books/<entity>/`, and its main database (people,
  accounts, the list of books, API keys) in `LEDGER_DATA_DIR/_apps/ledger/`. A StudioHub
  account is a Ledger account with the same id;
- answers StudioHub at `/_studio/…` (manifest, health, provisioning, people, sync, and moving
  Ledger logins over), checking the hub's signed token against `STUDIO_HUB_URL`'s keys,
  and uses `STUDIO_APP_CREDENTIAL` to fetch the user list and report its version.

| Variable | Meaning |
| --- | --- |
| `STUDIO_HUB` | `on` behind StudioHub; otherwise Ledger runs on its own, exactly as before |
| `STUDIO_BASE_PATH` | Where the hub serves it, e.g. `/ledger` |
| `STUDIO_GATEWAY_IPS` | The gateway's addresses, comma-separated (the shared Caddy: `172.31.250.2`) |
| `STUDIO_HUB_URL` | The hub's internal address, e.g. `http://studiohub-app:8090` |
| `STUDIO_APP_CREDENTIAL` | This install's credential for the hub's API |

StudioHub sets all of these when it installs Ledger. API keys still work, each on its own
set of books, through `/ledger/api/v1/`.

**The Demo module's sample business.** For a demo or trial account, StudioHub (0.10.1 or later) can
ask Ledger to load Swan River Yoga's books (`GET` and `POST /_studio/accounts/{account}/demo[/load]`,
format 1 from studioappsorg/demo `docs/formats/ledger.md`). Ledger makes new books and builds a
year of them through its own API, signed in as the studio's manager, so they balance and are in
the audit trail; nothing is emailed or reported to the hub while it does. Only into an account whose
books are empty; on a reset, every set of books in the (demo) account is removed first, without a
final backup.

StudioHub's backups and exports hold each account's folder, so they have the books themselves.
They don't yet hold `_apps/ledger/`, which lists the books and holds API keys: back that folder up
too until they do.

## What's in it

- **Posting engine** (`server/studioapps/ledger/ledger.py`), the only code that writes to the
  journal. Every entry balances, amounts are whole cents, entry numbers have no gaps,
  archived accounts take no new postings, and nothing is dated on or before the lock date.
- **Permanent records.** Posted entries can't be edited or deleted, enforced by database
  triggers as well as the code; mistakes are corrected with a reversing entry.
- **Audit log** of every change with before and after, also protected by triggers.
- **Trial balance**, account ledgers with running balances, and an integrity check
  (`ledger check`, or `GET /api/v1/integrity`) that re-verifies the whole journal.
- **Logins** for an owner, bookkeepers and read-only accountants, plus API keys.
  Only the owner can set or move the lock date.
- **Tax engine** (`server/studioapps/ledger/tax.py`). A tax code is a stack of components, each
  with dated rates, its own account and its own rounding. Components can be compound
  (Australian GST on wine is charged on the price including WET), and those that can't be
  claimed back on purchases (US sales tax) are added to the cost. Amounts can include or
  exclude tax; inclusive amounts always add back to exactly what was entered.
- **Country packs** (`server/studioapps/ledger/country_packs/`): Australia (GST, WET, Simpler BAS
  labels), New Zealand (GST with its historic rates, GST return boxes) and the US (state,
  county, city and district sales tax at rates the user enters, with a chart of accounts
  mapped to Schedule C lines), Canada (GST, HST, PST, RST and QST by province or territory,
  with the GST/HST return's lines; provincial taxes are kept apart for their own returns)
  and the United Kingdom (VAT at 20%, 5% and 0%, exempt and outside the scope, with VAT
  return boxes 1, 4, 6 and 7; returns go through Making Tax Digital bridging software).
  **Another country** covers everywhere else: setup asks for the currency, year end, and the
  tax's name and standard rate. Each pack sets the currency, year end, tax options, the words
  the app uses (GST, VAT, sales tax; ABN, VAT number) and a starter chart of accounts. All
  rates, labels and line numbers are marked to be checked against the ATO, IRD, IRS, CRA and
  HMRC before release.
- **Setup** in one call: name, business or club, country, tax registration, basis and
  period. A club gets the pack's club accounts (membership fees, donations, fundraising,
  grants) and club wording for equity.
- **Contacts** (customers and suppliers, with ABN/NZBN/EIN and a US 1099 flag) and
  **items** (products and services with prices, accounts and tax codes).
- **Money in and money out** of a bank account: cash sales, bank fees, donations. Tax codes
  come from the item or account, and are dropped when the organisation isn't registered.
  Voiding posts the reversal.
- **Attachments**: receipts and documents (PDF, images, CSV, text, up to 10 MB) on any record,
  kept in the data folder with a SHA-256.
- **Users and API keys**, managed by the owner. Bookkeepers enter records; accountants read.
- **Sales**: quotes (accepted, declined, turned into invoices), invoices and credit notes.
  Drafts can be edited; approving numbers them with no gaps and posts them; after that they
  are paid, credited or voided, never edited. Payments can cover several invoices. PDFs say
  "Tax invoice" for a GST-registered AU or NZ business, and are emailed through the owner's
  own SMTP server. Aged receivables shows who owes what, and how late.
- **Purchases**: suppliers' bills and supplier credits, on the same document model, with the
  supplier's own invoice number checked for duplicates and their PDF attached. Aged payables.
- **Bank**: import CSV, OFX/QFX or QIF statements (importing twice adds nothing), then match
  each line to what's recorded, pay an invoice or bill from it, record it as money in or out,
  or ignore it. Rules record repeat lines automatically.
- **Reports**: profit and loss (income and expenditure for a club), balance sheet, the GST
  or sales tax worksheet on the cash or accrual basis with the return's boxes (AU Simpler BAS,
  NZ GST return, US sales tax), and for the US the 1099-NEC contractors and Schedule C.
- **Year end**: enter the closing stock value and Ledger posts the change between stock
  and cost of sales (correct it as often as needed until the year is locked), with each
  country's simplified stock rule explained (the ATO's $5,000 rule, IRD's low-value stock
  rule, the US small business inventory exception). Then lock the year.
- **For your accountant**: profit and loss, balance sheet, trial balance, general ledger,
  journal, the tax summary and every taxed line, and contacts as CSV, one at a time or all in
  one zip. Or a read-only accountant login.
- **Backups**: one zip with the database and attachments, made nightly on a server installed
  with the installer (two weeks kept), or downloaded by the owner from Settings. Restoring
  checks the backup balances first and saves what was there.
- **Several sets of books** on one install: a business and a club, a bookkeeper's clients, or
  test companies for each country. Each entity has its own folder (database and
  attachments), country, tax settings and logins, and people can have a different role in
  each. Switch from the top bar; create, open and delete them in Settings. Deleting asks for
  the name to be typed, warns that it's permanent, and leaves a final backup on the server.
- **Side panels** on wide screens. Left, *needs doing*: overdue invoices, bills due this week,
  bank lines to match, drafts, quotes about to expire, the latest tax return and the year end,
  each a link to the job, with bank balances and this month's money in and out. Right, about
  what's on screen: a document's customer or supplier at a glance, recent entries and a tax
  calculator when recording, or the matching help. They sit against the window's edges; drag
  the handle beside each to resize it (double-click to reset), or fold it away. Both stay as
  you left them. On narrower screens *needs doing* is on the home screen instead.
- **Inbox**: drop receipts and bills in as they arrive (on the Inbox page, or onto the
  *needs doing* panel), then record each as money out, enter it as a bill, file it with
  something already recorded, or put it aside. Its files become the record's attachments.
  It's one queue for every source, ready for bills emailed to the books after 1.0.
- **Designs** for quotes, invoices and credit notes (Settings → Designs): start from Classic,
  Modern or Compact, on A4 or US Letter, then drag blocks around the page: your details, the
  customer, the title, number and dates, the items table (choose its columns), totals, notes,
  how to pay, your logo or other images, lines, boxes, and your own text with fields such as
  `{document.due_date}`. Blocks can sit at a fixed place or follow the end of the items table,
  long documents run onto more pages, and a guide shows where a window envelope's window
  falls. The downloaded and the emailed PDF are both drawn from the design.
- **Accounts**: each customer of an install has an account holding its sets of books, kept
  together in a folder of its own. A person can belong to several (their own, and a client's),
  and the books switcher groups them. The person who runs the server sees every account.
- **Sign-up and invitations**: the server's own email sends sign-up confirmations, password
  resets and invitations. Sign-up is closed, by invitation or open; owners can invite people to
  their books by email; the login page offers "Forgot password?" once email is set up.
- **A sample company** to explore before entering your own books: six months of a small
  plumbing business (Australia, New Zealand, the UK, the US or Canada) with data in every part of
  the app: opening balances, invoices paid, part-paid and overdue, quotes, a credit, bills, direct
  receipts and spending, a bank statement partly matched with a rule, inbox items, repeating
  invoices and bills, depreciation, its own invoice design and a locked tax period. Offered on the
  first setup screen and in Settings → Entities; a banner says it's a sample, and it's deleted like
  any other books.
- **Document names**: what each printed document is called, in Settings → Designs. The country's
  usual names to start with (Tax Invoice and Adjustment Note for a GST-registered Australian
  business, Estimate and Credit Memo in the US ...); change any of them, and a design's title can
  use its own words. Names that leave out words the law expects are warned about.
- **Repeating invoices and bills** for rent, retainers, subscriptions and fees: "Repeat…" on any
  invoice or bill, every N weeks, months or years, until a date or a number of times. Each one is
  left as a draft, approved, or (invoices) approved and emailed. `{month}` in a description becomes
  the month it's for. The server makes them hourly (or `ledger run-repeats`); change the
  price, move the next date, pause or end them under Sales or Purchases → Repeating.
- **Getting paid**: Sales → Overdue lists every customer who's late, by how much and when they
  were last reminded; one click emails each a friendly reminder listing their overdue invoices,
  with their statement attached. From an overdue invoice you can send your own reminder (invoice
  attached, statement optional). Each customer has a statement, either what's owing on a date
  (with how late each invoice is) or activity for a period, to download or email.
- **Opening balances** (Settings → Opening balances) for switching from another system or a
  spreadsheet: the day you start, the old trial balance, and the invoices and bills still unpaid
  (typed or pasted from a spreadsheet). They come across with their old numbers, ready to be paid
  and chased; a running difference shows until it balances, the period can be locked, and it can
  all be undone while nothing has been paid against it.
- **Two-factor login**: after the password, a 6-digit code sent to the login's email (through
  the books' own email settings). Anyone can turn it on in Your account; an owner can require it
  for everyone using their books. Codes last 10 minutes with 5 tries; "don't ask again on this
  device" skips it for 30 days. Locked out? `ledger two-factor-off EMAIL` on the server.
- **Audit trail**: every change to money, documents, payments, bank matching, the inbox,
  records and settings is kept with who made it (login or API key), when, from where (IP
  address and device), and the record before and after. Exports, backups, period locks,
  logins, failed logins and access changes are noted too. Entries can't be edited or
  removed, and each is chained to the one before by a hash, so the nightly check catches
  any change or anything cut off the end. Each transaction, document and contact has a
  *History* link under it that opens its trail only when clicked; Reports → Audit trail
  filters by date, person and area and downloads as CSV (it's in the accountant's zip too);
  the owner sees sign-in activity on the Logins page.
- **Help** in the app for the everyday jobs, the tax return and the year end.
- **Test years** (`server/tests/test_years.py`): a year of books for each kind of user, with
  the year-end figures worked out by hand in the comments.
- **Web app** ([`web/`](web/README.md)): Preact, one top toolbar, plain words ("money in",
  "money out"; "income" and "expenditure" for a club, each a menu: Sales and Receive money,
  Purchases and Spend money), light and dark, first-run setup in
  two screens.

## Layout

| Folder | What's there |
| --- | --- |
| [`server/`](server/README.md) | The API: Python 3.12+, FastAPI, SQLite |
| [`web/`](web/README.md) | The web app: Preact and TypeScript |
| `scripts/` | Browser smoke tests: a fresh install, a quote to a paid invoice, a supplier bill, a bank import and the reports, the year end, exports and backups |
| [`install/`](install/README.md) | The one-line server installer and the `ledger` host command |
| `docs/` | The product plan |

## Development

**In VS Code:** open this folder, pick **Ledger** in Run and Debug and press F5. The
first run sets everything up; after that it starts in seconds, builds and watches the web
app, and opens http://localhost:8090. See [VS Code Setup](VS%20Code%20Setup.md).

**From a terminal:** `node scripts/dev.mjs` does the same thing.

**By hand:**

```sh
python3 -m venv .venv && .venv/bin/pip install -e "server[dev]"
(cd web && npm ci && npm run build)
cd server && ../.venv/bin/pytest -q
../.venv/bin/ledger serve      # http://127.0.0.1:8080, API docs at /api/docs
```

`LEDGER_WEB_WATCH=1` makes `ledger serve` rebuild the web app whenever you
save, so there's no second terminal to keep running.

Or with Docker: `docker compose up --build`.
