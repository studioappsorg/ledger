/**
 * Sales (and, from 0.6, purchases): tabs for each kind of document, with what's owing
 * at the top. One list component serves quotes, invoices and credits.
 */

import { api, type Aged, type Doc } from '../api';
import { capitalise, statusTone, type KindInfo } from '../docs';
import { formatDay, useMoney } from '../org';
import { Link } from '../router';
import { SideTabs } from '../repeating';
import { Button, EmptyState, Notice, PageHeader, useLoad, usePaged } from '../ui';

export function Documents({ kind, title, intro }: { kind: KindInfo; title: string; intro: string }) {
  const money = useMoney();
  const list = usePaged<Doc>(`/${kind.path}`);
  const [aged] = useLoad(() => api<Aged>(kind.side === 'sale' ? '/reports/aged-receivables' : '/reports/aged-payables'), [kind.side]);

  return (
    <>
      <PageHeader
        title={title}
        intro={intro}
        actions={<Link href={`/${kind.path}/new`} class="btn btn--primary">New {kind.one}</Link>}
      />
      {aged.state === 'ready' && kind.side === 'sale' && (
        <div class="stats">
          <div class="stat"><strong>{money(aged.data.totals.total)}</strong><span>Owed to you</span></div>
          <Overdue total={aged.data.totals.total} current={aged.data.totals.current} />
        </div>
      )}
      {aged.state === 'ready' && kind.side === 'purchase' && (
        <div class="stats">
          <div class="stat"><strong>{money(aged.data.totals.total)}</strong><span>You owe</span></div>
          <Overdue total={aged.data.totals.total} current={aged.data.totals.current} />
        </div>
      )}
      <SideTabs side={kind.side} current={`/${kind.path}`} />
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
                <td>{formatDay(doc.date)}</td>
                <td>{formatDay(doc.expiry_date ?? doc.due_date ?? null)}</td>
                <td><span class={`badge ${statusTone(doc.status)}`}>{capitalise(doc.status)}</span></td>
                <td class="num">{money(doc.total)}</td>
                {!kind.credit && kind.posts && <td class="num">{doc.balance && doc.balance !== '0.00' ? money(doc.balance) : ''}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {list.hasMore && <div class="more"><Button busy={list.loadingMore} onClick={list.more}>Show more</Button></div>}
    </>
  );
}

export function Sales({ kind }: { kind: KindInfo }) {
  return (
    <Documents
      kind={kind}
      title="Sales"
      intro="Quotes, invoices and credit notes. Who owes you, and how late it is."
    />
  );
}

function Overdue({ total, current }: { total: string; current: string }) {
  const money = useMoney();
  const overdue = (Number(total) - Number(current)).toFixed(2);
  return (
    <div class={`stat${Number(overdue) > 0 ? ' stat--bad' : ''}`}>
      <strong>{money(overdue)}</strong>
      <span>Overdue</span>
    </div>
  );
}

export function Purchases({ kind }: { kind: KindInfo }) {
  return (
    <Documents
      kind={kind}
      title="Purchases"
      intro="Bills from suppliers to pay later. For things paid on the spot, record money out instead."
    />
  );
}
