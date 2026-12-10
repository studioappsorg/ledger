/**
 * The first steps, straight after the setup questions and again from Help: your bank account and
 * what's in it, your first customer, and your first invoice, saved as a draft. Each step is done
 * here; nothing changes until a button is pressed, so running them again is safe.
 */

import type { ComponentChildren } from 'preact';
import { useState } from 'preact/hooks';
import { api, type Account, type Contact } from '../api';
import { today, useOrg } from '../org';
import { Link } from '../router';
import { useSession } from '../session';
import { Button, Field, Loading, Notice, PageHeader, Select, useLoad, useSubmit } from '../ui';

export function FirstSteps() {
  const [step, setStep] = useState(1);
  const [customer, setCustomer] = useState<Contact | null>(null);
  const [invoice, setInvoice] = useState<{ id: string } | null>(null);
  return (
    <>
      <PageHeader title="Let's get your books going" intro="Three quick steps. You can change everything later, and skip anything you've done." />
      <ol class="steps">
        <Step n={1} at={step} title="Your bank account">
          <BankAccount onDone={() => setStep(2)} />
        </Step>
        <Step n={2} at={step} title="Your first customer">
          <FirstCustomer onDone={(c) => { setCustomer(c); setStep(c ? 3 : 4); }} />
        </Step>
        <Step n={3} at={step} title="Your first invoice">
          {customer && <FirstInvoice customer={customer} onDone={(made) => { setInvoice(made); setStep(4); }} />}
        </Step>
      </ol>
      {step > 3 && (
        <div class="welcome__done">
          <Notice tone="success">
            <span>
              {invoice ? <>Your invoice is saved as a draft. <Link href={`/invoices/${invoice.id}`}>Open it</Link> to check it and send it. </> : <>You're set. </>}
              Got paid on the spot, or bought something? Use Receive money and Spend money on Home.
            </span>
          </Notice>
          <div class="actions"><Link href="/" class="btn btn--primary">Go to Home</Link></div>
        </div>
      )}
    </>
  );
}

function Step({ n, at, title, children }: { n: number; at: number; title: string; children: ComponentChildren }) {
  const open = n === at;
  const done = at > n;
  return (
    <li class={`step${open ? ' is-open' : ''}${done ? ' is-done' : ''}`}>
      <div class="step__head"><span class="step__mark">{done ? '✓' : n}</span><strong>{title}</strong></div>
      {open && <div class="step__body">{children}</div>}
    </li>
  );
}

interface Opening { entered: boolean }

/** The first bank account's name and, for a new business, what was in it on day one. A business
 * moving from another system brings its balances across on the Starting balances screen. */
function BankAccount({ onDone }: { onDone: () => void }) {
  const { session } = useSession();
  const owner = session.user.role === 'owner';
  const [data] = useLoad(async () => {
    const [accounts, opening] = await Promise.all([api<{ data: Account[] }>('/accounts'), api<Opening>('/opening-balances')]);
    return { accounts: accounts.data, opening };
  });
  return (
    <Loading result={data}>
      {() => data.state === 'ready' && <BankForm accounts={data.data.accounts} opening={data.data.opening} owner={owner} onDone={onDone} />}
    </Loading>
  );
}

function BankForm({ accounts, opening, owner, onDone }: { accounts: Account[]; opening: Opening; owner: boolean; onDone: () => void }) {
  const bank = accounts.find((a) => a.bank && !a.archived);
  const capital = accounts.find((a) => a.code === '3000' && a.type === 'equity') ?? accounts.find((a) => a.type === 'equity' && !a.role && !a.archived);
  const [name, setName] = useState(bank?.name ?? '');
  const [how, setHow] = useState<'new' | 'moving'>('new');
  const [amount, setAmount] = useState('');
  const canStart = owner && !opening.entered && how === 'new' && Boolean(capital);
  const { busy, error, onSubmit } = useSubmit(async () => {
    if (bank && name.trim() && name.trim() !== bank.name) {
      await api(`/accounts/${bank.id}`, 'PATCH', { code: bank.code, name: name.trim(), type: bank.type, bank: true });
    }
    const money = Number(amount.replace(/[^0-9.]/g, ''));
    if (canStart && bank && capital && money > 0) {
      const value = money.toFixed(2);
      await api('/opening-balances', 'POST', {
        switch_date: today(),
        lines: [{ account: bank.id, debit: value, credit: '0' }, { account: capital.id, debit: '0', credit: value }],
        invoices: [], bills: [], lock: false,
      });
    }
    onDone();
  });
  if (!bank) return <p class="muted">Add a bank account in <Link href="/settings/accounts">Settings, Accounts</Link>, then come back.</p>;
  return (
    <form class="form" onSubmit={onSubmit}>
      {error && <Notice tone="error">{error}</Notice>}
      <div class="form-grid">
        <Field label="What your bank calls it" value={name} onValue={setName} required hint="As on your statement, e.g. Business Everyday." />
        {owner && !opening.entered && (
          <Select label="Is this business" value={how} onValue={(v) => setHow(v as 'new' | 'moving')}
                  options={[['new', 'New, or new to keeping books'], ['moving', 'Moving from another system']]} />
        )}
        {canStart && <Field label="What's in the account today" value={amount} onValue={setAmount} placeholder="0.00" hint={`Counted as money you put in (${capital!.name}).`} />}
      </div>
      {owner && !opening.entered && how === 'moving' && (
        <p class="hint">Bring your balances across on <Link href="/settings/opening-balances">Starting balances</Link>, from the old system's trial balance. Press Next to carry on for now.</p>
      )}
      {opening.entered && <p class="hint">Your starting balances are in. To change them, see <Link href="/settings/opening-balances">Starting balances</Link>.</p>}
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy}>Next</Button>
      </div>
    </form>
  );
}

function FirstCustomer({ onDone }: { onDone: (c: Contact | null) => void }) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => {
    onDone(await api<Contact>('/contacts', 'POST', {
      name, kind: 'customer', email, phone: '', address: '', business_number: '', tax_id: '', is_1099: false, notes: '',
    }));
  });
  return (
    <form class="form" onSubmit={onSubmit}>
      {error && <Notice tone="error">{error}</Notice>}
      <div class="form-grid">
        <Field label="Their name, or their business's" value={name} onValue={setName} required />
        <Field label="Email" type="email" value={email} onValue={setEmail} hint="Invoices are emailed here." />
      </div>
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy}>Next</Button>
        <button type="button" class="link-btn" onClick={() => onDone(null)}>Later</button>
      </div>
    </form>
  );
}

function FirstInvoice({ customer, onDone }: { customer: Contact; onDone: (made: { id: string } | null) => void }) {
  const { org } = useOrg();
  const [accounts] = useLoad(() => api<{ data: Account[] }>('/accounts').then((r) => r.data));
  const [what, setWhat] = useState('');
  const [amount, setAmount] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => {
    const list = accounts.state === 'ready' ? accounts.data : [];
    const sales = list.find((a) => a.type === 'income' && !a.archived && !a.role) ?? null;
    onDone(await api<{ id: string }>('/invoices', 'POST', {
      contact_id: customer.id,
      date: today(),
      reference: '',
      amounts: 'inclusive',
      notes: '',
      lines: [{
        description: what, quantity: '1', unit_price: amount.replace(/[^0-9.]/g, ''),
        account: sales?.id, tax_code: org.tax.registered ? (sales?.tax_code ?? '') : '',
      }],
    }));
  });
  return (
    <form class="form" onSubmit={onSubmit}>
      {error && <Notice tone="error">{error}</Notice>}
      <p class="muted">For {customer.name}. It's saved as a draft: nothing is sent until you choose to.</p>
      <div class="form-grid">
        <Field label="What it's for" value={what} onValue={setWhat} required placeholder="e.g. Kitchen tap replaced" />
        <Field label={`Amount${org.tax.registered ? ', including tax' : ''}`} value={amount} onValue={setAmount} required placeholder="0.00" />
      </div>
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy}>Save the draft</Button>
        <button type="button" class="link-btn" onClick={() => onDone(null)}>Later</button>
      </div>
    </form>
  );
}
