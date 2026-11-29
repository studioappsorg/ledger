/** Record money in or money out: which bank account, what it was for, and how much. */

import { fileInboxItem, FromInbox, inboxParam } from '../inbox';
import { useEffect, useState } from 'preact/hooks';
import { api, type Account, type Transaction } from '../api';
import { accountLabel, TYPE_WORDS, useLookups, type Lookups } from '../data';
import { sum, today, useLabels, useMoney, useOrg } from '../org';
import { navigate } from '../router';
import { Button, Field, Loading, Notice, PageHeader, Select, TextArea, useSubmit } from '../ui';

interface LineDraft {
  key: number;
  item: string;
  account: string;
  description: string;
  amount: string;
  tax_code: string;
}

let nextKey = 1;
const blank = (): LineDraft => ({ key: nextKey++, item: '', account: '', description: '', amount: '', tax_code: '' });

export function TransactionForm({ direction }: { direction: 'in' | 'out' }) {
  const lookups = useLookups();
  if (lookups.state !== 'ready') return <Loading result={lookups}>{() => null}</Loading>;
  return <Form direction={direction} data={lookups.data} />;
}

function Form({
  direction,
  data,
}: {
  direction: 'in' | 'out';
  data: Lookups;
}) {
  const { org } = useOrg();
  const words = useLabels();
  const money = useMoney();
  const banks = data.accounts.filter((a) => a.bank);
  const [date, setDate] = useState(today());
  const [bank, setBank] = useState(banks[0]?.id ?? '');
  const [contact, setContact] = useState('');
  const [description, setDescription] = useState('');
  const [reference, setReference] = useState('');
  const [inclusive, setInclusive] = useState(true);
  const [lines, setLines] = useState<LineDraft[]>([blank()]);

  // When the first line is filled in, use its description for the whole entry unless one was typed.
  useEffect(() => {
    if (!description && lines.length === 1 && lines[0]!.description) setDescription(lines[0]!.description);
  }, [lines]);

  const update = (key: number, patch: Partial<LineDraft>) =>
    setLines((all) => all.map((line) => (line.key === key ? { ...line, ...patch } : line)));

  const pickItem = (key: number, itemId: string) => {
    const item = data.items.find((i) => i.id === itemId);
    const side = direction === 'in' ? item?.sale : item?.purchase;
    update(key, {
      item: itemId,
      account: side?.account?.id ?? '',
      description: item?.name ?? '',
      amount: side?.price ?? '',
      tax_code: side?.tax_code ?? '',
    });
  };

  const pickAccount = (key: number, accountId: string) => {
    const account = data.accounts.find((a) => a.id === accountId);
    update(key, { account: accountId, tax_code: account?.tax_code ?? '' });
  };

  const preferred: Account['type'][] = direction === 'in' ? ['income', 'equity', 'liability', 'asset', 'expense'] : ['expense', 'asset', 'liability', 'equity', 'income'];
  const accountOptions = data.accounts.filter((a) => !a.bank);

  const fromInbox = inboxParam();
  const { busy, error, onSubmit } = useSubmit(async () => {
    const created = await api<Transaction>('/transactions', 'POST', {
      direction,
      date,
      bank_account: bank,
      contact_id: contact || undefined,
      description,
      reference,
      amounts: inclusive ? 'inclusive' : 'exclusive',
      lines: lines.map((line) => ({
        account: line.account || undefined,
        item: line.item || undefined,
        amount: line.amount,
        description: line.description,
        tax_code: org.tax.registered && line.tax_code ? line.tax_code : undefined,
      })),
    });
    if (fromInbox) await fileInboxItem(fromInbox, 'transaction', created.id);
    navigate(`/transactions/${created.id}`);
  });

  const title = direction === 'in' ? words.receive : words.spend;
  const contacts = data.contacts.filter((c) => !c.archived && (c.kind === 'both' || c.kind === (direction === 'in' ? 'customer' : 'supplier')));

  if (banks.length === 0) {
    return (
      <>
        <PageHeader title={title} />
        <Notice tone="error">Add a bank account first, in Settings → Chart of accounts.</Notice>
      </>
    );
  }

  return (
    <>
      <PageHeader title={title} />
      {fromInbox && <FromInbox id={fromInbox} />}
      <form class="card form-card wide" onSubmit={onSubmit}>
        {error && <Notice tone="error">{error}</Notice>}
        <div class="form-grid form-grid--3">
          <Field label="Date" type={'date' as 'text'} value={date} onValue={setDate} required />
          <Select
            label={direction === 'in' ? 'Paid into' : 'Paid from'}
            value={bank}
            onValue={setBank}
            options={banks.map((b) => [b.id, b.name])}
          />
          <Select
            label={direction === 'in' ? 'Received from' : 'Paid to'}
            value={contact}
            onValue={setContact}
            options={[['', '—'], ...contacts.map((c): [string, string] => [c.id, c.name])]}
          />
        </div>

        <table class="lines">
          <thead>
            <tr>
              {data.items.length > 0 && <th>Item</th>}
              <th>Account</th>
              <th>Description</th>
              {org.tax.registered && <th>{words.tax}</th>}
              <th class="num">Amount</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {lines.map((line) => (
              <tr key={line.key}>
                {data.items.length > 0 && (
                  <td>
                    <select aria-label="Item" value={line.item} onChange={(e) => pickItem(line.key, e.currentTarget.value)}>
                      <option value="">—</option>
                      {data.items.map((item) => (
                        <option key={item.id} value={item.id}>{item.name}</option>
                      ))}
                    </select>
                  </td>
                )}
                <td>
                  <select aria-label="Account" required value={line.account} onChange={(e) => pickAccount(line.key, e.currentTarget.value)}>
                    <option value="">Choose…</option>
                    {preferred.map((type) => {
                      const group = accountOptions.filter((a) => a.type === type);
                      return group.length ? (
                        <optgroup key={type} label={TYPE_WORDS[type]}>
                          {group.map((a) => (
                            <option key={a.id} value={a.id}>{accountLabel(a)}</option>
                          ))}
                        </optgroup>
                      ) : null;
                    })}
                  </select>
                </td>
                <td>
                  <input aria-label="Description" value={line.description} onInput={(e) => update(line.key, { description: e.currentTarget.value })} />
                </td>
                {org.tax.registered && (
                  <td>
                    <select aria-label={words.tax} value={line.tax_code} onChange={(e) => update(line.key, { tax_code: e.currentTarget.value })}>
                      <option value="">None</option>
                      {data.taxCodes.map((c) => (
                        <option key={c.code} value={c.code} title={c.description}>{c.name}</option>
                      ))}
                    </select>
                  </td>
                )}
                <td class="num">
                  <input
                    aria-label="Amount"
                    inputMode="decimal"
                    required
                    pattern="\d+(\.\d{1,2})?"
                    title="An amount such as 12.50"
                    value={line.amount}
                    onInput={(e) => update(line.key, { amount: e.currentTarget.value.trim() })}
                  />
                </td>
                <td>
                  {lines.length > 1 && (
                    <button type="button" class="link-button" aria-label="Remove line" onClick={() => setLines((all) => all.filter((l) => l.key !== line.key))}>
                      ✕
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <div class="lines__foot">
          <button type="button" class="link-button" onClick={() => setLines((all) => [...all, blank()])}>
            + Add a line
          </button>
          <div class="lines__total">
            {org.tax.registered && (
              <label class="check inline">
                <input type="checkbox" checked={inclusive} onChange={(e) => setInclusive(e.currentTarget.checked)} />
                <span>Amounts include {words.tax}</span>
              </label>
            )}
            <strong>
              {money(sum(lines.map((l) => l.amount)))}
              {org.tax.registered && !inclusive ? ` plus ${words.tax}` : ''}
            </strong>
          </div>
        </div>

        <div class="form-grid">
          <TextArea label="Description" rows={2} value={description} onValue={setDescription} />
          <Field label="Reference" value={reference} onValue={setReference} hint="A receipt or bank reference, if there is one." />
        </div>
        <div class="actions">
          <Button type="submit" variant="primary" busy={busy}>Save</Button>
          <Button onClick={() => history.back()}>Cancel</Button>
        </div>
      </form>
    </>
  );
}
