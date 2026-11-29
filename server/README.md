# LedgerStudio server

The API. Python 3.12+, FastAPI and SQLite, built the same way as MailStudio.

## Run it locally

```sh
cd server
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

ledgerstudio create-api-key --name "local dev"
ledgerstudio serve            # http://127.0.0.1:8080/api/docs
```

Data lives in `./data` (set `LEDGERSTUDIO_DATA_DIR` to change it):

```
data/
  ledgerstudio.db           the main database: logins, sessions, API keys, accounts, entities
  accounts/<account id>/    one customer of the install
    books/<entity id>/
      ledgerstudio.db       one entity's books
      attachments/          its receipts and documents
  backups/
```

An **account** is one customer of the install (a person, a business, a bookkeeping
practice). It owns its entities, which sit together in its folder, so one customer can be
backed up, exported, moved or deleted as a whole. Its owners start and delete its books and
bring people in; members see only the books they've been given. A person can belong to
several accounts. The first login is the install's **administrator**, who can see every
account (Settings → Accounts on this install).

The administrator also sets up the install's own email (sign-up confirmations, password
resets, invitations and two-factor codes; each entity still emails its invoices with its own
settings) and chooses who can sign up: `closed` (the default: only logins owners add),
`invite` (people the administrator invites start their own account) or `open` (anyone, after
confirming their email address). Owners can invite people to their books by email instead
of passing on a temporary password. Links last 24 hours (confirming an address), an hour
(password reset) or 7 days (invitations), and work once.

An **entity** is one set of books (a business, a club, a test company). Each person has a
role in each entity they can use; a session has one entity open at a time, and an API key
works on one entity. The accounting code only ever sees the open entity's database.

Migrations run automatically on start, for the main database and every entity's books; a
database is copied to `data/backups/` first whenever a new migration is about to be applied.
A 0.7 install (one set of books in `data/ledgerstudio.db`) is upgraded on its first start:
its books move to `data/books/<new id>/` and its logins, roles and API keys carry on. An
install from before accounts (0.8 to 0.9.13) becomes one account on its first start: the
owners of its books own it, everyone else is a member, and the books move into its folder.

`ledgerstudio backup` backs up the whole install while the app runs; `ledgerstudio restore
FILE` puts back either a whole-install backup or one entity's.

### Environment

| Variable | Default | Purpose |
| --- | --- | --- |
| `LEDGERSTUDIO_DATA_DIR` | `./data` | Database, attachments and backups |
| `LEDGERSTUDIO_BASE_URL` | `http://localhost:8080` | The install's public address, used in emailed links (left at the default, links use the address the request came to) |
| `LEDGERSTUDIO_TRUSTED_PROXIES` | `127.0.0.1` | Proxies whose `X-Forwarded-For` is trusted |
| `LEDGERSTUDIO_WEB_DIR` | `../web/dist` | The built web app, served at `/` (from 0.4) |
| `LEDGERSTUDIO_BACKUP_DIR` | `$LEDGERSTUDIO_DATA_DIR/backups` | Where backups go |
| `LEDGERSTUDIO_SCHEDULER` | `on` | `off` stops the hourly job that makes repeating invoices and bills (tests use it) |
| `LEDGERSTUDIO_WEB_WATCH` | off | Development: `1` makes `serve` build the web app and rebuild it on every save |

### Commands

| Command | Does |
| --- | --- |
| `ledgerstudio serve` | Run the API (applies migrations) |
| `ledgerstudio migrate` | Apply database migrations |
| `ledgerstudio backup [PATH] [--keep N] [--quiet]` | Back up the whole install (logins, every entity's books and attachments) to one zip while the app runs; `--keep` deletes all but the newest N |
| `ledgerstudio restore FILE [--yes] [--owner EMAIL]` | With the app stopped: check a backup (it must open, balance, and not be from a newer version), save what's there, then restore it. A whole-install backup replaces everything; one entity's backup (from Settings, a deleted entity's final backup, or a 0.7 backup) replaces that entity or comes back alongside the others, owned by its old owners, else `--owner`, else the first login |
| `ledgerstudio check` | Re-check every entity's books; exits 1 if anything is wrong (for a nightly job). The result shows in Settings |
| `ledgerstudio entities` | List the entities, with their owners |
| `ledgerstudio create-api-key --name NAME [--scopes "read write"] [--entity ID or NAME]` | Create an API key for one entity (`--entity` is needed when there's more than one) |
| `ledgerstudio list-api-keys` / `revoke-api-key ID` | Manage keys |
| `ledgerstudio reset-password --email EMAIL` | Give a locked-out user a new password |

## The API

Authenticate with `Authorization: Bearer <key>`, or a login session (the web app's way;
changes then need the `X-CSRF-Token` header). Errors are RFC 9457 problem details.
Amounts are decimal strings such as `"1234.50"`; dates are `YYYY-MM-DD`.

| Endpoint | |
| --- | --- |
| `GET /api/v1/health` | Health check (no key needed) |
| `GET /api/v1/entities` | The entities you can open, with your role in each |
| `POST /api/v1/entities` | Start a new, empty entity (owners only) and open it; `POST /api/v1/setup` comes next |
| `POST /api/v1/entities/{id}/open` | Switch the session to another entity |
| `DELETE /api/v1/entities/{id}` | `{confirm_name}`: delete an entity and everything in it, for good (its owners only). A final backup goes to the backups folder |
| `GET /api/v1/integrity` | Re-check the whole journal |
| `GET/PATCH /api/v1/organisation` | Name, business or club, country, currency, year end |
| `PUT /api/v1/organisation/lock` | Owner only: lock the books up to a date |
| `GET/POST /api/v1/accounts`, `GET/PATCH/DELETE /api/v1/accounts/{id}` | Chart of accounts; used accounts can be archived but not deleted |
| `GET /api/v1/accounts/{id or code}/lines?from=&to=` | An account's postings with a running balance |
| `GET/POST /api/v1/journal`, `GET /api/v1/journal/{id}` | Journal entries |
| `POST /api/v1/journal/{id}/reverse` | Reverse an entry |
| `GET /api/v1/packs`, `GET /api/v1/packs/{country}` | Country packs |
| `PUT /api/v1/organisation/pack` | Set up from a pack (before anything is posted); `region` for Canada |
| `GET /api/v1/tax/codes`, `GET /api/v1/tax/components` | Tax codes, components and rates |
| `PUT /api/v1/tax/components/{code}/rates/{from}` | Set a rate from a date (e.g. a US county rate) |
| `POST /api/v1/tax/calculate` | Work out the tax on an amount without saving anything |
| `GET/POST /api/v1/setup` | First-run status, and the setup questions answered in one go. Canada also needs `region` (the province or territory, which sets the usual tax code). `country: "XX"` (another country) takes `country_name`, `currency`, `tax_name` and `tax_rate` instead of a pack's rules |
| `GET/POST /api/v1/contacts`, `GET/PATCH /api/v1/contacts/{id}` | Customers and suppliers |
| `GET/POST /api/v1/items`, `GET/PATCH /api/v1/items/{id or code}` | Products and services |
| `GET/POST /api/v1/transactions`, `GET /api/v1/transactions/{id}` | Money in and out of a bank account |
| `POST /api/v1/transactions/{id}/void` | Void money in or out (posts the reversal) |
| `GET/POST /api/v1/attachments`, `GET /api/v1/attachments/{id}/file`, `DELETE ...` | Receipts and documents |
| `GET/POST /api/v1/users`, `PATCH/DELETE /api/v1/users/{id}` | Who can use the open entity, and their role in it (changes: owner only). Adding someone who already has a login gives them access with their own password; `"invite": true` emails a newcomer a link to choose their own |
| `GET/POST /api/v1/api-keys`, `DELETE /api/v1/api-keys/{id}` | The open entity's API keys (owner only) |
| `/api/v1/quotes`, `/api/v1/invoices`, `/api/v1/credit-notes` | List, create (draft), get, change a draft (PUT), delete an unnumbered draft |
| `/api/v1/bills`, `/api/v1/supplier-credits` | The same for purchases (no PDF or email); a bill's `reference` is the supplier's invoice number |
| `.../{id}/approve` | Invoices and credit notes: number and post |
| `.../{id}/send`, `.../{id}/pdf`, `.../{id}/void` | Email the PDF, download it, void |
| `/api/v1/quotes/{id}/accept`, `/decline`, `/convert` | Quote outcomes; convert makes a draft invoice |
| `/api/v1/invoices/{id}/payments` | Record a payment on one invoice (defaults to the full amount owing) |
| `/api/v1/credit-notes/{id}/apply` | Use a credit note against an invoice |
| `GET/POST /api/v1/payments`, `POST /api/v1/payments/{id}/void` | Payments covering one or more invoices |
| `GET /api/v1/reports/aged-receivables?as_at=` | Who owes what, by how late |
| `GET /api/v1/reports/aged-payables?as_at=` | Who you owe, by how late |
| `GET/PUT /api/v1/settings/email`, `POST /api/v1/settings/email/test` | SMTP settings (owner only; the password is write-only) |
| `GET /api/v1/bank-accounts` | Bank accounts: balance, lines to match, last import |
| `POST /api/v1/bank-accounts/{account}/import` | Import a CSV, OFX/QFX or QIF statement (multipart; CSV columns optional) |
| `GET /api/v1/bank-lines?bank_account=&status=` | Statement lines, with suggestions for unmatched ones |
| `POST /api/v1/bank-lines/{id}/match`, `/create`, `/pay`, `/ignore`, `/unmatch` | Deal with a line |
| `GET/POST /api/v1/bank-rules`, `DELETE /api/v1/bank-rules/{id}`, `POST /api/v1/bank-accounts/{account}/apply-rules` | Rules for repeat lines |
| `GET /api/v1/reports/profit-loss?from=&to=` | Profit and loss (defaults to the financial year so far) |
| `GET /api/v1/reports/balance-sheet?as_at=` | Balance sheet, with retained and current year earnings |
| `GET /api/v1/reports/tax?from=&to=&basis=` | GST / sales tax worksheet: the return's boxes, each tax, net to pay |
| `GET /api/v1/reports/tax/details?from=&to=&tax_code=&side=` | The entries behind a tax code's figures |
| `GET /api/v1/reports/1099?year=`, `GET /api/v1/reports/schedule-c?year=` | US: contractors needing a 1099-NEC; Schedule C lines |
| `GET /api/v1/reports/trial-balance?as_at=` | Trial balance |
| `GET /api/v1/overview/needs-doing` | What's waiting in these books, each with a link, plus bank balances and this month's money in and out |
| `GET /api/v1/contacts/{id}/summary` | A contact at a glance: what they owe or you owe, open documents, recent payments |
| `GET /api/v1/inbox?status=waiting\|done\|dismissed`, `GET /api/v1/inbox/{id}` | What's waiting to go into the books |
| `POST /api/v1/inbox` | Multipart `files` (and optional `note`, `together`): each file becomes an item, or one item for all |
| `POST /api/v1/inbox/{id}/file` | `{object_type: transaction\|document, object_id}`: it's been recorded; its files move to that record |
| `POST /api/v1/inbox/{id}/dismiss`, `/restore`, `PATCH /api/v1/inbox/{id}` | Put aside, bring back, change the note |
| `GET /api/v1/attachments/{id}/file?inline=true` | Show a file in the browser rather than download it |
| `GET/POST /api/v1/layouts`, `GET/PUT/DELETE /api/v1/layouts/{id}` | Designs for quotes, invoices and credit notes (start from a starter or copy one); the page and its blocks are validated on saving |
| `PUT /api/v1/layouts/use/{quote\|invoice\|credit_note}` | `{layout_id}`: the design a kind of document uses (null for the built-in Classic) |
| `POST /api/v1/layouts/preview` | `{definition, kind, document_id?}`: a PDF of a design without saving it, with a real or made-up document |
| `GET /api/v1/year-end?year_end=` | A year end: opening and closing stock, lock state, the pack's help |
| `POST /api/v1/year-end/closing-stock` | `{year_end, value}`: bring stock to the counted value; the difference goes to cost of sales |
| `GET /api/v1/export/{journal,general-ledger,profit-loss,tax,tax-detail}.csv?from=&to=` | CSV exports for a period |
| `GET /api/v1/export/{trial-balance,balance-sheet}.csv?as_at=`, `GET /api/v1/export/contacts.csv` | CSV exports at a date |
| `GET /api/v1/export/accountant.zip?from=&to=` | All of them in one zip, with a README |
| `GET /api/v1/backups/status` | When the last backup and check ran |
| `GET /api/v1/backups/download` | A complete backup, made on the spot (owner login only) |
| `GET /api/v1/audit-log?from=&to=&actor_id=&area=&object_id=` | Every change, newest first: who, how, from where, before and after |
| `GET /api/v1/audit-log/people` | Everyone in the trail, and the areas to filter by |
| `GET /api/v1/history/{type}/{id}` | One record's history, with its journal entries, payments and attachments |
| `GET /api/v1/export/audit-trail.csv?from=&to=` | The audit trail for a period |
| `GET /api/v1/users/activity` | Sign-ins, failed sign-ins and access changes for these books (owner) |
| `/api/v1/auth/...` | First-run setup, login (with `/login/code` and `/login/resend` for two-factor), logout, password change, `/two-factor` on and off |
| `GET/PATCH /api/v1/account` | Your account: its name, books and (for owners) people; rename it |
| `POST /api/v1/auth/register`, `/verify`, `/forgot`, `/reset`, `GET /auth/invitation`, `POST /auth/accept` | Signing up (when open), confirming an email address, forgotten passwords, accepting an invitation |
| `GET /api/v1/admin/accounts` | Every account on the install (administrator) |
| `GET/PUT /api/v1/admin/email`, `POST /api/v1/admin/email/test` | The install's own email (administrator) |
| `GET/PUT /api/v1/admin/signup`, `POST /api/v1/admin/invitations` | Who can sign up, and inviting someone to start an account (administrator) |
| `POST /api/v1/entities/sample` | Make a sample company (`{"country": "AU"}`) and open it |
| `GET/PUT /api/v1/organisation/document-titles` | What printed documents are called, the words the law expects, and warnings |
| `GET/POST /api/v1/repeats`, `GET/PATCH /api/v1/repeats/{id}`, `POST /api/v1/repeats/run` | Repeating invoices and bills: set up (from a `document_id`), change, pause, end; make what's due now |
| `GET /api/v1/overdue`, `POST /api/v1/overdue/remind` | Customers with overdue invoices; email them reminders with their statement |
| `GET /api/v1/invoices/{id}/reminder`, `POST .../remind` | The suggested reminder for an invoice; send it |
| `GET /api/v1/contacts/{id}/statement[.pdf]?kind=outstanding\|activity`, `POST .../statement/send` | A customer's statement as data or PDF; email it |
| `GET/POST/DELETE /api/v1/opening-balances` | Opening balances when switching: the trial balance and unpaid invoices and bills (owner) |
| `GET/PUT /api/v1/users/two-factor` | Whether these books require two-factor login (owner sets it) |

Posting an entry:

```sh
curl -X POST http://127.0.0.1:8080/api/v1/journal \
  -H "Authorization: Bearer $KEY" -H "Idempotency-Key: sale-0001" \
  -H "Content-Type: application/json" \
  -d '{"date": "2026-07-01", "memo": "Cash sale",
       "lines": [{"account": "1000", "debit": "110.00"},
                 {"account": "4000", "credit": "100.00"},
                 {"account": "2100", "credit": "10.00"}]}'
```

Lines name an account by id or code. Give a line a `tax_code` and the tax is added as
extra lines (for example GST to the GST account); set `"amounts": "inclusive"` when the
amounts already include tax. The example above can also be sent as two lines:

```json
{"date": "2026-07-01", "memo": "Cash sale",
 "lines": [{"account": "1000", "debit": "110.00"},
           {"account": "4000", "credit": "100.00", "tax_code": "GST"}]}
```

Send an `Idempotency-Key` so a retried request can
never post twice.
