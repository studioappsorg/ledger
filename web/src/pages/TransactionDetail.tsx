/** One money in or out: what was recorded, how it posted, receipts, and voiding. */

import { useState } from 'preact/hooks';
import { api, type JournalEntry, type Transaction } from '../api';
import { Attachments } from './Attachments';
import { History } from '../audit';
import { formatDay, useLabels, useMoney } from '../org';
import { Link } from '../router';
import { ask } from '../box';
import { Button, describe, Loading, Notice, PageHeader, useLoad } from '../ui';

interface Detail {
  transaction: Transaction;
  entry: JournalEntry;
}

export function TransactionDetail({ id }: { id: string }) {
  const words = useLabels();
  const money = useMoney();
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

            <div class="columns">
              <section class="card">
                <h2 class="card__title">What it was for</h2>
                {t.description && <p>{t.description}</p>}
                <table class="table table--plain">
                  <tbody>
                    {t.lines.map((line) => (
                      <tr key={line.line_no}>
                        <td>{line.description || line.account.name}</td>
                        <td class="muted">{line.account.code} {line.account.name}</td>
                        <td class="muted">{line.tax_code ?? ''}</td>
                        <td class="num">{money(line.amount)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {t.reference && <p class="muted small">Reference: {t.reference}</p>}
              </section>

              <Attachments objectType="transaction" objectId={id} />
            </div>
            <History type="transaction" id={id} />

            <details class="card journal">
              <summary>How it was recorded (journal entry {entry.number})</summary>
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
                  {entry.lines.map((line) => (
                    <tr key={line.line_no}>
                      <td>{line.account.code} {line.account.name}</td>
                      <td class="muted">{line.description}</td>
                      <td class="num">{line.debit ? money(line.debit) : ''}</td>
                      <td class="num">{line.credit ? money(line.credit) : ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          </>
        );
      }}
    </Loading>
  );
}
