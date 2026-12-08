/**
 * A screen's tabs where each is a screen of its own, read afresh when it's opened: lists and
 * reports. (Settings uses the kit's Tabs, which keep half-typed forms.)
 */

import type { ComponentChildren } from 'preact';
import { api, type Aged } from './api';
import { useLabels, useMoney } from './org';
import { Link } from './router';
import { PageHeader, useLoad } from './ui';

export function TabPage({ label, tabs, current, children }: {
  label: string;
  tabs: Array<[href: string, label: string]>;
  current: string;
  children: ComponentChildren;
}) {
  return (
    <div class="ui-tabpage">
      <nav class="ui-tabs" aria-label={label}>
        {tabs.map(([href, name]) => (
          <Link key={href} href={href} class={`ui-tab${href === current ? ' is-active' : ''}`} aria-current={href === current ? 'page' : undefined}>{name}</Link>
        ))}
      </nav>
      <div class="ui-tabpage__page" key={current}>{children}</div>
    </div>
  );
}

/** Sales, or Purchases: everything about money one way, a tab each, with what's owing at the top. */
export function SidePage({ side, current, actions, children }: {
  side: 'sale' | 'purchase';
  current: string;
  actions?: ComponentChildren;
  children: ComponentChildren;
}) {
  const money = useMoney();
  const words = useLabels();
  const sale = side === 'sale';
  const [aged] = useLoad(() => api<Aged>(sale ? '/reports/aged-receivables' : '/reports/aged-payables'), [side]);
  const tabs: Array<[string, string]> = sale
    ? [['/invoices', 'Invoices'], ['/quotes', 'Quotes'], ['/credit-notes', 'Credit notes'], ['/money-in', words.receive], ['/repeating-invoices', 'Repeating'], ['/overdue', 'Overdue']]
    : [['/bills', 'Bills'], ['/supplier-credits', 'Supplier credits'], ['/money-out', words.spend], ['/repeating-bills', 'Repeating']];
  let owing = ' ';
  if (aged.state === 'ready') {
    const { total, current: notYet } = aged.data.totals;
    const late = Number(total) - Number(notYet);
    owing = `${sale ? 'Owed to you' : 'You owe'}: ${money(total)}${late > 0.004 ? ` · Overdue: ${money(late.toFixed(2))}` : ''}`;
  }
  return (
    <>
      <PageHeader title={sale ? 'Sales' : 'Purchases'} intro={owing} actions={actions} />
      <TabPage label={sale ? 'Sales' : 'Purchases'} tabs={tabs} current={current}>{children}</TabPage>
    </>
  );
}
