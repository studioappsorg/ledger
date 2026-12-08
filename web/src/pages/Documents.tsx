/**
 * Sales (and, from 0.6, purchases): tabs for each kind of document, with what's owing
 * at the top. One list component serves quotes, invoices and credits.
 */

import type { Doc } from '../api';
import { capitalise, statusTone, type KindInfo } from '../docs';
import { formatDay, useMoney } from '../org';
import { Link } from '../router';
import { SidePage } from '../tabs';
import { Button, EmptyState, Notice, usePaged } from '../ui';

export function Documents({ kind }: { kind: KindInfo }) {
  const money = useMoney();
  const list = usePaged<Doc>(`/${kind.path}`);

  return (
    <SidePage side={kind.side} current={`/${kind.path}`}
              actions={<Link href={`/${kind.path}/new`} class="btn btn--primary">New {kind.one}</Link>}>
      {list.error && <Notice tone="error">{list.error}</Notice>}
      {list.state === 'ready' && list.items.length === 0 && (
        <EmptyState title={`No ${kind.many.toLowerCase()} yet`}>
          <p class="muted"><Link href={`/${kind.path}/new`}>Create your first {kind.one}</Link>.</p>
        </EmptyState>
      )}
      {list.items.length > 0 && (
        <table class="table">
          <thead>
            <tr>
              <th>Number</th>
              <th>{kind.side === 'sale' ? 'Customer' : 'Supplier'}</th>
              <th>Date</th>
              <th>{kind.kind === 'quote' ? 'Valid until' : kind.credit ? '' : 'Due'}</th>
              <th>Status</th>
              <th class="num">Total</th>
              {!kind.credit && kind.posts && <th class="num">Owing</th>}
            </tr>
          </thead>
          <tbody>
            {list.items.map((doc) => (
              <tr key={doc.id} class={doc.status === 'void' ? 'is-void' : undefined}>
                <td><Link href={`/${kind.path}/${doc.id}`}>{doc.number ?? 'Draft'}</Link></td>
                <td>{doc.contact.name}</td>
                <td class="day">{formatDay(doc.date)}</td>
                <td class="day">{formatDay(doc.expiry_date ?? doc.due_date ?? null)}</td>
                <td><span class={`badge ${statusTone(doc.status)}`}>{capitalise(doc.status)}</span></td>
                <td class="num">{money(doc.total)}</td>
                {!kind.credit && kind.posts && <td class="num">{doc.balance && doc.balance !== '0.00' ? money(doc.balance) : ''}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {list.hasMore && <div class="more"><Button busy={list.loadingMore} onClick={list.more}>Show more</Button></div>}
    </SidePage>
  );
}
