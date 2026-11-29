# LedgerStudio — Product Plan

Nov 16, 2026 · Gavin

## Purpose and principles

LedgerStudio is free, self-installable bookkeeping for people who have no accounting system yet: new startups, sole traders, side businesses, clubs and community groups. It is built for Australia and New Zealand first, with a US pack for businesses that sell locally. It is not trying to compete with Xero, MYOB or QuickBooks.

- **Free and open.** MIT licence, no subscription, no feature locked behind a paid tier.
- **Everything needed, nothing that isn't.** A feature earns its place only if most micro businesses or clubs need it in their first two years.
- **Plain language on top, proper accounting underneath.** Users see money in, money out, who owes me and what I owe. A double-entry ledger sits underneath so an accountant can trust the books.
- **Minutes to first value.** Installed and the first invoice sent in under 10 minutes.
- **The user's data is the user's.** Clean exports at any time, and no lock-in.
- **Same family as MailStudio.** API first, Preact web app, SQLite or MySQL, and the same top-toolbar UI style.

## Who it is for

| Audience | What they need most |
| --- | --- |
| New startups and sole traders | Send an invoice, track expenses, see profit, hand clean books to the accountant |
| Side businesses not registered for GST | A simple cash book and profit and loss report, with no GST anywhere |
| Clubs, associations and community groups | Cash book across bank accounts, receipts, an income and expenditure statement for the AGM |
| Micro businesses registered for GST | Everything above, plus correct GST on invoices and a GST/BAS worksheet |

**Not for:** businesses with employees on payroll, stock tracked by quantity or cost (until a later version), several entities, foreign-currency trading, or anyone who needs live bank feeds or lodgment from inside the app. Those users are well served elsewhere.

## Version 1 scope

Version 1 is ten features. Anything not listed is out until real users ask for it.

| # | Feature | What it covers |
| --- | --- | --- |
| 1 | Setup wizard | Country, entity type (business or club), GST registered or not, cash or accrual basis, GST period, year end, starter chart of accounts |
| 2 | Contacts and items | Customers and suppliers (ABN/NZBN, email, address); items list of products and services with price, tax code and income account |
| 3 | Quotes and invoices | Quotes that convert to an invoice in one click, tax-invoice compliant layout per country, PDF, email by SMTP, part and full payments, credit notes |
| 4 | Bills and expenses | Supplier bills and quick expenses, receipt photo or PDF attached |
| 5 | Money in / money out | Direct entry of transactions that have no invoice or bill (cash sales, bank fees, donations) |
| 6 | Bank import and reconciliation | CSV, OFX and QIF import, match to invoices and bills, rules for repeat items |
| 7 | GST return worksheet | AU Simpler BAS (G1, 1A, 1B), NZ GST return and US sales tax report, with drill-down to every transaction; user enters the figures in ATO Online, myIR or the state's portal |
| 8 | Reports | Profit and loss (or income and expenditure), balance sheet, aged receivables and payables, GST detail |
| 9 | Accountant export | General ledger, trial balance and GST detail as CSV, plus a read-only accountant login; US 1099 contractor totals and Schedule C summary |
| 10 | Year end, period lock and audit trail | Guided year-end closing stock entry; lock a closed period or year; every change logged with user and time |

**Deliberately out of version 1:** payroll, superannuation, direct lodgment with the ATO or IRD, live bank feeds, stock quantity tracking and perpetual inventory, multi-currency, several entities in one install, budgets, projects and job costing, fixed asset register, recurring invoices, Peppol e-invoicing, online card payments.

## Stock and inventory

Stock comes in four levels, and version 1 ships the first two. Most micro businesses expense stock purchases and give their accountant a closing stock figure at year end, so that is what version 1 supports.

| Level | What it does | Extra effort | Version |
| --- | --- | --- | --- |
| 1. Items list | Saved products and services with price, tax code and income account, picked onto quotes and invoices | A few days | 1 |
| 2. Year-end stocktake | Purchases expensed as normal; at year end the user enters the closing stock value and the app posts the adjustment | A few days | 1 |
| 3. Quantity tracking | Quantity on hand per item, updated by bills and invoices, stock adjustments, low-stock alerts; no cost accounting | About 1 to 2 weeks | v1.x, optional module, off by default |
| 4. Full perpetual inventory | Inventory asset account, weighted average cost, cost of goods sold on every sale, stock valuation report, stocktake reconciliation | About 4 to 8 weeks with testing | Only if real users ask |

Level 4 is costly because of backdating: a bill entered late changes the average cost, and every cost-of-goods entry since then must be recalculated. Negative stock and locked periods add more edge cases, all inside the posting engine.

Not planned at any level: FIFO, serial or batch numbers, multiple locations, assemblies, purchase orders.

The year-end help text should explain the ATO's simplified trading stock rule for small businesses (check the current threshold before release).

## Country packs

Each country is a versioned config pack, not code. A pack holds tax rates and codes, return boxes and their mappings, period options, year end, tax invoice rules, a starter chart of accounts with any tax form mappings, report definitions and the help text. Rules change by updating the pack, and every rate carries an effective-from date so past periods keep their old rules.

| Setting | Australia | New Zealand |
| --- | --- | --- |
| Tax | GST 10% | GST 15% (tax fraction 3/23) |
| Registration threshold | $75k turnover ($150k not-for-profit) | $60k turnover |
| Basis | Cash (under $10m turnover) or accrual | Payments, invoice or hybrid |
| Periods | Quarterly (default) or monthly | Two-monthly (default), monthly or six-monthly |
| Financial year | 1 July to 30 June | 1 April to 31 March |
| Return | Simpler BAS: G1, 1A, 1B | GST return: sales, purchases, GST to pay or refund |
| Business number | ABN | IRD/GST number, NZBN |

**After AU and NZ:** UK, Ireland and Canada have similar VAT/GST systems and would mostly need new packs; Canada also needs the provincial taxes below. The UK needs one extra piece: VAT returns must be filed through Making Tax Digital software, so a UK pack would need an HMRC submission module.

### Multiple taxes on one line

A tax code is a group of one or more tax components, so a single line can carry several taxes. This is built into the tax engine from version 1 because retrofitting it later would touch every invoice, bill and report. Version 1 packs only switch on what AU and NZ need.

| Case | Components on one line | How it is calculated |
| --- | --- | --- |
| AU standard | GST 10% | On the net amount |
| AU wine (WET) | WET, then GST | WET on the wholesale value; GST on the price including WET (compound) |
| AU luxury car (LCT) | LCT and GST | LCT on the value above the threshold; GST on the price |
| Canada, HST provinces | HST (federal and provincial combined) | One rate on the net amount |
| Canada, PST provinces | GST plus PST or QST | Each on the net amount, reported to different agencies |
| USA | State, county, city and special district sales taxes | Each on the net amount; rate depends on the delivery address |

Each component holds its rate and effective dates, its base (net amount, or net plus earlier components), its liability account, its return box (for example BAS labels 1C and 1D for WET), and whether it can be claimed back on purchases. GST is claimable; US sales tax and PST on purchases usually are not, so they add to the cost of the expense.

Tax is calculated per line, each component rounded separately, and the invoice shows each tax as its own line. The GST worksheet and other returns read their boxes from the components.

### USA pack (local businesses)

Version 1 includes a US pack for businesses that sell at or from their own location in one state. Sellers shipping to other states are out of scope.

| Area | What the US pack provides |
| --- | --- |
| Sales tax codes | User-entered rates for their location: one combined code, or state, county, city and district components; an exempt code with the buyer's certificate attached |
| Purchases | Sales tax paid is not claimable and is added to the expense |
| Sales tax report | Taxable sales, exempt sales and tax collected per period, by component, for the state's online return |
| Contractors | 1099 contractor flag and tax ID on suppliers; year-end report of payees at or above the 1099-NEC threshold ($2,000 for 2026 payments, indexed from 2027) |
| Chart of accounts | US starter chart mapped to Schedule C lines, with a Schedule C summary report for sole proprietors |
| Year and periods | Calendar year by default; monthly, quarterly or annual sales tax periods, as the state sets |

The app does not look up rates, track registration duties in other states, or file returns. States with locally administered taxes, such as Colorado, may need extra local filings, and the help text should flag this.

Source for the 1099 threshold: [Patriot Software, 1099 threshold under OBBBA](https://www.patriotsoftware.com/?p=81429).

All thresholds and rates above need checking against the ATO, IRD and IRS before release. Sources: [ATO GST turnover review, Apr 2026](https://www.ato.gov.au/businesses-and-organisations/business-bulletins-newsroom/time-to-review-your-gst-turnover), [Xero NZ GST threshold guide](https://www.xero.com/nz/guides/gst-registration-threshold-nz/), [NZ GST due dates 2026/27](https://calculate.co.nz/gst-due-dates-2026.php).

## Architecture

LedgerStudio uses the same stack as MailStudio: an API-first backend, a Preact web app, and SQLite by default with MySQL as an option. Every write goes through one posting engine, so the ledger cannot fall out of balance.

```mermaid
flowchart TD
    WEB["Web app (Preact)<br/>What users see, on desktop or phone"] --> API
    SCRIPTS["Scripts and integrations<br/>The same API, open to any client"] --> API
    API["REST API /api/v1<br/>Logins and roles, validation, JSON in and out"]
    API --> DOCS["Documents<br/>Quotes, invoices, bills,<br/>payments, expenses"]
    API --> BANK["Banking<br/>Statement import,<br/>matching and rules"]
    API --> GST["GST and reports<br/>GST worksheet,<br/>profit, balance sheet"]
    API --> PACKS["Country packs<br/>Rates, return boxes,<br/>accounts, help text"]
    DOCS --> ENGINE
    BANK --> ENGINE
    GST --> ENGINE
    PACKS --> ENGINE
    ENGINE["Posting engine<br/>One transaction per posting · every entry balances · locked periods refused"]
    ENGINE --> DB
    subgraph Storage
        ATT["Attachments<br/>Receipts and PDFs on disk"]
        DB["Database<br/>SQLite (default) or MySQL"]
        BAK["Backups<br/>Nightly, one-click restore"]
    end
```

The web app and any script use the same API. Documents, banking and GST all post through the engine, and country packs supply the tax codes it applies.

## Data model outline

Every document (invoice, bill, payment, money-in or money-out entry, manual journal) posts to one journal entry, and the journal is the single source of truth. Reports and the GST worksheet are queries over journal lines, never stored totals.

| Table | Holds | Key rules |
| --- | --- | --- |
| organisation | Name, country pack and version, entity type, GST status, basis, period, year end | One per install in version 1 |
| accounts | Chart of accounts: code, name, type (asset, liability, equity, income, expense), default tax code | Seeded from the country pack; archived, never deleted once used |
| tax_codes, tax_components | A tax code groups one or more components; each component has rate, effective dates, base (net or compound), liability account, return box, claimable or not | From the pack; rates are dated; journal lines carry one tax amount per component |
| contacts, items | Customers and suppliers, business number or tax ID, email, US 1099 contractor flag; items with price, tax code and income account | |
| quotes, invoices, invoice_lines | Quotes and sales documents, lines with account and tax code | Invoices numbered without gaps, voided never deleted; quotes never post to the ledger |
| bills, bill_lines | Purchase documents | Receipt attachment optional |
| payments, allocations | Money received or paid, allocated to invoices or bills | Part payments allowed |
| bank_accounts, bank_lines | Imported statement lines and their match status | Import is idempotent (no duplicates on re-import) |
| journal_entries, journal_lines | Date, source document, account, debit, credit, tax code, tax amount | Each entry balances to zero; amounts in integer cents |
| periods | Open or locked, GST periods filed | No posting into a locked period |
| attachments | Receipts and documents | Stored on disk, path in the database |
| users, audit_log | Logins and roles (owner, bookkeeper, accountant read-only); every change with user, time and before/after | |

Corrections are reversing entries, so filed GST figures and closed years never change underneath anyone.

## API outline

A JSON REST API under `/api/v1`, used by the web app and open to scripts. Writes that post to the ledger run in one database transaction.

| Area | Endpoints |
| --- | --- |
| Setup | `GET/PUT /organisation`, `GET /packs`, `POST /setup` |
| Accounts and tax | `GET/POST/PATCH /accounts`, `GET /tax-codes` |
| Contacts and items | `GET/POST/PATCH /contacts`, `GET/POST/PATCH /items` |
| Sales | `GET/POST/PATCH /quotes`, `POST /quotes/{id}/convert`, `GET/POST/PATCH /invoices`, `POST /invoices/{id}/send`, `POST /invoices/{id}/void`, `GET /invoices/{id}/pdf`, `POST /credit-notes` |
| Purchases | `GET/POST/PATCH /bills`, `POST /expenses` |
| Payments | `POST /payments`, `POST /payments/{id}/allocate` |
| Money in / out | `POST /transactions` |
| Banking | `POST /bank-accounts/{id}/import`, `GET /bank-lines`, `POST /bank-lines/{id}/match`, `GET/POST /bank-rules` |
| GST | `GET /gst/periods`, `GET /gst/periods/{id}/worksheet`, `POST /gst/periods/{id}/mark-filed` |
| Reports | `GET /reports/profit-loss`, `/balance-sheet`, `/aged-receivables`, `/aged-payables`, `/gst-detail`, `/trial-balance` |
| Close and export | `POST /year-end/closing-stock`, `POST /periods/{id}/lock`, `GET /export/general-ledger`, `GET /export/backup` |
| Admin | `GET/POST /users`, `GET /audit-log`, `POST /attachments` |

Drafts can be edited freely. Once an invoice or bill is approved it posts to the ledger and can only be changed by void or credit note.

## UX principles and first run

The app is written for someone who has never kept books. Accounting terms stay underneath, and an accountant view shows them.

- **Plain words.** Money in, Money out, Who owes me, What I owe, Bank, GST, Reports. In club mode the labels become Income and Expenditure.
- **One top toolbar,** logo top left, every section one click away on every screen, as in MailStudio.
- **Short help where people get stuck:** what GST is, when to register, what receipts to keep, what the accountant will ask for. Factual, linked to the ATO or IRD, never advice.
- **Good habits by default:** a prompt to attach a receipt, a monthly reconcile reminder, a GST-period-due reminder.
- **Readable, calm design:** no glaring white, good contrast, large touch targets so it works on a phone.

**First run, target under 10 minutes:**

1. Create the owner login.
2. Answer five setup questions: country, business or club, GST registered, basis and period, year end.
3. Add business details and a logo for invoices.
4. Set up SMTP for sending (or skip and download PDFs).
5. Create and send the first invoice.
6. Optional: import a bank statement and reconcile it.

## Install, backups and data safety

Install works like MailStudio: one command on a fresh VPS sets up the app, HTTPS and SQLite, and opens the setup wizard. MySQL is an install option. The VPS install is the only target for version 1; a laptop single-user build waits until after v1.0.

Financial records carry more weight than email lists, so safety is built in from version 1:

- **Backups:** automatic nightly backup (the SQLite online backup API, or a MySQL dump) plus attachments, kept for a set number of days, with one-click download and restore. Optional copy to S3-compatible storage.
- **Record keeping:** AU businesses must keep records for 5 years and NZ for 7. The app never hard-deletes posted records and warns before any purge. (Check both periods before release.)
- **SQLite settings:** WAL mode, busy timeout, foreign keys on, `BEGIN IMMEDIATE` for posting, database on local disk only.
- **Integrity check:** a nightly job confirms every journal entry balances and the trial balance totals zero, and flags anything that doesn't.
- **Security:** passwords hashed, optional two-factor login, role-based access, HTTPS only, sessions expire.
- **Updates:** one-command update that backs up first and runs database migrations; country pack updates arrive with app releases.

## Roadmap

Build the ledger first and prove it before any screens, then everyday books, then ship v0.7 as the first public release, following MailStudio's version pattern.

| Phase | Versions | Contents | Gate to pass before the next phase |
| --- | --- | --- | --- |
| Ledger core | v0.1 to v0.2 | Accounts, journal, posting engine, AU, NZ and US packs, API and test suite | GST test cases all pass |
| Everyday books | v0.3 to v0.6 | Web app, setup wizard, contacts, quotes, invoices, bills, expenses, money in/out | A test year balances end to end |
| **First release** | **v0.7** | Bank import and matching, GST worksheet, reports, export, year-end stocktake, period lock, backups, one-line installer | An accountant reviews the test year |
| Stable, then grow | v1.0 and later | Fixes from real users, recurring invoices, donation receipts, laptop build, UK/IE/CA packs, stock quantities | — |

Dates are left open.

## Iteration plan

Eight iterations take LedgerStudio from an empty repository to the first public release, v0.7.0. Each iteration ends with working, tested code merged to main and tagged, using the same version-branch pattern as MailStudio (for example 0.3.0-Dev merged to main and tagged v0.3.0). Each is sized as roughly two weeks of focused solo work; that is an estimate, not a commitment.

| # | Version | Goal | Delivers | Done when |
| --- | --- | --- | --- | --- |
| 1 | v0.1 | Foundations and ledger core | Repo and project skeleton, config, migrations for SQLite and MySQL, owner login, API skeleton, CI; accounts, journal entries and lines, posting engine, periods and locks, audit log, trial balance | Every posting balances in tests; posting to a locked period is refused; migrations run on both databases |
| 2 | v0.2 | Tax engine and country packs | Pack format and loader with versions; tax codes and components, compound taxes, per-component rounding; AU, NZ and US packs (rates, codes, starter charts, return box mappings); worked-example test suite | **Gate 1:** all GST, WET and sales tax test cases pass |
| 3 | v0.3 | Organisation and everyday records (API) | Setup endpoint, contacts, items, money in / money out, attachments, users and roles | A business and a club can be set up and record cash transactions through the API alone |
| 4 | v0.4 | Web app shell | Preact app, top toolbar, setup wizard, contacts, items and money in / money out screens, plain-language labels and club mode | A new user completes setup and records a transaction in the browser |
| 5 | v0.5 | Sales | Quotes and conversion, invoices, tax invoice layouts per pack, PDF, email by SMTP, credit notes, payments and allocations, aged receivables | A quote becomes an invoice, is emailed as a PDF and is paid in part and in full |
| 6 | v0.6 | Purchases and the test year | Bills, quick expenses, receipt capture, aged payables; a full test year of sample data for an AU business, a NZ business, a US business and a club | **Gate 2:** each test year balances end to end and its reports match hand-worked figures |
| 7 | v0.7.0-Dev (part 1) | Banking, returns and reports | CSV, OFX and QIF import, matching and rules, reconciliation screen; GST and sales tax worksheets; profit and loss, balance sheet, GST detail, 1099 and Schedule C reports | Test-year bank statements reconcile; worksheets match the test-year figures |
| 8 | v0.7.0-Dev (part 2) | Year end, safety and install | Year-end closing stock, period lock screen, accountant export and read-only login; nightly backups, restore, integrity check; one-line installer and update script; help text and docs | **Gate 3:** an accountant reviews a test year; a clean VPS install reaches the first invoice in under 10 minutes; then tag v0.7.0 |

After v0.7.0, iterations become shorter fix-and-polish cycles driven by real users, until v1.0 is declared stable.

## Risks and open questions

| Risk | Mitigation |
| --- | --- |
| Wrong GST figures on a user's return | Test suite of worked examples per country pack; worksheet always reconciles to the ledger; drill-down on every box |
| Tax rules change | Dated rates in versioned packs; check ATO and IRD updates each quarter |
| Data loss on a self-hosted server | Nightly backups on by default, restore tested in CI, integrity check |
| Install too hard for non-technical users | One-line installer, video walkthrough, later a laptop build |
| Users read help text as tax advice | Plain facts with links to the ATO and IRD, and a clear note to check with a tax agent |
| Scope creep | Hold the version 1 list; new features need repeated requests from real users |

**Open questions**

- Decided: the name is LedgerStudio. Still to do: check trademarks and secure the domains.
- Decided: quotes are in version 1.
- Should a club in version 1 get receipts for tax-deductible donations (AU DGR wording), or leave that to version 2?
- Decided: VPS install first; the laptop build comes after v1.0.
