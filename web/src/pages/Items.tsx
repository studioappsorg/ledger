/** Products and services: a price, an account and a tax code, so a line fills in with one pick. */

import { useState } from 'preact/hooks';
import { api, type Account, type Item, type TaxCode } from '../api';
import { accountLabel, useLookupsReloadable } from '../data';
import { useLabels, useMoney, useOrg } from '../org';
import { Button, EmptyState, Field, Loading, Notice, PageHeader, Select, useSubmit } from '../ui';

interface ItemDraft {
  code: string;
  name: string;
  kind: 'product' | 'service';
  sale_price: string;
  sale_account: string;
  sale_tax_code: string;
  purchase_price: string;
  purchase_account: string;
  purchase_tax_code: string;
}

const empty = (): ItemDraft => ({
  code: '',
  name: '',
  kind: 'service',
  sale_price: '',
  sale_account: '',
  sale_tax_code: '',
  purchase_price: '',
  purchase_account: '',
  purchase_tax_code: '',
});

function draftOf(item: Item): ItemDraft {
  return {
    code: item.code,
    name: item.name,
    kind: item.kind,
    sale_price: item.sale.price ?? '',
    sale_account: item.sale.account?.id ?? '',
    sale_tax_code: item.sale.tax_code ?? '',
    purchase_price: item.purchase.price ?? '',
    purchase_account: item.purchase.account?.id ?? '',
    purchase_tax_code: item.purchase.tax_code ?? '',
  };
}

export function Items() {
  const [lookups, reload] = useLookupsReloadable();
  const [editing, setEditing] = useState<Item | 'new' | null>(null);
  const [version, setVersion] = useState(0);
  const money = useMoney();

  return (
    <>
      <PageHeader
        title="Items"
        intro="What you sell and buy often. Picking an item fills in the account, price and tax."
        actions={!editing && <Button variant="primary" onClick={() => setEditing('new')}>Add an item</Button>}
      />
      <Loading result={lookups}>
        {() => {
          const data = (lookups as { data: { accounts: Account[]; taxCodes: TaxCode[]; items: Item[] } }).data;
          return (
            <>
              {editing && (
                <ItemForm
                  key={`${editing === 'new' ? 'new' : editing.id}-${version}`}
                  item={editing === 'new' ? null : editing}
                  accounts={data.accounts}
                  taxCodes={data.taxCodes}
                  onDone={() => { setEditing(null); reload(); }}
                  onCancel={() => { setEditing(null); setVersion((v) => v + 1); }}
                />
              )}
              {data.items.length === 0 && !editing ? (
                <EmptyState title="No items yet">
                  <p class="muted">Items are optional. They save typing when the same things come up again and again.</p>
                </EmptyState>
              ) : (
                <table class="table">
                  <thead>
                    <tr>
                      <th>Code</th>
                      <th>Name</th>
                      <th class="num">Sale price</th>
                      <th class="num">Purchase price</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((item) => (
                      <tr key={item.id}>
                        <td>{item.code}</td>
                        <td>{item.name}</td>
                        <td class="num">{item.sale.price ? money(item.sale.price) : ''}</td>
                        <td class="num">{item.purchase.price ? money(item.purchase.price) : ''}</td>
                        <td class="cell-actions">
                          <Button onClick={() => setEditing(item)}>Edit</Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          );
        }}
      </Loading>
    </>
  );
}

function ItemForm({
  item,
  accounts,
  taxCodes,
  onDone,
  onCancel,
}: {
  item: Item | null;
  accounts: Account[];
  taxCodes: TaxCode[];
  onDone: () => void;
  onCancel: () => void;
}) {
  const { org } = useOrg();
  const words = useLabels();
  const [draft, setDraft] = useState<ItemDraft>(item ? draftOf(item) : empty());
  const set = (patch: Partial<ItemDraft>) => setDraft((d) => ({ ...d, ...patch }));
  const income = accounts.filter((a) => a.type === 'income');
  const spend = accounts.filter((a) => a.type === 'expense' || (a.type === 'asset' && !a.bank));
  const options = (list: Account[]): Array<[string, string]> => [['', '—'], ...list.map((a): [string, string] => [a.id, accountLabel(a)])];
  const taxOptions: Array<[string, string]> = [['', 'None'], ...taxCodes.map((c): [string, string] => [c.code, c.name])];

  const { busy, error, onSubmit } = useSubmit(async () => {
    const body: Record<string, unknown> = { code: draft.code, name: draft.name, kind: draft.kind };
    for (const key of ['sale_price', 'sale_account', 'sale_tax_code', 'purchase_price', 'purchase_account', 'purchase_tax_code'] as const) {
      if (draft[key]) body[key] = draft[key];
    }
    if (item) await api(`/items/${item.id}`, 'PATCH', body);
    else await api('/items', 'POST', body);
    onDone();
  });

  return (
    <form class="card form-card wide" onSubmit={onSubmit}>
      <h2>{item ? `Edit ${item.name}` : 'New item'}</h2>
      {error && <Notice tone="error">{error}</Notice>}
      <div class="form-grid form-grid--3">
        <Field label="Code" value={draft.code} onValue={(code) => set({ code })} hint="Short, e.g. CALLOUT" required />
        <Field label="Name" value={draft.name} onValue={(name) => set({ name })} required />
        <Select label="Kind" value={draft.kind} onValue={(kind) => set({ kind: kind as ItemDraft['kind'] })} options={[['service', 'Service'], ['product', 'Product']]} />
      </div>
      <h3>When you sell it</h3>
      <div class="form-grid form-grid--3">
        <Field label="Price (before tax)" value={draft.sale_price} onValue={(sale_price) => set({ sale_price })} />
        <Select label="Account" value={draft.sale_account} onValue={(sale_account) => set({ sale_account })} options={options(income)} />
        {org.tax.registered && <Select label={words.tax} value={draft.sale_tax_code} onValue={(sale_tax_code) => set({ sale_tax_code })} options={taxOptions} />}
      </div>
      <h3>When you buy it</h3>
      <div class="form-grid form-grid--3">
        <Field label="Price (before tax)" value={draft.purchase_price} onValue={(purchase_price) => set({ purchase_price })} />
        <Select label="Account" value={draft.purchase_account} onValue={(purchase_account) => set({ purchase_account })} options={options(spend)} />
        {org.tax.registered && <Select label={words.tax} value={draft.purchase_tax_code} onValue={(purchase_tax_code) => set({ purchase_tax_code })} options={taxOptions} />}
      </div>
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy}>Save</Button>
        <Button onClick={onCancel}>Cancel</Button>
        {item && (
          <Button variant="danger" onClick={() => void api(`/items/${item.id}`, 'PATCH', { archived: true }).then(onDone)}>
            Archive
          </Button>
        )}
      </div>
    </form>
  );
}
