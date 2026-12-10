/** A box to create or change a draft quote, invoice or credit (and from 0.6, bill). */

import { fileInboxItem, FromInbox, inboxParam } from '../inbox';
import { useEffect, useState } from 'preact/hooks';
import { api, type Account, type Doc } from '../api';
import { accountLabel, TYPE_WORDS, useLookups, type Lookups } from '../data';
import type { KindInfo } from '../docs';
import { sum, today, useLabels, useMoney, useOrg } from '../org';
import { FormBox } from '../box';
import { BoxPages } from '../fit';
import { navigate } from '../router';
import { Field, Notice, Select, TextArea, useLoad, useSubmit } from '../ui';
import { WhileLoading } from './TransactionForm';

interface LineDraft {
  key: number;
  item: string;
  description: string;
  quantity: string;
  unit_price: string;
  account: string;
  tax_code: string;
}

let nextKey = 1;
const blank = (): LineDraft => ({ key: nextKey++, item: '', description: '', quantity: '1', unit_price: '', account: '', tax_code: '' });

export function DocumentEditor({ kind, id, relatedTo, onSaved, onClose }: {
  kind: KindInfo;
  id?: string;
  relatedTo?: string;
  onSaved: () => void;
  onClose: () => void;
}) {
  const lookups = useLookups();
  const [existing] = useLoad(() => (id ? api<Doc>(`/${kind.path}/${id}`) : Promise.resolve(null)), [id]);
  const [related] = useLoad(
    () => (relatedTo ? api<Doc>(`/${kind.side === 'sale' ? 'invoices' : 'bills'}/${relatedTo}`) : Promise.resolve(null)),
    [relatedTo],
  );
  if (lookups.state !== 'ready') return <WhileLoading result={lookups} onClose={onClose} />;
  if (existing.state !== 'ready') return <WhileLoading result={existing} onClose={onClose} />;
  if (related.state !== 'ready') return <WhileLoading result={related} onClose={onClose} />;
  return <Editor kind={kind} data={lookups.data} existing={existing.data} related={related.data} onSaved={onSaved} onClose={onClose} />;
}

function Editor({ kind, data, existing, related, onSaved, onClose }: {
  kind: KindInfo;
  data: Lookups;
  existing: Doc | null;
  related: Doc | null;
  onSaved: () => void;
  onClose: () => void;
}) {
  const { org } = useOrg();
  const words = useLabels();
  const money = useMoney();
  const source = existing ?? related;
  const [contact, setContact] = useState(source?.contact.id ?? '');
  const [date, setDate] = useState(existing?.date ?? today());
  const [due, setDue] = useState(existing?.due_date ?? '');
  const [expiry, setExpiry] = useState(existing?.expiry_date ?? '');
  const [reference, setReference] = useState(existing?.reference ?? (related ? related.number ?? '' : ''));
  const [inclusive, setInclusive] = useState((source?.amounts ?? 'exclusive') === 'inclusive');
  const [notes, setNotes] = useState(existing?.notes ?? '');
  const [lines, setLines] = useState<LineDraft[]>(
    existing
      ? existing.lines.map((l) => ({
          key: nextKey++,
          item: l.item_id ?? '',
          description: l.description,
          quantity: l.quantity,
          unit_price: l.unit_price,
          account: l.account.id,
          tax_code: l.tax_code ?? '',
        }))
      : [blank()],
  );

  // A new credit starts with the invoice's or bill's lines, ready to be trimmed.
  useEffect(() => {
    if (!existing && related) {
      setLines(related.lines.map((l) => ({
        key: nextKey++, item: l.item_id ?? '', description: l.description, quantity: l.quantity,
        unit_price: l.unit_price, account: l.account.id, tax_code: l.tax_code ?? '',
      })));
    }
  }, []);

  const update = (key: number, patch: Partial<LineDraft>) => setLines((all) => all.map((l) => (l.key === key ? { ...l, ...patch } : l)));
  const sale = kind.side === 'sale';
  const pickItem = (key: number, itemId: string) => {
    const item = data.items.find((i) => i.id === itemId);
    const side = sale ? item?.sale : item?.purchase;
    update(key, { item: itemId, description: item?.name ?? '', unit_price: side?.price ?? '', account: side?.account?.id ?? '', tax_code: side?.tax_code ?? '' });
  };
  const pickAccount = (key: number, accountId: string) => {
    const account = data.accounts.find((a) => a.id === accountId);
    update(key, { account: accountId, tax_code: account?.tax_code ?? '' });
  };
  const order: Account['type'][] = sale ? ['income', 'liability', 'equity', 'asset', 'expense'] : ['expense', 'asset', 'liability', 'equity', 'income'];
  const accounts = data.accounts.filter((a) => !a.bank);
  const contacts = data.contacts.filter((c) => !c.archived && (c.kind === 'both' || c.kind === (sale ? 'customer' : 'supplier') || c.id === contact));
  const lineTotal = (l: LineDraft) => (Number(l.quantity) * Number(l.unit_price) || 0).toFixed(2);

  const fromInbox = inboxParam();
  const { busy, error, onSubmit } = useSubmit(async () => {
    const body = {
      contact_id: contact,
      date,
      due_date: !kind.credit && kind.kind !== 'quote' && due ? due : undefined,
      expiry_date: kind.kind === 'quote' && expiry ? expiry : undefined,
      reference,
      amounts: inclusive ? 'inclusive' : 'exclusive',
      notes,
      related_id: kind.credit && related ? related.id : undefined,
      lines: lines.map((l) => ({
        item: l.item || undefined,
        description: l.description,
        quantity: l.quantity || '1',
        unit_price: l.unit_price,
        account: l.account || undefined,
        tax_code: org.tax.registered ? l.tax_code : '',
      })),
    };
    const saved = existing
      ? await api<Doc>(`/${kind.path}/${existing.id}`, 'PUT', body)
      : await api<Doc>(`/${kind.path}`, 'POST', body);
    if (fromInbox && !existing) await fileInboxItem(fromInbox, 'document', saved.id);
    onSaved();
    navigate(`/${kind.path}/${saved.id}`, { replace: true });
  });

  const heading = existing ? `Edit ${existing.number ?? `draft ${kind.one}`}` : `New ${kind.one}`;
  return (
    <FormBox wide title={heading} intro={related ? `For ${related.number} · ${related.contact.name}` : undefined}
             action="Save draft" busy={busy} disabled={!contact} error={error} onSubmit={onSubmit} onClose={onClose}>
        {fromInbox && !existing && <FromInbox id={fromInbox} />}
        <div class="form-grid form-grid--3">
          <Select
            label={sale ? 'Customer' : 'Supplier'}
            value={contact}
            onValue={setContact}
            options={[['', 'Choose…'], ...contacts.map((c): [string, string] => [c.id, c.name])]}
          />
          <Field label="Date" type={'date' as 'text'} value={date} onValue={setDate} required />
          {kind.kind === 'quote' && (
            <Field label="Valid until" type={'date' as 'text'} value={expiry} onValue={setExpiry} hint={`Leave blank for ${org.quote_valid_days} days.`} />
          )}
          {!kind.credit && kind.kind !== 'quote' && (
            <Field label="Due" type={'date' as 'text'} value={due} onValue={setDue} hint={`Leave blank for ${org.payment_terms_days} days.`} />
          )}
          {kind.credit && <span />}
        </div>
        {contacts.length === 0 && <Notice>Add a {sale ? 'customer' : 'supplier'} in Contacts first.</Notice>}

        {/* A page of lines at a time, so the box never scrolls. */}
        <BoxPages items={lines} row={46} followNew>{(shown) => (
          <table class="lines">
            <thead>
              <tr>
                {data.items.length > 0 && <th>Item</th>}
                <th>Description</th>
                <th class="num">Qty</th>
                <th class="num">Price</th>
                <th>Account</th>
                {org.tax.registered && <th>{words.tax}</th>}
                <th class="num">Amount</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {shown.map((line) => (
                <tr key={line.key}>
                  {data.items.length > 0 && (
                    <td>
                      <select aria-label="Item" value={line.item} onChange={(e) => pickItem(line.key, e.currentTarget.value)}>
                        <option value="">—</option>
                        {data.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
                      </select>
                    </td>
                  )}
                  <td><input aria-label="Description" value={line.description} onInput={(e) => update(line.key, { description: e.currentTarget.value })} /></td>
                  <td class="num"><input aria-label="Quantity" inputMode="decimal" class="qty" value={line.quantity} onInput={(e) => update(line.key, { quantity: e.currentTarget.value.trim() })} /></td>
                  <td class="num"><input aria-label="Price" inputMode="decimal" required value={line.unit_price} onInput={(e) => update(line.key, { unit_price: e.currentTarget.value.trim() })} /></td>
                  <td>
                    <select aria-label="Account" required value={line.account} onChange={(e) => pickAccount(line.key, e.currentTarget.value)}>
                      <option value="">Choose…</option>
                      {order.map((type) => {
                        const group = accounts.filter((a) => a.type === type);
                        return group.length ? (
                          <optgroup key={type} label={TYPE_WORDS[type]}>
                            {group.map((a) => <option key={a.id} value={a.id}>{accountLabel(a)}</option>)}
                          </optgroup>
                        ) : null;
                      })}
                    </select>
                  </td>
                  {org.tax.registered && (
                    <td>
                      <select aria-label={words.tax} value={line.tax_code} onChange={(e) => update(line.key, { tax_code: e.currentTarget.value })}>
                        <option value="">None</option>
                        {data.taxCodes.map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}
                      </select>
                    </td>
                  )}
                  <td class="num">{money(lineTotal(line))}</td>
                  <td>
                    {lines.length > 1 && (
                      <button type="button" class="link-button" aria-label="Remove line" onClick={() => setLines((all) => all.filter((l) => l.key !== line.key))}>✕</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}</BoxPages>
        <div class="lines__foot">
          <button type="button" class="link-button" onClick={() => setLines((all) => [...all, blank()])}>+ Add a line</button>
          <div class="lines__total">
            {org.tax.registered && (
              <label class="check inline">
                <input type="checkbox" checked={inclusive} onChange={(e) => setInclusive(e.currentTarget.checked)} />
                <span>Prices include {words.tax}</span>
              </label>
            )}
            <strong>
              {money(sum(lines.map(lineTotal)))}
              {org.tax.registered && !inclusive ? ` plus ${words.tax}` : ''}
            </strong>
          </div>
        </div>

        <div class="form-grid">
          <Field label="Reference" value={reference} onValue={setReference} hint={sale ? "The customer's order number, if they gave one." : "The supplier's invoice number."} />
          <TextArea label="Notes" rows={2} value={notes} onValue={setNotes} hint={sale ? 'Printed on the PDF.' : undefined} />
        </div>
    </FormBox>
  );
}
