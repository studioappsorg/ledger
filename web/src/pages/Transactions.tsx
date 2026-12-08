/** Money in, or money out: the list, newest first. */

import { useState } from 'preact/hooks';
import { ServerPages } from '@studioapps/ui';
import { api, type Transaction } from '../api';
import { useLabels } from '../org';
import { Link } from '../router';
import { SidePage } from '../tabs';
import { describe, EmptyState } from '../ui';
import { TransactionTable } from './Home';

export function Transactions({ direction }: { direction: 'in' | 'out' }) {
  const words = useLabels();
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const query = new URLSearchParams({ direction });
  if (from) query.set('from', from);
  if (to) query.set('to', to);
  const title = direction === 'in' ? words.receive : words.spend;

  return (
    <SidePage side={direction === 'in' ? 'sale' : 'purchase'} current={direction === 'in' ? '/money-in' : '/money-out'}
              actions={<Link href={direction === 'in' ? '/money-in/new' : '/money-out/new'} class="btn btn--primary">{title}</Link>}>
      <div class="toolbar">
        <label class="field">
          <span>From</span>
          <input type="date" value={from} onInput={(e) => setFrom(e.currentTarget.value)} />
        </label>
        <label class="field">
          <span>To</span>
          <input type="date" value={to} onInput={(e) => setTo(e.currentTarget.value)} />
        </label>
        <p class="muted small">{direction === 'in'
          ? 'Money you got without sending an invoice: cash sales, interest, donations.'
          : 'Money you spent without a bill: card purchases, bank fees, small things.'}</p>
      </div>
      <ServerPages<Transaction>
        of={query.toString()} row={41} problem={describe}
        load={(limit, offset) => api(`/transactions?${query.toString()}&limit=${limit}&offset=${offset}`)}
        empty={(
          <EmptyState title={from || to ? 'Nothing between those dates' : 'Nothing recorded yet'}>
            <p class="muted">Anything you record shows here, newest first.</p>
          </EmptyState>
        )}
      >
        {(shown) => <TransactionTable rows={shown} showDirection={false} />}
      </ServerPages>
    </SidePage>
  );
}
