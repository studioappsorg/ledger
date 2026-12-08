/** Year end (closing stock, locking the year) and the exports for an accountant. */

import { Steps } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { Link } from '../router';
import { api, type YearEndStatus } from '../api';
import { formatDay, useLabels, useMoney, useOrg } from '../org';
import { useSession } from '../session';
import { Button, Field, Loading, Notice, Select, useLoad, useSubmit } from '../ui';
import { BASE } from '../studio';

export function YearEnd() {
  const [step, setStep] = useState(0);
  const [chosen, setChosen] = useState<string | null>(null);
  const [result, reload] = useLoad(
    () => api<YearEndStatus>(`/year-end${chosen ? `?year_end=${chosen}` : ''}`),
    [chosen],
  );
  return (
    <Loading result={result}>
      {() => {
        const status = (result as { data: YearEndStatus }).data;
        return (
          <>
            <Steps label="Year end" steps={['Which year', 'Stock', 'Accountant', 'Lock']} at={step} onStep={setStep} />
            {step === 0 && <section class="card report">
              <Select
                label="Financial year ending"
                value={status.year_end}
                onValue={setChosen}
                options={status.year_ends.map((day) => [day, formatDay(day)] as [string, string])}
              />
              <p class="muted small">
                {formatDay(status.year_start)} to {formatDay(status.year_end)}
                {status.locked ? ' — locked.' : '.'}
              </p>
              <p class="small">Before you go on, check every line on <Link href="/bank">Bank</Link> up to {formatDay(status.year_end)} is matched.</p>
            </section>}
            {step === 1 && <ClosingStock key={status.year_end} status={status} onDone={reload} />}
            {step === 2 && (
              <section class="card">
                <h2 class="card__title">Send it to your accountant</h2>
                <p>Download everything for {formatDay(status.year_start)} to {formatDay(status.year_end)}, and email it to them.</p>
                <div class="actions">
                  <a class="btn btn--primary" href={`${BASE}/api/v1/export/accountant.zip?from=${status.year_start}&to=${status.year_end}`} download>Download everything (zip)</a>
                </div>
              </section>
            )}
            {step === 3 && <LockYear status={status} />}
            <div class="step-buttons">
              <Button disabled={step === 0} onClick={() => setStep(step - 1)}>‹ Back</Button>
              {step < 3 && <Button variant="primary" onClick={() => setStep(step + 1)}>Next ›</Button>}
            </div>
          </>
        );
      }}
    </Loading>
  );
}

function ClosingStock({ status, onDone }: { status: YearEndStatus; onDone: () => void }) {
  const money = useMoney();
  const [value, setValue] = useState(status.stock?.closing ?? '');
  const [message, setMessage] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => {
    const done = await api<{ change: string }>('/year-end/closing-stock', 'POST', { year_end: status.year_end, value });
    setMessage(
      Number(done.change) === 0
        ? 'That was already the closing stock value: nothing to change.'
        : `Recorded: stock ${Number(done.change) > 0 ? 'went up' : 'went down'} by ${money(done.change.replace('-', ''))}.`,
    );
    onDone();
  });
  const stock = status.stock;
  if (!stock) {
    return (
      <section class="card">
        <h2>Closing stock</h2>
        <p class="muted small">There's no stock account in this chart of accounts, so there's nothing to do here.</p>
      </section>
    );
  }
  const change = value && /^\d+(\.\d{1,2})?$/.test(value) ? Number(value) - Number(stock.closing) : null;
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>Closing stock</h2>
      <p class="muted small">
        If you sell goods, count and value what's left at the end of the year (usually at what it cost you) and enter
        the total. Ledger moves the difference between {stock.cost_of_sales_account.name} and{' '}
        {stock.account.name}, so the year's cost of sales is what you actually used.
      </p>
      {status.help.stock_rule && <p class="small">{status.help.stock_rule}</p>}
      {status.help.source && (
        <p class="small">
          <a href={status.help.source} target="_blank" rel="noreferrer">{status.help.source_label ?? 'More'}</a>
        </p>
      )}
      <table class="table table--plain">
        <tbody>
          <tr><td>Stock at the start of the year</td><td class="num">{money(stock.opening)}</td></tr>
          <tr><td>Stock recorded at {formatDay(status.year_end)}</td><td class="num">{money(stock.closing)}</td></tr>
        </tbody>
      </table>
      {error && <Notice tone="error">{error}</Notice>}
      {message && <Notice tone="success">{message}</Notice>}
      {status.locked ? (
        <Notice>This year is locked. The owner can move the lock date in Settings to change it.</Notice>
      ) : (
        <>
          <Field label="Closing stock value" hint="0 if nothing is left" value={value} onValue={setValue} />
          {change !== null && change !== 0 && (
            <p class="muted small">
              This will {change > 0 ? 'add' : 'take'} {money(Math.abs(change).toFixed(2))} {change > 0 ? 'to' : 'from'} stock
              and {change > 0 ? 'reduce' : 'increase'} cost of sales by the same.
            </p>
          )}
          <div class="actions">
            <Button type="submit" variant="primary" busy={busy} disabled={change === null}>Record closing stock</Button>
          </div>
        </>
      )}
      {stock.entries.length > 0 && (
        <p class="muted small">
          Entries for this year end: {stock.entries.map((e) => `#${e.number}`).join(', ')}.
        </p>
      )}
    </form>
  );
}

function LockYear({ status }: { status: YearEndStatus }) {
  const { org, refresh } = useOrg();
  const { session } = useSession();
  const words = useLabels();
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api('/organisation/lock', 'PUT', { locked_through: status.year_end });
    await refresh();
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>Lock the year</h2>
      <p class="muted small">
        {status.help.lock ??
          `Lock the year once your accountant has finished with it or the ${words.tax} return is filed.`}
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      {status.locked ? (
        <Notice tone="success">Locked up to and including {formatDay(org.locked_through)}.</Notice>
      ) : session.user.role === 'owner' ? (
        <div class="actions">
          <Button type="submit" busy={busy}>Lock up to {formatDay(status.year_end)}</Button>
        </div>
      ) : (
        <p class="muted small">Only the owner can lock the books.</p>
      )}
    </form>
  );
}

/** The last complete financial year before `range` (the year the accountant usually wants). */
function previousYear(range: { from: string; to: string }): { from: string; to: string } {
  const to = new Date(new Date(`${range.from}T00:00:00Z`).getTime() - 86400000);
  const from = new Date(Date.UTC(to.getUTCFullYear() - 1, to.getUTCMonth(), to.getUTCDate() + 1));
  return { from: from.toISOString().slice(0, 10), to: to.toISOString().slice(0, 10) };
}

export function ExportCard({ range }: { range: { from: string; to: string } }) {
  const words = useLabels();
  const last = previousYear(range);
  const [from, setFrom] = useState(last.from);
  const [to, setTo] = useState(last.to);
  const q = `?from=${from}&to=${to}`;
  const files: Array<[string, string, string]> = [
    [`${BASE}/api/v1/export/profit-loss.csv${q}`, words.profitAndLoss, 'for the period'],
    [`${BASE}/api/v1/export/balance-sheet.csv?as_at=${to}`, 'Balance sheet', 'at the end of the period'],
    [`${BASE}/api/v1/export/trial-balance.csv?as_at=${to}`, 'Trial balance', 'at the end of the period'],
    [`${BASE}/api/v1/export/general-ledger.csv${q}`, 'General ledger', 'each account with a running balance'],
    [`${BASE}/api/v1/export/journal.csv${q}`, 'Journal', 'every entry, line by line'],
    [`${BASE}/api/v1/export/tax.csv${q}`, `${words.tax} summary`, "the return's boxes and each tax"],
    [`${BASE}/api/v1/export/tax-detail.csv${q}`, `${words.tax} detail`, 'every taxed line'],
    [`${BASE}/api/v1/export/contacts.csv`, 'Contacts', 'customers and suppliers'],
  ];
  return (
    <>
      <section class="card report">
        <h2>For your accountant</h2>
        <p class="muted small">
          Everything your accountant needs for the year, as spreadsheet (CSV) files. Or give them their own read-only
          login: in Settings → Logins, add them with the Accountant role.
        </p>
        <div class="toolbar">
          <Field label="From" type={'date' as 'text'} value={from} onValue={setFrom} />
          <Field label="To" type={'date' as 'text'} value={to} onValue={setTo} />
        </div>
        <div class="actions">
          <a class="btn btn--primary" href={`${BASE}/api/v1/export/accountant.zip${q}`} download>
            Download everything (zip)
          </a>
        </div>
        <ul class="plain-list">
          {files.map(([href, label, note]) => (
            <li key={label}>
              <a href={href} download>{label}</a> <span class="muted">— {note}</span>
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}
