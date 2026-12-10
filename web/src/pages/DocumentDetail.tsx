/** One quote, invoice or credit: its lines and totals, and what can happen next. */

import { useState } from 'preact/hooks';
import { api, type Account, type Doc, type Page } from '../api';
import { capitalise, KINDS, statusTone, type KindInfo } from '../docs';
import { formatDay, today, useLabels, useMoney } from '../org';
import { Link, navigate, usePath } from '../router';
import { Tabs, type Tab } from '@studioapps/ui';
import { BoxPages } from '../fit';
import { Button, describe, Field, Loading, Notice, PageHeader, Select, useLoad } from '../ui';
import { ask, FormBox } from '../box';
import { Attachments } from './Attachments';
import { ReminderPanel } from '../chasing';
import { RepeatPanel } from '../repeating';
import { History } from '../audit';
import { BASE } from '../studio';

export function DocumentDetail({ kind, id }: { kind: KindInfo; id: string }) {
  const money = useMoney();
  const path = usePath();
  const words = useLabels();
  const [result, reload] = useLoad(() => api<Doc>(`/${kind.path}/${id}`), [id]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [paying, setPaying] = useState(false);
  const [reminding, setReminding] = useState(false);
  const [repeating, setRepeating] = useState(false);

  const act = (work: () => Promise<unknown>, message?: string) => {
    setBusy(true);
    setError(null);
    setDone(null);
    work()
      .then(() => { reload(); if (message) setDone(message); })
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };

  return (
    <Loading result={result}>
      {() => {
        const doc = (result as { data: Doc }).data;
        const draft = doc.status === 'draft' || (kind.kind === 'quote' && doc.status === 'sent');
        const approved = kind.posts && !['draft', 'void'].includes(doc.status);
        const owing = doc.balance && doc.balance !== '0.00';
        const title = doc.number ?? `Draft ${kind.one}`;
        return (
          <>
            <p class="crumbs"><Link href={`/${kind.path}`}>{kind.many}</Link></p>
            <PageHeader
              title={`${title} · ${doc.contact.name}`}
              intro={`${formatDay(doc.date)}${doc.due_date ? ` · due ${formatDay(doc.due_date)}` : ''}${doc.expiry_date ? ` · valid until ${formatDay(doc.expiry_date)}` : ''}`}
              actions={<span class={`badge badge--big ${statusTone(doc.status)}`}>{capitalise(doc.status)}</span>}
            />
            {error && <Notice tone="error">{error}</Notice>}
            {done && <Notice tone="success">{done}</Notice>}

            <div class="toolbar actions-bar">
              {draft && kind.kind !== 'quote' && (
                <Button variant="primary" busy={busy} onClick={() => act(() => api(`/${kind.path}/${id}/approve`, 'POST'), `Approved as ${kind.one}.`)}>
                  Approve
                </Button>
              )}
              {draft && <Link href={`/${kind.path}/${id}/edit`} class="btn">Edit</Link>}
              {doc.status !== 'void' && kind.side === 'sale' && (approved || kind.kind === 'quote') && <a class="btn" href={`${BASE}/api/v1/${kind.path}/${id}/pdf`} target="_blank" rel="noopener">PDF</a>}
              {doc.status !== 'void' && (approved || kind.kind === 'quote') && kind.side === 'sale' && (
                <Button busy={busy} onClick={() => act(() => api(`/${kind.path}/${id}/send`, 'POST', {}), `Emailed to ${doc.contact.email || 'the customer'}.`)}>
                  Email
                </Button>
              )}
              {approved && !kind.credit && owing && <Button variant="primary" onClick={() => setPaying(true)}>Record a payment</Button>}
              {(kind.kind === 'invoice' || kind.kind === 'bill') && doc.status !== 'void' && !doc.opening && (
                <Button onClick={() => setRepeating(true)}>Repeat…</Button>
              )}
              {kind.kind === 'invoice' && approved && owing && (
                <Button variant={doc.status === 'overdue' ? 'primary' : 'plain'} onClick={() => setReminding(true)}>Send a reminder</Button>
              )}
              {approved && !kind.credit && (
                <Link href={`/${kind.side === 'sale' ? KINDS.credit_note.path : KINDS.supplier_credit.path}/new?for=${id}`} class="btn">
                  {kind.side === 'sale' ? 'Credit note' : 'Supplier credit'}
                </Link>
              )}
              {kind.kind === 'quote' && ['draft', 'sent', 'expired'].includes(doc.status) && (
                <>
                  <Button busy={busy} onClick={() => act(() => api(`/quotes/${id}/accept`, 'POST'), 'Marked accepted.')}>Accepted</Button>
                  <Button busy={busy} onClick={() => act(() => api(`/quotes/${id}/decline`, 'POST'), 'Marked declined.')}>Declined</Button>
                </>
              )}
              {kind.kind === 'quote' && ['draft', 'sent', 'accepted', 'expired'].includes(doc.status) && (
                <Button variant="primary" busy={busy} onClick={() => {
                  setBusy(true);
                  api<Doc>(`/quotes/${id}/convert`, 'POST', {})
                    .then((invoice) => navigate(`/invoices/${invoice.id}`))
                    .catch((e: unknown) => { setError(describe(e)); setBusy(false); });
                }}>
                  Turn into invoice
                </Button>
              )}
              {doc.status === 'draft' && !doc.number && (
                <Button variant="danger" busy={busy} onClick={async () => {
                  if (!(await ask('Delete this draft?', 'Delete'))) return;
                  api(`/${kind.path}/${id}`, 'DELETE').then(() => navigate(`/${kind.path}`)).catch((e: unknown) => setError(describe(e)));
                }}>
                  Delete
                </Button>
              )}
              {doc.status !== 'void' && !(doc.status === 'draft' && !doc.number) && doc.status !== 'invoiced' && (
                <Button variant="danger" busy={busy} onClick={async () => { if (await ask(`Void ${title}?`, 'Void it', 'It stays on record, marked void.')) act(() => api(`/${kind.path}/${id}/void`, 'POST', {}), 'Voided.'); }}>
                  Void
                </Button>
              )}
            </div>

            {repeating && <RepeatPanel doc={doc} onCancel={() => setRepeating(false)} />}
            {reminding && (
              <ReminderPanel
                doc={doc}
                onSent={(to) => { setReminding(false); reload(); setDone(`Reminder emailed to ${to}.`); }}
                onCancel={() => setReminding(false)}
              />
            )}
            {paying && <PaymentForm kind={kind} doc={doc} onDone={() => { setPaying(false); reload(); setDone('Payment recorded.'); }} onCancel={() => setPaying(false)} />}
            {approved && kind.credit && doc.remaining && doc.remaining !== '0.00' && <ApplyCredit kind={kind} doc={doc} onDone={reload} />}

            <Tabs label={title} address={path} tabs={[
              [`/${kind.path}/${id}`, 'Lines', () => (
                <section class="card">
                  <BoxPages items={doc.lines} row={41}>{(shown) => (
                    <table class="table table--plain">
                      <thead>
                        <tr>
                          <th>Description</th>
                          <th class="num">Qty</th>
                          <th class="num">Price</th>
                          <th>Account</th>
                          <th>{words.tax}</th>
                          <th class="num">Amount</th>
                        </tr>
                      </thead>
                      <tbody>
                        {shown.map((line) => (
                          <tr key={line.line_no}>
                            <td>{line.description}</td>
                            <td class="num">{line.quantity}</td>
                            <td class="num">{money(line.unit_price)}</td>
                            <td class="muted">{line.account.code} {line.account.name}</td>
                            <td class="muted">{line.tax_code ?? ''}</td>
                            <td class="num">{money(line.amount)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}</BoxPages>
                  <dl class="totals">
                    <div><dt>Subtotal</dt><dd>{money(doc.subtotal)}</dd></div>
                    <div><dt>{words.tax}{doc.amounts === 'inclusive' ? ' included' : ''}</dt><dd>{money(doc.tax)}</dd></div>
                    <div class="totals__main"><dt>Total</dt><dd>{money(doc.total)}</dd></div>
                    {doc.paid && doc.paid !== '0.00' && <div><dt>Paid</dt><dd>−{money(doc.paid)}</dd></div>}
                    {doc.credited && doc.credited !== '0.00' && <div><dt>Credited</dt><dd>−{money(doc.credited)}</dd></div>}
                    {doc.balance !== undefined && approved && <div class="totals__main"><dt>Owing</dt><dd>{money(doc.balance)}</dd></div>}
                    {doc.remaining !== undefined && approved && <div class="totals__main"><dt>Unused</dt><dd>{money(doc.remaining)}</dd></div>}
                  </dl>
                  {doc.notes && <p class="muted">{doc.notes}</p>}
                  {doc.reference && <p class="muted small">Reference: {doc.reference}</p>}
                </section>
              )],
              ...(doc.payments && doc.payments.length > 0 ? [[`/${kind.path}/${id}/payments`, 'Payments and credits', () => (
                <section class="card">
                  <BoxPages items={doc.payments!} row={49}>{(shown) => (
                    <table class="table table--plain">
                      <tbody>
                        {shown.map((p) => (
                          <tr key={`${p.type}-${p.id}`} class={p.void ? 'is-void' : undefined}>
                            <td>{formatDay(p.date)}</td>
                            <td>{p.type === 'payment' ? 'Payment' : `${capitalise(KINDS[p.type as keyof typeof KINDS]?.one ?? p.type)} ${p.number ?? ''}`}</td>
                            <td class="num">{money(p.amount)}</td>
                            <td class="cell-actions">
                              {p.type === 'payment' && !p.void && (
                                <Button busy={busy} onClick={async () => { if (await ask('Void this payment?', 'Void it', 'The amount will be owing again.')) act(() => api(`/payments/${p.id}/void`, 'POST', {}), 'Payment voided.'); }}>
                                  Void
                                </Button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}</BoxPages>
                </section>
              )] as Tab] : []),
              [`/${kind.path}/${id}/attachments`, kind.side === 'purchase' ? "The supplier's bill" : 'Attachments', () => (
                <Attachments
                  objectType="document"
                  objectId={id}
                  title={kind.side === 'purchase' ? "The supplier's bill" : 'Attachments'}
                  empty={kind.side === 'purchase' ? 'Attach the PDF or a photo of the bill.' : 'Nothing attached.'}
                />
              )],
              [`/${kind.path}/${id}/history`, 'History', () => <History type="document" id={id} shown />],
            ]} />
          </>
        );
      }}
    </Loading>
  );
}

function PaymentForm({ kind, doc, onDone, onCancel }: { kind: KindInfo; doc: Doc; onDone: () => void; onCancel: () => void }) {
  const [banks] = useLoad(() => api<{ data: Account[] }>('/accounts').then((r) => r.data.filter((a) => a.bank)));
  const [date, setDate] = useState(today());
  const [bank, setBank] = useState('');
  const [amount, setAmount] = useState(doc.balance ?? '');
  const [reference, setReference] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = (event: Event) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const account = bank || (banks.state === 'ready' ? banks.data[0]?.id : '');
    api(`/${kind.path}/${doc.id}/payments`, 'POST', { date, bank_account: account, amount, reference })
      .then(onDone)
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };
  return (
    <FormBox title={kind.side === 'sale' ? 'Payment received' : 'Payment made'} action="Save payment" busy={busy} error={error} onSubmit={submit} onClose={onCancel}>
      <Loading result={banks}>
        {() => (
          <div class="form-grid form-grid--3">
            <Field label="Date" type={'date' as 'text'} value={date} onValue={setDate} required />
            <Select
              label={kind.side === 'sale' ? 'Paid into' : 'Paid from'}
              value={bank || ((banks as { data: Account[] }).data[0]?.id ?? '')}
              onValue={setBank}
              options={(banks as { data: Account[] }).data.map((b) => [b.id, b.name])}
            />
            <Field label="Amount" value={amount} onValue={setAmount} required />
          </div>
        )}
      </Loading>
      <Field label="Reference (optional)" value={reference} onValue={setReference} />
    </FormBox>
  );
}

function ApplyCredit({ kind, doc, onDone }: { kind: KindInfo; doc: Doc; onDone: () => void }) {
  const target = kind.side === 'sale' ? KINDS.invoice : KINDS.bill;
  const [open] = useLoad(() =>
    api<Page<Doc>>(`/${target.path}?status=approved&contact_id=${doc.contact.id}&limit=100`).then((r) => r.data.filter((d) => d.balance && d.balance !== '0.00')),
  );
  const [choice, setChoice] = useState('');
  const [error, setError] = useState<string | null>(null);
  if (open.state !== 'ready' || open.data.length === 0) return null;
  return (
    <form class="card form-card" onSubmit={(e) => {
      e.preventDefault();
      api(`/${kind.path}/${doc.id}/apply`, 'POST', { document_id: choice || open.data[0]!.id }).then(onDone).catch((x: unknown) => setError(describe(x)));
    }}>
      <h2>Use this credit</h2>
      {error && <Notice tone="error">{error}</Notice>}
      <Select label={`Against ${target.one}`} value={choice || open.data[0]!.id} onValue={setChoice} options={open.data.map((d) => [d.id, `${d.number} · ${d.balance} owing`])} />
      <div class="actions"><Button type="submit" variant="primary">Apply</Button></div>
    </form>
  );
}
