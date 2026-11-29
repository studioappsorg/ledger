/** Reports: profit and loss, balance sheet, the GST or sales tax worksheet, who owes whom,
 * the trial balance, and for the US the 1099 and Schedule C summaries. */

import { AuditTrailReport } from '../audit';
import type { ComponentChildren } from 'preact';
import { useState } from 'preact/hooks';
import { api, type Aged, type BalanceSheet, type Form1099, type ProfitLoss, type ReportRow, type ScheduleC, type TaxWorksheet, type TrialBalance } from '../api';
import { formatDay, today, useLabels, useMoney, useOrg } from '../org';
import { Link, usePath } from '../router';
import { Loading, Notice, PageHeader, useLoad } from '../ui';
import { ExportCard, YearEnd } from './YearEnd';

type Tab = 'profit-loss' | 'balance-sheet' | 'tax' | 'owed' | 'trial-balance' | '1099' | 'schedule-c' | 'year-end' | 'audit' | 'export';

/** The financial year that today falls in. */
export function yearOf(end: { month: number; day: number }, day = today()): { from: string; to: string } {
  const lastDay = (y: number) => {
    const days = new Date(Date.UTC(y, end.month, 0)).getUTCDate();
    return new Date(Date.UTC(y, end.month - 1, Math.min(end.day, days)));
  };
  const d = new Date(`${day}T00:00:00Z`);
  let year = d.getUTCFullYear();
  if (d > lastDay(year)) year += 1;
  const to = lastDay(year);
  const from = new Date(lastDay(year - 1).getTime() + 86400000);
  return { from: from.toISOString().slice(0, 10), to: to.toISOString().slice(0, 10) };
}

/** The last complete tax period (month, two months, quarter ...). */
function lastPeriod(period: string): { from: string; to: string } {
  const months = ({ monthly: 1, 'two-monthly': 2, quarterly: 3, 'six-monthly': 6, annual: 12 } as Record<string, number>)[period] ?? 3;
  const now = new Date();
  let month = now.getMonth() - (now.getMonth() % months) - months;
  let year = now.getFullYear();
  while (month < 0) {
    month += 12;
    year -= 1;
  }
  const start = new Date(Date.UTC(year, month, 1));
  const end = new Date(Date.UTC(year, month + months, 0));
  return { from: start.toISOString().slice(0, 10), to: end.toISOString().slice(0, 10) };
}

export function Reports() {
  const { org } = useOrg();
  const words = useLabels();
  const path = usePath();
  const tab = (path.split('/')[2] as Tab | undefined) ?? 'profit-loss';
  const tabs: Array<[Tab, string]> = [
    ['profit-loss', words.profitAndLoss],
    ['balance-sheet', 'Balance sheet'],
    ...(org.tax.registered ? [['tax', `${words.tax} worksheet`] as [Tab, string]] : []),
    ['owed', 'Who owes whom'],
    ['trial-balance', 'Trial balance'],
    ...(org.features.form_1099 ? [['1099', '1099s'] as [Tab, string]] : []),
    ...(org.features.schedule_c ? [['schedule-c', 'Schedule C'] as [Tab, string]] : []),
    ['year-end', 'Year end'],
    ['audit', 'Audit trail'],
    ['export', 'For your accountant'],
  ];
  return (
    <>
      <PageHeader title="Reports" />
      <nav class="tabs" aria-label="Reports">
        {tabs.map(([key, label]) => (
          <Link key={key} href={`/reports/${key}`} class={tab === key ? 'is-active' : undefined}>{label}</Link>
        ))}
      </nav>
      {tab === 'profit-loss' && <ProfitLossReport />}
      {tab === 'balance-sheet' && <BalanceSheetReport />}
      {tab === 'tax' && <TaxReport />}
      {tab === 'owed' && (
        <>
          <AgedCard title="Who owes you" path="/reports/aged-receivables" />
          <AgedCard title="Who you owe" path="/reports/aged-payables" />
        </>
      )}
      {tab === 'trial-balance' && <TrialBalanceReport />}
      {tab === '1099' && <Report1099 />}
      {tab === 'schedule-c' && <ScheduleCReport />}
      {tab === 'year-end' && <YearEnd />}
      {tab === 'audit' && <AuditTrailReport {...yearOf(org.year_end)} />}
      {tab === 'export' && <ExportCard range={yearOf(org.year_end)} />}
    </>
  );
}

function DateRange({ from, to, onChange, children }: { from: string; to: string; onChange: (from: string, to: string) => void; children?: ComponentChildren }) {
  return (
    <div class="toolbar">
      <label class="field"><span>From</span><input type="date" value={from} onInput={(e) => e.currentTarget.value && onChange(e.currentTarget.value, to)} /></label>
      <label class="field"><span>To</span><input type="date" value={to} onInput={(e) => e.currentTarget.value && onChange(from, e.currentTarget.value)} /></label>
      {children}
    </div>
  );
}

function Rows({ rows }: { rows: ReportRow[] }) {
  const money = useMoney();
  return (
    <>
      {rows.map((row, i) => (
        <tr key={row.account?.id ?? `${row.label}-${i}`}>
          <td>{row.account ? `${row.account.code} ${row.account.name}` : <em>{row.label}</em>}</td>
          <td class="num">{money(row.amount)}</td>
        </tr>
      ))}
    </>
  );
}

function Total({ label, amount, strong = false }: { label: string; amount: string; strong?: boolean }) {
  const money = useMoney();
  return (
    <tr class={strong ? 'report-total report-total--main' : 'report-total'}>
      <th>{label}</th>
      <th class="num">{money(amount)}</th>
    </tr>
  );
}

function ProfitLossReport() {
  const { org } = useOrg();
  const words = useLabels();
  const [range, setRange] = useState(yearOf(org.year_end));
  const [result] = useLoad(() => api<ProfitLoss>(`/reports/profit-loss?from=${range.from}&to=${range.to}`), [range.from, range.to]);
  const club = org.entity_type === 'club';
  return (
    <section class="card report">
      <DateRange from={range.from} to={range.to} onChange={(from, to) => setRange({ from, to })} />
      <Loading result={result}>
        {() => {
          const pl = (result as { data: ProfitLoss }).data;
          return (
            <table class="table table--plain">
              <tbody>
                <tr class="report-section"><th colSpan={2}>Income</th></tr>
                <Rows rows={pl.income} />
                <Total label="Total income" amount={pl.total_income} />
                <tr class="report-section"><th colSpan={2}>{club ? 'Expenditure' : 'Expenses'}</th></tr>
                <Rows rows={pl.expenses} />
                <Total label={club ? 'Total expenditure' : 'Total expenses'} amount={pl.total_expenses} />
                <Total label={club ? 'Surplus' : 'Net profit'} amount={pl.net_profit} strong />
              </tbody>
            </table>
          );
        }}
      </Loading>
      <p class="muted small">{words.profitAndLoss} from {formatDay(range.from)} to {formatDay(range.to)}. Amounts exclude {words.tax}.</p>
    </section>
  );
}

function BalanceSheetReport() {
  const [asAt, setAsAt] = useState(today());
  const [result] = useLoad(() => api<BalanceSheet>(`/reports/balance-sheet?as_at=${asAt}`), [asAt]);
  return (
    <section class="card report">
      <div class="toolbar">
        <label class="field"><span>As at</span><input type="date" value={asAt} onInput={(e) => e.currentTarget.value && setAsAt(e.currentTarget.value)} /></label>
      </div>
      <Loading result={result}>
        {() => {
          const bs = (result as { data: BalanceSheet }).data;
          return (
            <>
              {!bs.balanced && <Notice tone="error">The balance sheet doesn't balance. Run the integrity check.</Notice>}
              <table class="table table--plain">
                <tbody>
                  <tr class="report-section"><th colSpan={2}>What you own</th></tr>
                  <Rows rows={bs.assets} />
                  <Total label="Total assets" amount={bs.total_assets} />
                  <tr class="report-section"><th colSpan={2}>What you owe</th></tr>
                  <Rows rows={bs.liabilities} />
                  <Total label="Total liabilities" amount={bs.total_liabilities} />
                  <Total label="Net assets" amount={bs.net_assets} strong />
                  <tr class="report-section"><th colSpan={2}>Equity</th></tr>
                  <Rows rows={bs.equity} />
                  <Total label="Total equity" amount={bs.total_equity} strong />
                </tbody>
              </table>
            </>
          );
        }}
      </Loading>
    </section>
  );
}

function TaxReport() {
  const { org } = useOrg();
  const words = useLabels();
  const money = useMoney();
  const [range, setRange] = useState(lastPeriod(org.tax.period));
  const [basis, setBasis] = useState(org.tax.basis);
  const [result] = useLoad(() => api<TaxWorksheet>(`/reports/tax?from=${range.from}&to=${range.to}&basis=${basis}`), [range.from, range.to, basis]);
  const where = org.labels.lodge;
  return (
    <section class="card report">
      <DateRange from={range.from} to={range.to} onChange={(from, to) => setRange({ from, to })}>
        <label class="field">
          <span>Basis</span>
          <select value={basis} onChange={(e) => setBasis(e.currentTarget.value)}>
            {Array.from(new Set([org.tax.basis, 'cash', 'accrual'])).map((b) => <option key={b} value={b}>{b[0]!.toUpperCase() + b.slice(1)}</option>)}
          </select>
        </label>
      </DateRange>
      <Loading result={result}>
        {() => {
          const ws = (result as { data: TaxWorksheet }).data;
          return (
            <>
              <table class="table table--plain">
                <thead><tr><th>Box</th><th /><th class="num">Amount</th></tr></thead>
                <tbody>
                  {ws.boxes.map((b) => (
                    <tr key={b.box}>
                      <td class="code">{/^[a-z_]+$/.test(b.box) ? '' : b.box}</td>
                      <td>{b.label}</td>
                      <td class="num">{money(b.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <dl class="totals">
                <div><dt>{words.tax} collected</dt><dd>{money(ws.tax_collected)}</dd></div>
                <div><dt>{words.tax} paid</dt><dd>{Number(ws.tax_paid) ? "−" : ""}{money(ws.tax_paid)}</dd></div>
                <div class="totals__main"><dt>{ws.net_payable.startsWith('-') ? 'Refund due' : 'To pay'}</dt><dd>{money(ws.net_payable.replace('-', ''))}</dd></div>
              </dl>
              {ws.components.length > 1 && (
                <table class="table table--plain table--compact">
                  <thead><tr><th>By tax</th><th class="num">On sales</th><th class="num">On purchases</th></tr></thead>
                  <tbody>{ws.components.map((c) => <tr key={c.component}><td>{c.component}</td><td class="num">{money(c.sales)}</td><td class="num">{money(c.purchases)}</td></tr>)}</tbody>
                </table>
              )}
            </>
          );
        }}
      </Loading>
      <p class="muted small">Enter these figures in {where}. LedgerStudio works out the figures; it doesn't lodge the return. Check the box numbers against the current form. Once it's filed, lock the period in Settings.</p>
    </section>
  );
}

function TrialBalanceReport() {
  const money = useMoney();
  const [asAt, setAsAt] = useState(today());
  const [result] = useLoad(() => api<TrialBalance>(`/reports/trial-balance?as_at=${asAt}`), [asAt]);
  return (
    <section class="card report">
      <div class="toolbar">
        <label class="field"><span>As at</span><input type="date" value={asAt} onInput={(e) => e.currentTarget.value && setAsAt(e.currentTarget.value)} /></label>
      </div>
      <Loading result={result}>
        {() => {
          const tb = (result as { data: TrialBalance }).data;
          if (!tb.accounts.length) return <p class="muted">Nothing recorded up to {formatDay(tb.as_at)}.</p>;
          return (
            <table class="table table--plain">
              <thead><tr><th>Account</th><th class="num">Debit</th><th class="num">Credit</th></tr></thead>
              <tbody>
                {tb.accounts.map((row) => (
                  <tr key={row.account.id}>
                    <td>{row.account.code} {row.account.name}</td>
                    <td class="num">{row.debit ? money(row.debit) : ''}</td>
                    <td class="num">{row.credit ? money(row.credit) : ''}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot><tr><th>Total</th><th class="num">{money(tb.total_debit)}</th><th class="num">{money(tb.total_credit)}</th></tr></tfoot>
            </table>
          );
        }}
      </Loading>
    </section>
  );
}

function Report1099() {
  const money = useMoney();
  const [year, setYear] = useState(new Date().getFullYear() - (new Date().getMonth() < 2 ? 1 : 0));
  const [result] = useLoad(() => api<Form1099>(`/reports/1099?year=${year}`), [year]);
  return (
    <section class="card report">
      <div class="toolbar">
        <label class="field"><span>Year</span><input type="number" value={year} onInput={(e) => setYear(Number(e.currentTarget.value))} /></label>
      </div>
      <Loading result={result}>
        {() => {
          const r = (result as { data: Form1099 }).data;
          if (!r.contractors.length) return <p class="muted">No contacts are marked as 1099 contractors. Tick it on a supplier's details.</p>;
          return (
            <>
              <table class="table table--plain">
                <thead><tr><th>Contractor</th><th>Taxpayer ID</th><th class="num">Paid in {r.year}</th><th>1099-NEC</th></tr></thead>
                <tbody>
                  {r.contractors.map((c) => (
                    <tr key={c.contact.id}>
                      <td><Link href={`/contacts/${c.contact.id}`}>{c.contact.name}</Link></td>
                      <td>{c.contact.tax_id || (c.missing_tax_id ? <span class="warn">Missing: ask for a W-9</span> : '')}</td>
                      <td class="num">{money(c.paid)}</td>
                      <td>{c.needs_1099 ? <strong>Needed</strong> : <span class="muted">Not needed</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p class="muted small">A 1099-NEC is needed for each contractor paid {money(r.threshold)} or more in {r.year}. Leave out anything paid by card or payment app: the card company reports those. Check the threshold with the IRS before filing.</p>
            </>
          );
        }}
      </Loading>
    </section>
  );
}

function ScheduleCReport() {
  const money = useMoney();
  const [year, setYear] = useState(new Date().getFullYear() - (new Date().getMonth() < 3 ? 1 : 0));
  const [result] = useLoad(() => api<ScheduleC>(`/reports/schedule-c?year=${year}`), [year]);
  return (
    <section class="card report">
      <div class="toolbar">
        <label class="field"><span>Year</span><input type="number" value={year} onInput={(e) => setYear(Number(e.currentTarget.value))} /></label>
      </div>
      <Loading result={result}>
        {() => {
          const r = (result as { data: ScheduleC }).data;
          return (
            <table class="table table--plain">
              <tbody>
                {r.lines.map((line) => (
                  <tr key={line.line}>
                    <td>{line.line}<div class="muted small">{line.accounts.map((a) => a.account?.name).join(', ')}</div></td>
                    <td class="num">{money(line.amount)}</td>
                  </tr>
                ))}
                <Total label="Gross income" amount={r.gross_income} />
                <Total label="Total expenses" amount={r.total_expenses} />
                <Total label="Net profit" amount={r.net_profit} strong />
              </tbody>
            </table>
          );
        }}
      </Loading>
      <p class="muted small">For sole proprietors filing Schedule C. Each account's line is set in the chart of accounts. Give this to your tax preparer, or use it to fill in the form.</p>
    </section>
  );
}

export function AgedCard({ title, path }: { title: string; path: string }) {
  const money = useMoney();
  const [result] = useLoad(() => api<Aged>(path), [path]);
  const columns = ['current', '1-30', '31-60', '61-90', '90+'] as const;
  return (
    <section class="card">
      <h2 class="card__title">{title}</h2>
      <Loading result={result}>
        {() => {
          const aged = (result as { data: Aged }).data;
          if (!aged.contacts.length) return <p class="muted">Nothing owing.</p>;
          return (
            <table class="table table--plain">
              <thead>
                <tr><th /><th class="num">Not yet due</th><th class="num">1–30 days</th><th class="num">31–60</th><th class="num">61–90</th><th class="num">Over 90</th><th class="num">Total</th></tr>
              </thead>
              <tbody>
                {aged.contacts.map((row) => (
                  <tr key={row.contact.id}>
                    <td>{row.contact.name}</td>
                    {columns.map((c) => <td key={c} class="num">{row[c] !== '0.00' ? money(row[c]) : ''}</td>)}
                    <td class="num"><strong>{money(row.total)}</strong></td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr><th>Total</th>{columns.map((c) => <th key={c} class="num">{money(aged.totals[c])}</th>)}<th class="num">{money(aged.totals.total)}</th></tr>
              </tfoot>
            </table>
          );
        }}
      </Loading>
    </section>
  );
}
