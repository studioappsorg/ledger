/** Settings → Opening balances: bringing the books across from another system. */

import { Steps } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { ask } from '../box';
import { api, type Account, type Contact } from '../api';
import { formatDay, sum, useMoney } from '../org';
import { Link } from '../router';
import { useSession } from '../session';
import { Button, Checkbox, describe, Loading, Notice, PageHeader, useLoad } from '../ui';

interface Summary {
  entered: boolean;
  switch_date?: string;
  as_at?: string;
  entered_at?: string;
  entered_by?: string;
  invoices?: number;
  bills?: number;
  can_undo?: boolean;
}

interface Owing {
  contact: string;
  number: string;
  date: string;
  due_date: string;
  amount: string;
}

const blank = (): Owing => ({ contact: '', number: '', date: '', due_date: '', amount: '' });
const TYPES: Array<[Account['type'], string]> = [
  ['asset', 'Assets'],
  ['liability', 'Liabilities'],
  ['equity', 'Equity'],
  ['income', 'Income'],
  ['expense', 'Expenses'],
];

function firstOfMonth(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-01`;
}

function dayBefore(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

/** "28/06/2026", "2026-06-28" or "28-6-26" → "2026-06-28" (day first, as in AU, NZ and the UK). */
function isoDate(text: string, monthFirst: boolean): string {
  const value = text.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const parts = value.split(/[/.-]/).map((p) => p.trim());
  if (parts.length !== 3) return '';
  let [a, b, year] = parts as [string, string, string];
  if (monthFirst) [a, b] = [b, a];
  if (year.length === 2) year = `20${year}`;
  const day = a.padStart(2, '0');
  const month = b.padStart(2, '0');
  return `${year}-${month}-${day}`;
}

/** Rows pasted from a spreadsheet: name, number, date, due date, amount (tab or comma separated). */
function parsePasted(text: string, monthFirst: boolean): Owing[] {
  return text
    .split(/\r?\n/)
    .map((line) => line.split(line.includes('\t') ? '\t' : ','))
    .filter((cells) => cells.length >= 2 && cells.some((c) => c.trim()))
    .map((cells) => {
      const c = cells.map((x) => x.trim().replace(/^"|"$/g, ''));
      const amount = (c[c.length - 1] ?? '').replace(/[^0-9.-]/g, '');
      return {
        contact: c[0] ?? '',
        number: c.length >= 3 ? (c[1] ?? '') : '',
        date: c.length >= 4 ? isoDate(c[2] ?? '', monthFirst) : '',
        due_date: c.length >= 5 ? isoDate(c[3] ?? '', monthFirst) : '',
        amount,
      };
    })
    .filter((row) => row.contact && Number(row.amount) > 0);
}

export function Opening() {
  const { session } = useSession();
  const [result, reload] = useLoad(() => api<Summary>('/opening-balances'));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const owner = session.user.role === 'owner';

  return (
    <>
      <PageHeader
        title="Starting balances"
        intro="Switching from another system or a spreadsheet? Bring across where things stood on the day you start."
      />
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={result}>
        {() => {
          const summary = (result as { data: Summary }).data;
          if (summary.entered)
            return (
              <section class="card">
                <h2 class="card__title">Brought across</h2>
                <p>
                  Balances as at {formatDay(summary.as_at)}, for starting on {formatDay(summary.switch_date)}: the trial
                  balance, {summary.invoices} unpaid invoice{summary.invoices === 1 ? '' : 's'} and {summary.bills} unpaid
                  bill{summary.bills === 1 ? '' : 's'}. Entered by {summary.entered_by}.
                </p>
                <p class="muted small">
                  The invoices and bills are under Sales and Purchases with their old numbers, ready to be paid. See them
                  in the <Link href={`/reports/trial-balance`}>trial balance</Link>.
                </p>
                {owner && summary.can_undo && (
                  <div class="actions">
                    <Button
                      variant="danger"
                      busy={busy}
                      onClick={async () => {
                        if (!(await ask('Undo the starting balances?', 'Undo', 'They are reversed (kept on record), and you can enter them again.'))) return;
                        setBusy(true);
                        setError(null);
                        api('/opening-balances', 'DELETE')
                          .then(reload)
                          .catch((e: unknown) => setError(describe(e)))
                          .finally(() => setBusy(false));
                      }}
                    >
                      Undo starting balances
                    </Button>
                  </div>
                )}
                {!summary.can_undo && (
                  <p class="muted small">
                    Payments have been recorded against them, so they can no longer be undone. Correct a mistake with a
                    journal entry.
                  </p>
                )}
              </section>
            );
          if (!owner) return <Notice>Only the owner can enter starting balances.</Notice>;
          return <OpeningForm onDone={reload} />;
        }}
      </Loading>
    </>
  );
}

function OpeningForm({ onDone }: { onDone: () => void }) {
  const money = useMoney();
  const [data] = useLoad(async () => {
    const [accounts, contacts] = await Promise.all([
      api<{ data: Account[] }>('/accounts'),
      api<{ data: Contact[] }>('/contacts?limit=200'),
    ]);
    return { accounts: accounts.data, contacts: contacts.data };
  });
  const [step, setStep] = useState(0);
  const [only, setOnly] = useState<Account['type']>('asset');
  const [switchDate, setSwitchDate] = useState(firstOfMonth());
  const [amounts, setAmounts] = useState<Record<string, { debit: string; credit: string }>>({});
  const [invoices, setInvoices] = useState<Owing[]>([]);
  const [bills, setBills] = useState<Owing[]>([]);
  const [lock, setLock] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  return (
    <Loading result={data}>
      {() => {
        const { accounts, contacts } = (data as { data: { accounts: Account[]; contacts: Contact[] } }).data;
        const listed = accounts.filter(
          (a) => !a.archived && !['receivable', 'payable', 'opening_balance'].includes(a.role ?? ''),
        );
        const receivable = accounts.find((a) => a.role === 'receivable');
        const payable = accounts.find((a) => a.role === 'payable');
        const owedToUs = sum(invoices.map((r) => r.amount));
        const weOwe = sum(bills.map((r) => r.amount));
        const debits = sum([...Object.values(amounts).map((a) => a.debit), owedToUs]);
        const credits = sum([...Object.values(amounts).map((a) => a.credit), weOwe]);
        const difference = sum([debits, `-${credits}`]);
        const balanced = difference === '0.00' && (debits !== '0.00' || invoices.length + bills.length > 0);
        const set = (id: string, side: 'debit' | 'credit', value: string) =>
          setAmounts({ ...amounts, [id]: { ...(amounts[id] ?? { debit: '', credit: '' }), [side]: value.replace(/[^0-9.]/g, '') } });

        const submit = () => {
          setBusy(true);
          setError(null);
          api('/opening-balances', 'POST', {
            switch_date: switchDate,
            lines: Object.entries(amounts)
              .filter(([, a]) => Number(a.debit) || Number(a.credit))
              .map(([account, a]) => ({ account, debit: a.debit || '0', credit: a.credit || '0' })),
            invoices: invoices.filter((r) => r.contact && Number(r.amount) > 0).map(clean),
            bills: bills.filter((r) => r.contact && Number(r.amount) > 0).map(clean),
            lock,
          })
            .then(onDone)
            .catch((e: unknown) => setError(describe(e)))
            .finally(() => setBusy(false));
        };

        return (
          <div class="opening">
            <Steps label="Starting balances" steps={['Start day', 'Balances', 'Owed to you', 'You owe', 'Check']} at={step} onStep={setStep} />
            {step === 0 && (
            <section class="card">
              <h2 class="card__title">The day you start</h2>
              <label class="field opening__date">
                <span>First day in Ledger</span>
                <input type="date" value={switchDate} onInput={(e) => e.currentTarget.value && setSwitchDate(e.currentTarget.value)} />
                <small class="muted">
                  Usually the start of a month, quarter or financial year. The balances are as at the end of{' '}
                  {formatDay(dayBefore(switchDate))}: run the trial balance in the old system for that date.
                </small>
              </label>
            </section>

            )}
            {step === 1 && (
            <section class="card">
              <h2 class="card__title">What each account had in it</h2>
              <p class="muted small">
                Copy each account's balance from the old system's trial balance. Leave out what customers and suppliers
                owe ({receivable?.name ?? 'receivable'} and {payable?.name ?? 'payable'}): that comes from the lists below.
                Missing an account? Add it in the <Link href="/settings/accounts">accounts</Link> first.
              </p>
              <div class="segmented" role="group" aria-label="Which accounts">
                {TYPES.filter(([type]) => listed.some((a) => a.type === type)).map(([type, label]) => (
                  <button key={type} type="button" class={only === type ? 'is-active' : ''} aria-pressed={only === type} onClick={() => setOnly(type)}>{label}</button>
                ))}
              </div>
              <table class="table table--plain table--compact opening__tb">
                <thead>
                  <tr><th>Account</th><th class="num">Debit</th><th class="num">Credit</th></tr>
                </thead>
                {TYPES.filter(([type]) => type === only).map(([type]) => {
                  const group = listed.filter((a) => a.type === type);
                  if (!group.length) return null;
                  return (
                    <tbody key={type}>
                      {group.map((a) => (
                        <tr key={a.id}>
                          <td>{a.code} {a.name}</td>
                          <td class="num">
                            <input aria-label={`${a.name} debit`} inputMode="decimal" value={amounts[a.id]?.debit ?? ''} onInput={(e) => set(a.id, 'debit', e.currentTarget.value)} />
                          </td>
                          <td class="num">
                            <input aria-label={`${a.name} credit`} inputMode="decimal" value={amounts[a.id]?.credit ?? ''} onInput={(e) => set(a.id, 'credit', e.currentTarget.value)} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  );
                })}
                <tbody>
                  <tr class="opening__derived">
                    <td>{receivable?.code} {receivable?.name ?? 'Receivable'} <span class="muted small">(the unpaid invoices)</span></td>
                    <td class="num">{money(owedToUs)}</td>
                    <td />
                  </tr>
                  <tr class="opening__derived">
                    <td>{payable?.code} {payable?.name ?? 'Payable'} <span class="muted small">(the unpaid bills)</span></td>
                    <td />
                    <td class="num">{money(weOwe)}</td>
                  </tr>
                </tbody>
              </table>
            </section>
            )}

            {step === 2 && <OwingList
              title="Invoices customers still owe you"
              who="Customer"
              rows={invoices}
              onRows={setInvoices}
              names={contacts.filter((c) => c.kind !== 'supplier').map((c) => c.name)}
            />}
            {step === 3 && <OwingList
              title="Bills you still owe"
              who="Supplier"
              rows={bills}
              onRows={setBills}
              names={contacts.filter((c) => c.kind !== 'customer').map((c) => c.name)}
            />}

            {step === 4 && (
            <section class="card opening__check">
              <h2 class="card__title">Check and bring across</h2>
              <dl class="opening__totals">
                <div><dt>Debits</dt><dd>{money(debits)}</dd></div>
                <div><dt>Credits</dt><dd>{money(credits)}</dd></div>
                <div class={difference === '0.00' ? 'is-ok' : 'is-off'}>
                  <dt>Difference</dt>
                  <dd>{difference === '0.00' ? 'None' : money(difference.replace('-', ''))}</dd>
                </div>
              </dl>
              {!balanced && difference !== '0.00' && (
                <p class="muted small">Debits and credits must be equal, as on the old system's trial balance.</p>
              )}
              <p class="muted small">
                Nothing here goes on a tax return: what the old system reported stays reported. If you report tax on
                the cash basis, tax on these unpaid invoices and bills won't be picked up when they're paid; include
                it yourself, or ask your accountant.
              </p>
              <Checkbox
                label={`Lock everything up to ${formatDay(dayBefore(switchDate))}`}
                hint="So the starting balances can't be changed by accident."
                checked={lock}
                onChecked={setLock}
              />
              {error && <Notice tone="error">{error}</Notice>}
              <div class="actions">
                <Button variant="primary" busy={busy} disabled={!balanced} onClick={submit}>
                  Bring across
                </Button>
              </div>
            </section>
            )}
            <div class="step-buttons">
              <Button disabled={step === 0} onClick={() => setStep(step - 1)}>‹ Back</Button>
              {step < 4 && <Button variant="primary" onClick={() => setStep(step + 1)}>Next ›</Button>}
            </div>
          </div>
        );
      }}
    </Loading>
  );
}

function clean(row: Owing): Record<string, string> {
  return {
    contact: row.contact.trim(),
    number: row.number.trim(),
    ...(row.date ? { date: row.date } : {}),
    ...(row.due_date ? { due_date: row.due_date } : {}),
    amount: row.amount,
  };
}

function OwingList({ title, who, rows, onRows, names }: {
  title: string;
  who: string;
  rows: Owing[];
  onRows: (rows: Owing[]) => void;
  names: string[];
}) {
  const money = useMoney();
  const [pasting, setPasting] = useState(false);
  const [pasted, setPasted] = useState('');
  const [monthFirst, setMonthFirst] = useState(false);
  const list = `names-${who.toLowerCase()}`;
  const change = (i: number, field: keyof Owing, value: string) =>
    onRows(rows.map((r, j) => (j === i ? { ...r, [field]: field === 'amount' ? value.replace(/[^0-9.]/g, '') : value } : r)));

  return (
    <section class="card">
      <h2 class="card__title">{title}</h2>
      <p class="muted small">
        Each one still unpaid on the day before you start, with what's left owing (including tax). They come across
        with their old numbers, ready to be paid or chased.
      </p>
      <datalist id={list}>{names.map((n) => <option key={n} value={n} />)}</datalist>
      {rows.length > 0 && (
        <table class="table table--plain table--compact opening__owing">
          <thead>
            <tr><th>{who}</th><th>Number</th><th>Date</th><th>Due</th><th class="num">Owing</th><th /></tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td><input aria-label={who} list={list} value={r.contact} onInput={(e) => change(i, 'contact', e.currentTarget.value)} /></td>
                <td><input aria-label="Number" value={r.number} onInput={(e) => change(i, 'number', e.currentTarget.value)} /></td>
                <td><input aria-label="Date" type="date" value={r.date} onInput={(e) => change(i, 'date', e.currentTarget.value)} /></td>
                <td><input aria-label="Due" type="date" value={r.due_date} onInput={(e) => change(i, 'due_date', e.currentTarget.value)} /></td>
                <td class="num"><input aria-label="Owing" inputMode="decimal" value={r.amount} onInput={(e) => change(i, 'amount', e.currentTarget.value)} /></td>
                <td class="cell-actions">
                  <button type="button" class="link-button" aria-label="Remove" onClick={() => onRows(rows.filter((_, j) => j !== i))}>Remove</button>
                </td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr><td colSpan={4}>Total</td><td class="num">{money(sum(rows.map((r) => r.amount)))}</td><td /></tr>
          </tfoot>
        </table>
      )}
      <div class="toolbar opening__add">
        <Button onClick={() => onRows([...rows, blank()])}>Add one</Button>
        <Button onClick={() => setPasting(!pasting)}>Paste from a spreadsheet…</Button>
      </div>
      {pasting && (
        <div class="opening__paste">
          <label class="field">
            <span>Paste rows: {who.toLowerCase()}, number, date, due date, amount owing</span>
            <textarea rows={5} value={pasted} onInput={(e) => setPasted(e.currentTarget.value)} placeholder={`Acme Pty Ltd\t1043\t10/06/2026\t24/06/2026\t1100.00`} />
          </label>
          <Checkbox label="Dates are month first (US style)" checked={monthFirst} onChecked={setMonthFirst} />
          <div class="actions">
            <Button
              variant="primary"
              onClick={() => {
                onRows([...rows.filter((r) => r.contact || r.amount), ...parsePasted(pasted, monthFirst)]);
                setPasted('');
                setPasting(false);
              }}
            >
              Add these
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}
