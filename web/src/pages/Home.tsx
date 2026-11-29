/** Home: what's in the bank, this month at a glance, and the latest entries. */

import { NeedsDoing } from '../panels';
import { api, type Account, type Page, type Transaction, type TrialBalance } from '../api';
import { formatDay, today, useLabels, useMoney, useOrg, sum } from '../org';
import { Link } from '../router';
import { EmptyState, Loading, PageHeader, useLoad } from '../ui';

interface HomeData {
  banks: Array<{ account: Account; balance: string }>;
  monthIn: string;
  monthOut: string;
  recent: Transaction[];
}

export function Home() {
  const { org } = useOrg();
  const words = useLabels();
  const money = useMoney();
  const [result] = useLoad<HomeData>(async () => {
    const day = today();
    const monthStart = `${day.slice(0, 8)}01`;
    const [accounts, tb, month, recent] = await Promise.all([
      api<{ data: Account[] }>('/accounts').then((r) => r.data),
      api<TrialBalance>(`/reports/trial-balance?as_at=${day}`),
      api<Page<Transaction>>(`/transactions?from=${monthStart}&to=${day}&limit=200`),
      api<Page<Transaction>>('/transactions?limit=8'),
    ]);
    const balances = new Map(tb.accounts.map((row) => [row.account.id, row.debit ?? (row.credit ? `-${row.credit}` : '0')]));
    const live = month.data.filter((t) => !t.voided);
    return {
      banks: accounts.filter((a) => a.bank).map((account) => ({ account, balance: balances.get(account.id) ?? '0.00' })),
      monthIn: sum(live.filter((t) => t.direction === 'in').map((t) => t.total)),
      monthOut: sum(live.filter((t) => t.direction === 'out').map((t) => t.total)),
      recent: recent.data,
    };
  });

  return (
    <>
      <PageHeader
        title={org.name}
        actions={
          <>
            <Link href="/money-in/new" class="btn btn--primary">{words.receive}</Link>
            <Link href="/money-out/new" class="btn">{words.spend}</Link>
          </>
        }
      />
      <section class="card home-needs" aria-label="Needs doing">
        <h2>Needs doing</h2>
        <NeedsDoing compact />
      </section>
      <Loading result={result}>
        {() => {
          const data = (result as { data: HomeData }).data;
          return (
            <>
              <div class="stats">
                {data.banks.map(({ account, balance }) => (
                  <div class="stat" key={account.id}>
                    <strong>{money(balance)}</strong>
                    <span>{account.name}</span>
                  </div>
                ))}
                <div class="stat stat--good">
                  <strong>{money(data.monthIn)}</strong>
                  <span>{words.moneyIn} this month</span>
                </div>
                <div class="stat">
                  <strong>{money(data.monthOut)}</strong>
                  <span>{words.moneyOut} this month</span>
                </div>
              </div>
              <h2 class="section-title">Latest</h2>
              {data.recent.length === 0 ? (
                <EmptyState title="Nothing recorded yet">
                  <p class="muted">
                    Start by recording <Link href="/money-in/new">money you've received</Link> or{' '}
                    <Link href="/money-out/new">money you've spent</Link>.
                  </p>
                </EmptyState>
              ) : (
                <TransactionTable rows={data.recent} />
              )}
            </>
          );
        }}
      </Loading>
    </>
  );
}

export function TransactionTable({ rows, showDirection = true }: { rows: Transaction[]; showDirection?: boolean }) {
  const words = useLabels();
  const money = useMoney();
  return (
    <div class="table-scroll">
      <table class="table">
        <thead>
          <tr>
            <th>Date</th>
            <th>Description</th>
            <th>Contact</th>
            <th>Bank</th>
            {showDirection && <th>Type</th>}
            <th class="num">Amount</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((t) => (
            <tr key={t.id} class={t.voided ? 'is-void' : undefined}>
              <td>{formatDay(t.date)}</td>
              <td>
                <Link href={`/transactions/${t.id}`}>{t.description || t.lines[0]?.description || t.lines[0]?.account.name}</Link>
                {t.voided && <span class="badge">Void</span>}
              </td>
              <td>{t.contact?.name ?? ''}</td>
              <td>{t.bank_account.name}</td>
              {showDirection && <td>{t.direction === 'in' ? words.moneyIn : words.moneyOut}</td>}
              <td class={`num ${t.direction === 'in' ? 'amount-in' : 'amount-out'}`}>
                {t.direction === 'out' ? '−' : ''}
                {money(t.total)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
