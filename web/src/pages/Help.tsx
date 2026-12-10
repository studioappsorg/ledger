/** Help: short answers to the questions people actually ask, in the app's own words. */

import type { ComponentChildren } from 'preact';
import { useLabels, useOrg } from '../org';
import { Link } from '../router';
import { PageHeader } from '../ui';

function Topic({ title, children }: { title: string; children: ComponentChildren }) {
  return (
    <details class="card help-topic" name="help">
      <summary><h2>{title}</h2></summary>
      {children}
    </details>
  );
}

export function Help() {
  const { org } = useOrg();
  const words = useLabels();
  const club = org.entity_type === 'club';
  const lodge = org.labels.lodge;
  return (
    <>
      <PageHeader title="Help" intro="The everyday jobs, and what to do at the end of a period and the end of the year." />
      <div class="help">
        <Topic title="Recording what comes in and goes out">
          <p>
            For anything paid on the spot, with no invoice or bill, use{' '}
            <Link href="/money-in">{words.receive}</Link> (under Sales) or{' '}
            <Link href="/money-out">{words.spend}</Link> (under Purchases): the date, the bank account, what it was for and the amount.
            Attach a photo of the receipt so you can find it later.
          </p>
          <p>
            When you'll be paid later, send an <Link href="/invoices">invoice</Link>; when you'll pay later, enter the
            supplier's <Link href="/bills">bill</Link>. Record the payment against it when the money moves.
          </p>
        </Topic>
        <Topic title="Getting paid">
          <p>
            <Link href="/overdue">Overdue</Link> (under Sales) lists every customer who's late. Tick who to chase
            and send reminders: each gets one friendly email listing what's overdue, with their statement attached. From
            an overdue invoice you can write your own reminder instead.
          </p>
          <p>
            Each customer's page has their statement: what's owing on a date, or everything in a period. Download it or
            email it.
          </p>
        </Topic>
        <Topic title="Repeating invoices and bills">
          <p>
            For rent, retainers, subscriptions or fees: open an invoice or bill that's the same each time and choose{' '}
            <strong>Repeat…</strong>. Pick how often, when the next one is, when it ends, and whether each is left as a
            draft to check, approved, or (invoices) approved and emailed. Write <code>{'{month}'}</code> in a line's
            description and each one says the month it's for. Repeats are listed under Sales and Purchases, where you can
            change the price, pause them or end them.
          </p>
        </Topic>
        <Topic title="Trying things out">
          <p>
            A sample company has six months of a small plumbing business in every part of the app. Make one from the
            first setup screen or from Settings → Books, change anything in it, and delete it there when you're done.
          </p>
        </Topic>
        <Topic title="Switching from another system">
          <p>
            Use <Link href="/settings/opening-balances">Settings → Starting balances</Link> before recording anything
            else: the day you start, the old system's trial balance for the day before, and the invoices and bills still
            unpaid. They come across ready to be paid and chased.
          </p>
        </Topic>
        <Topic title="Matching the bank statement">
          <p>
            Download your statement from internet banking (CSV, OFX or QIF) and import it on the{' '}
            <Link href="/bank/import">Bank</Link> page. Importing the same file twice does no harm. For each line, accept the
            suggested match, pay an invoice or bill from it, record it as {words.moneyIn.toLowerCase()} or{' '}
            {words.moneyOut.toLowerCase()}, or ignore it. A rule records lines that repeat, like bank fees.
          </p>
          <p>When every line is dealt with, the bank account in Ledger agrees with the bank.</p>
        </Topic>
        {org.tax.registered && (
          <Topic title={`Doing the ${words.tax} return`}>
            <p>
              Open <Link href="/reports/tax">Reports → {words.tax} worksheet</Link> for the period. It shows the figure for
              each box on the return, on your {org.tax.basis} basis. Enter them in {lodge}: Ledger doesn't lodge
              returns. Then lock the period in Settings, so the figures you reported can't change.
            </p>
          </Topic>
        )}
        <Topic title="At the end of the year">
          <ol>
            <li>Match every bank line up to the year end, and enter any bills and invoices dated in the year.</li>
            {!club && <li>If you sell goods, enter your closing stock on <Link href="/reports/year-end">Reports → Year end</Link>.</li>}
            <li>
              Send your accountant the files from <Link href="/reports/export">Reports → For your accountant</Link>, or
              give them a read-only login.
            </li>
            <li>Once they're done, lock the year.</li>
          </ol>
          <p class="muted small">
            Nothing needs to be "closed off": {club ? 'the surplus' : 'the profit'} for the year moves to retained earnings on
            the balance sheet by itself.
          </p>
        </Topic>
        <Topic title="Fixing a mistake">
          <p>
            A draft can be changed freely. Once something is approved or recorded, void it (or credit it) and enter it
            again: the original stays in the record, marked void, so your books always show what happened. Nothing on or
            before the lock date can be changed.
          </p>
        </Topic>
        <Topic title="Backups">
          <p>
            On a server installed with the one-line installer, the books are backed up every night and two weeks of
            backups are kept. The owner can also download a backup at any time from{' '}
            <Link href="/settings">Settings</Link>. Keep a copy somewhere other than the server: a backup on the same
            server doesn't help if the server is lost.
          </p>
        </Topic>
        <Topic title="Several sets of books">
          <p>
            Each business, club or person can have its own books on the same server, with its own country, tax settings
            and logins. Start new books in <Link href="/settings/books">Settings → Books</Link>, and switch between
            them with the menu next to the logo.
          </p>
          <p>
            An owner can delete books there too. It's permanent: you're asked to type the name first, so download a
            backup before deleting anything you might need again.
          </p>
        </Topic>
        <Topic title="Two-factor login">
          <p>
            Turn it on in <Link href="/account">your account</Link>: after your password, a 6-digit code is emailed to
            you. The owner can require it for everyone in Settings → Logins. Locked out? Someone with access to the
            server can run <code>ledger two-factor-off you@…</code>.
          </p>
        </Topic>
        <Topic title="Inviting people and signing up">
          <p>
            Owners can invite people to their books by email from{' '}
            <Link href="/settings/users">Settings → Logins</Link>: they follow the link and choose their own password.
            Without email on the server, you get a temporary password to pass on instead.
          </p>
          <p>
            Whoever runs the server sets up its email and decides who can start an account of their own, in Settings:
            nobody (the usual choice for one business), people they invite, or anyone, after confirming their email.
            Each account's books are kept in their own folder, out of sight of the others. With email set up, the login
            page also offers <strong>Forgot password?</strong>
          </p>
        </Topic>
        <Topic title="Who can do what">
          <p>
            The <strong>owner</strong> can do everything, including logins, email settings and the lock date. A{' '}
            <strong>bookkeeper</strong> can record and change anything that isn't locked. An <strong>accountant</strong>{' '}
            can see everything and download reports, but can't change anything. Roles are per set of books: someone
            can own one and keep the books for another. Add logins in{' '}
            <Link href="/settings/users">Settings → Logins</Link>.
          </p>
        </Topic>
      </div>
      <p class="muted small help__again">Getting started again: <Link href="/welcome">the first steps</Link>.</p>
    </>
  );
}
