# LedgerStudio web app

Preact and TypeScript, bundled with esbuild into `dist/`, which the server serves at `/`.
Built the same way as MailStudio's.

```sh
cd web
npm ci
npm run build        # or: npm run dev   (rebuilds on change; run `ledgerstudio serve` alongside)
npm run typecheck
```

Point the server at the build with `LEDGERSTUDIO_WEB_DIR=../web/dist` (the default in a
source checkout). The Docker image builds and includes it.

## Screens

| Path | Screen |
| --- | --- |
| first run | Create the owner login, then the setup questions (business or club, country, tax) |
| `/` | Home: bank balances, this month's money in and out, latest entries |
| `/money-in`, `/money-out` | Lists, and `/new` to record one (`Income` / `Expenditure` for a club) |
| `/transactions/:id` | One entry: what it was for, receipts, how it posted, void |
| `/invoices`, `/quotes`, `/credit-notes` | Sales, with what's owed and overdue; `/new`, `/:id`, `/:id/edit` for each |
| `/bills`, `/supplier-credits` | Purchases, the same way, with the supplier's bill attached |
| `/contacts`, `/contacts/:id` | Customers and suppliers |
| `/items` | Products and services |
| `/bank` | Bank accounts, statement import, lines to match, rules |
| `/reports/:tab` | Profit and loss, balance sheet, tax worksheet, who owes whom, trial balance, for the US 1099s and Schedule C; the year end (closing stock, locking the year) and the exports for an accountant |
| `/help` | Help with the everyday jobs, returns and the year end |
| `/settings` | The organisation, tax, US sales tax rates, quote and invoice details, email, the lock date, backups, and the entities: create, open and delete sets of books (deleting asks for the name to be typed and warns that it's permanent) |
| `/settings/accounts`, `/settings/users` | Chart of accounts; logins |
| `/account` | Your password |

Plain words throughout: "money in" and "money out", never "debit" and "credit", except in
the "How it was recorded" view an accountant may want.
