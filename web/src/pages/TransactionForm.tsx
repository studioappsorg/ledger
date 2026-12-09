/** A box to record money in or money out: which bank account, what it was for, and how much. */

import { fileInboxItem, FromInbox, inboxParam } from '../inbox';
import { useEffect, useState } from 'preact/hooks';
import { api, type Account, type Transaction } from '../api';
import { accountLabel, TYPE_WORDS, useLookups, type Lookups } from '../data';
import { sum, today, useLabels, useMoney, useOrg } from '../org';
import { Modal } from '@studioapps/ui';
import { FormBox } from '../box';
import { BoxPages } from '../fit';
import { navigate } from '../router';
import { Field, Loading, Notice, Select, useSubmit, type Loaded } from '../ui';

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

export function TransactionForm({ direction, onClose }: { direction: 'in' | 'out'; onClose: () => void }) {
  const lookups = useLookups();
  if (lookups.state !== 'ready') return <WhileLoading result={lookups} onClose={onClose} />;
  return <Form direction={direction} data={lookups.data} onClose={onClose} />;
}

/** Nothing until there's something to show; a box if it can't be shown. */
export function WhileLoading({ result, onClose }: { result: Loaded<unknown>; onClose: () => void }) {
  if (result.state !== 'error') return null;
  return <Modal title="Couldn't open that" onClose={onClose}><div class="ui-modal__body"><Loading result={result}>{() => null}</Loading></div></Modal>;
}

function Form({ direction, data, onClose }: { direction: 'in' | 'out'; data: Lookups; onClose: () => void }) {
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
    navigate(`/transactions/${created.id}`, { replace: true });
  });

  const title = direction === 'in' ? words.receive : words.spend;
  const contacts = data.contacts.filter((c) => !c.archived && (c.kind === 'both' || c.kind === (direction === 'in' ? 'customer' : 'supplier')));

  if (banks.length === 0) {
    return (
      <Modal title={title} onClose={onClose}>
        <div class="ui-modal__body"><Notice tone="error">Add a bank account first, in Settings → Accounts.</Notice></div>
      </Modal>
    );
  }

  return (
    <FormBox wide title={title} action="Save" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
        {fromInbox && <FromInbox id={fromInbox} />}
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

        {/* A page of lines at a time, so the box never scrolls. */}
        <BoxPages items={lines} row={46} followNew>{(shown) => (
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
              {shown.map((line) => (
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
        )}</BoxPages>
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
          <Field label="Description" value={description} onValue={setDescription} />
          <Field label="Reference" value={reference} onValue={setReference} hint="A receipt or bank reference, if there is one." />
        </div>
    </FormBox>
  );
}
