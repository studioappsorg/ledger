/** One money in or out: what was recorded, how it posted, receipts, and voiding. */

import { useState } from 'preact/hooks';
import { api, type JournalEntry, type Transaction } from '../api';
import { Attachments } from './Attachments';
import { History } from '../audit';
import { formatDay, useLabels, useMoney } from '../org';
import { Link, usePath } from '../router';
import { Tabs } from '@studioapps/ui';
import { BoxPages } from '../fit';
import { ask } from '../box';
import { Button, describe, Loading, Notice, PageHeader, useLoad } from '../ui';

interface Detail {
  transaction: Transaction;
  entry: JournalEntry;
}

export function TransactionDetail({ id }: { id: string }) {
  const words = useLabels();
  const money = useMoney();
  const path = usePath();
  const [result, reload] = useLoad<Detail>(async () => {
    const transaction = await api<Transaction>(`/transactions/${id}`);
    const entry = await api<JournalEntry>(`/journal/${transaction.entry_id}`);
    return { transaction, entry };
  }, [id]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const act = (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    work()
      .then(reload)
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };

  return (
    <Loading result={result}>
      {() => {
        const { transaction: t, entry } = (result as { data: Detail }).data;
        const list = t.direction === 'in' ? '/money-in' : '/money-out';
        return (
          <>
            <p class="crumbs">
              <Link href={list}>{t.direction === 'in' ? words.receive : words.spend}</Link>
            </p>
            <PageHeader
              title={`${t.direction === 'in' ? '+' : '−'}${money(t.total)}`}
              intro={`${formatDay(t.date)} · ${t.bank_account.name}${t.contact ? ` · ${t.contact.name}` : ''}`}
              actions={
                !t.voided && (
                  <Button
                    variant="danger"
                    busy={busy}
                    onClick={async () => {
                      if (await ask('Void this?', 'Void it', 'It stays on record, and a reversing entry cancels it out.'))
                        act(() => api(`/transactions/${id}/void`, 'POST', {}));
                    }}
                  >
                    Void
                  </Button>
                )
              }
            />
            {error && <Notice tone="error">{error}</Notice>}
            {t.voided && <Notice>This was voided. A reversing entry cancels it out; both stay in the journal.</Notice>}

            <Tabs label="This money" address={path} tabs={[
              [`/transactions/${id}`, 'What it was for', () => (
                <section class="card">
                  {t.description && <p>{t.description}</p>}
                  <BoxPages items={t.lines} row={41}>{(shown) => (
                    <table class="table table--plain">
                      <tbody>
                        {shown.map((line) => (
                          <tr key={line.line_no}>
                            <td>{line.description || line.account.name}</td>
                            <td class="muted">{line.account.code} {line.account.name}</td>
                            <td class="muted">{line.tax_code ?? ''}</td>
                            <td class="num">{money(line.amount)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}</BoxPages>
                  {t.reference && <p class="muted small">Reference: {t.reference}</p>}
                </section>
              )],
              [`/transactions/${id}/receipts`, 'Receipts', () => <Attachments objectType="transaction" objectId={id} />],
              [`/transactions/${id}/journal`, `How it was recorded`, () => (
                <section class="card">
                  <p class="muted small">Journal entry {entry.number}</p>
                  <BoxPages items={entry.lines} row={37}>{(shown) => (
                    <table class="table table--plain table--compact">
                      <thead>
                        <tr>
                          <th>Account</th>
                          <th>Description</th>
                          <th class="num">Debit</th>
                          <th class="num">Credit</th>
                        </tr>
                      </thead>
                      <tbody>
                        {shown.map((line) => (
                          <tr key={line.line_no}>
                            <td>{line.account.code} {line.account.name}</td>
                            <td class="muted">{line.description}</td>
                            <td class="num">{line.debit ? money(line.debit) : ''}</td>
                            <td class="num">{line.credit ? money(line.credit) : ''}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}</BoxPages>
                </section>
              )],
              [`/transactions/${id}/history`, 'History', () => <History type="transaction" id={id} shown />],
            ]} />
          </>
        );
      }}
    </Loading>
  );
}
