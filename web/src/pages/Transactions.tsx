/** Money in, or money out: the list, newest first. */

import { useState } from 'preact/hooks';
import type { Transaction } from '../api';
import { useLabels } from '../org';
import { Link } from '../router';
import { SidePage } from '../tabs';
import { Button, EmptyState, Notice, usePaged } from '../ui';
import { TransactionTable } from './Home';

export function Transactions({ direction }: { direction: 'in' | 'out' }) {
  const words = useLabels();
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const query = new URLSearchParams({ direction });
  if (from) query.set('from', from);
  if (to) query.set('to', to);
  const list = usePaged<Transaction>(`/transactions?${query.toString()}`);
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
      {list.error && <Notice tone="error">{list.error}</Notice>}
      {list.state === 'loading' && <p class="muted">Loading…</p>}
      {list.state === 'ready' && list.items.length === 0 && (
        <EmptyState title="Nothing recorded yet">
          <p class="muted">Anything you record shows here, newest first.</p>
        </EmptyState>
      )}
      {list.items.length > 0 && <TransactionTable rows={list.items} showDirection={false} />}
      {list.hasMore && (
        <div class="more">
          <Button busy={list.loadingMore} onClick={list.more}>Show more</Button>
        </div>
      )}
    </SidePage>
  );
}
