/** Repeating invoices and bills: the lists (a tab in Sales and Purchases), one repeat's
 * schedule and lines, and setting one up from an invoice or bill. */

import { useState } from 'preact/hooks';
import { api, type Doc } from './api';
import { capitalise, KINDS } from './docs';
import { formatDay, useMoney } from './org';
import { Link, navigate } from './router';
import { Button, describe, EmptyState, Loading, Notice, PageHeader, useLoad } from './ui';

export interface RepeatLine {
  description: string;
  quantity: string;
  unit_price: string;
  account?: string | null;
  item?: string | null;
  tax_code?: string | null;
}

export interface Repeat {
  id: string;
  kind: 'invoice' | 'bill';
  name: string;
  contact: { id: string; name: string; email: string };
  schedule: string;
  every: number;
  unit: 'week' | 'month' | 'year';
  start_date: string;
  next_date: string | null;
  end_date: string | null;
  times: number | null;
  made_count: number;
  due_days: number | null;
  action: 'draft' | 'approve' | 'send';
  status: 'active' | 'paused' | 'ended';
  last_error: string | null;
  template: { reference: string; amounts: string; notes: string; lines: RepeatLine[] };
  total: string;
  upcoming: string[];
  made: Array<{ date: string; document_id: string | null; number: string | null; status: string | null; error: string | null }>;
}

const ACTIONS: Record<Repeat['action'], string> = {
  draft: 'Make a draft to check',
  approve: 'Approve it',
  send: 'Approve it and email it to the customer',
};

/** The tabs across Sales or Purchases, with the extra views each has. */
export function SideTabs({ side, current }: { side: 'sale' | 'purchase'; current: string }) {
  const tabs: Array<[string, string]> =
    side === 'sale'
      ? [
          [`/${KINDS.invoice.path}`, 'Invoices'],
          [`/${KINDS.quote.path}`, 'Quotes'],
          [`/${KINDS.credit_note.path}`, 'Credit notes'],
          ['/repeating-invoices', 'Repeating'],
          ['/overdue', 'Overdue'],
        ]
      : [
          [`/${KINDS.bill.path}`, 'Bills'],
          [`/${KINDS.supplier_credit.path}`, 'Supplier credits'],
          ['/repeating-bills', 'Repeating'],
        ];
  return (
    <nav class="tabs" aria-label={side === 'sale' ? 'Sales' : 'Purchases'}>
      {tabs.map(([href, label]) => (
        <Link key={href} href={href} class={href === current ? 'is-active' : undefined}>{label}</Link>
      ))}
    </nav>
  );
}

export function RepeatingList({ kind }: { kind: 'invoice' | 'bill' }) {
  const money = useMoney();
  const [result] = useLoad(() => api<{ data: Repeat[] }>(`/repeats?kind=${kind}`), [kind]);
  const sale = kind === 'invoice';
  return (
    <>
      <PageHeader
        title={sale ? 'Sales' : 'Purchases'}
        intro={sale ? 'Quotes, invoices and credit notes. Who owes you, and how late it is.' : 'Bills from suppliers to pay later.'}
      />
      <SideTabs side={sale ? 'sale' : 'purchase'} current={sale ? '/repeating-invoices' : '/repeating-bills'} />
      <Loading result={result}>
        {() => {
          const rows = (result as { data: { data: Repeat[] } }).data.data;
          if (!rows.length)
            return (
              <EmptyState title={`No repeating ${kind}s`}>
                <p class="muted">
                  For rent, retainers, subscriptions or fees: open an {kind} that's the same each time and choose{' '}
                  <strong>Repeat…</strong>. LedgerStudio then makes one on each date.
                </p>
              </EmptyState>
            );
          return (
            <table class="table">
              <thead>
                <tr>
                  <th>What</th>
                  <th>{sale ? 'Customer' : 'Supplier'}</th>
                  <th>How often</th>
                  <th>Next</th>
                  <th>Each time</th>
                  <th class="num">Amount</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} class={r.status === 'ended' ? 'is-void' : undefined}>
                    <td>
                      <Link href={`/repeating/${r.id}`}>{r.name || 'Untitled'}</Link>
                      {r.status !== 'active' && <span class={`badge ${r.status === 'paused' ? 'badge--paused' : 'badge--cancelled'}`}>{capitalise(r.status)}</span>}
                      {r.last_error && <div class="small repeat__error">{r.last_error}</div>}
                    </td>
                    <td>{r.contact.name}</td>
                    <td>{r.schedule}</td>
                    <td>{r.next_date ? formatDay(r.next_date) : '—'}</td>
                    <td class="muted small">{ACTIONS[r.action]}</td>
                    <td class="num">{money(r.total)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          );
        }}
      </Loading>
    </>
  );
}

interface ScheduleValues {
  every: number;
  unit: Repeat['unit'];
  date: string;
  ends: 'never' | 'on' | 'after';
  end_date: string;
  times: number;
  due_days: string;
  action: Repeat['action'];
}

function ScheduleFields({ values, onChange, kind, dateLabel }: {
  values: ScheduleValues;
  onChange: (v: ScheduleValues) => void;
  kind: 'invoice' | 'bill';
  dateLabel: string;
}) {
  const set = (patch: Partial<ScheduleValues>) => onChange({ ...values, ...patch });
  return (
    <div class="repeat-form">
      <div class="repeat-form__row">
        <label class="field repeat-form__every">
          <span>Every</span>
          <input type="number" min={1} max={52} value={values.every} onInput={(e) => set({ every: Math.max(1, Number(e.currentTarget.value) || 1) })} />
        </label>
        <label class="field">
          <span>&nbsp;</span>
          <select aria-label="Unit" value={values.unit} onChange={(e) => set({ unit: e.currentTarget.value as Repeat['unit'] })}>
            <option value="week">{values.every === 1 ? 'week' : 'weeks'}</option>
            <option value="month">{values.every === 1 ? 'month' : 'months'}</option>
            <option value="year">{values.every === 1 ? 'year' : 'years'}</option>
          </select>
        </label>
        <label class="field">
          <span>{dateLabel}</span>
          <input type="date" value={values.date} onInput={(e) => e.currentTarget.value && set({ date: e.currentTarget.value })} />
        </label>
        <label class="field">
          <span>Due after (days)</span>
          <input type="number" min={0} max={365} placeholder="Usual terms" value={values.due_days} onInput={(e) => set({ due_days: e.currentTarget.value })} />
        </label>
      </div>
      <div class="repeat-form__row">
        <label class="field">
          <span>Ends</span>
          <select value={values.ends} onChange={(e) => set({ ends: e.currentTarget.value as ScheduleValues['ends'] })}>
            <option value="never">Never</option>
            <option value="on">On a date</option>
            <option value="after">After a number in all</option>
          </select>
        </label>
        {values.ends === 'on' && (
          <label class="field"><span>Last date</span>
            <input type="date" value={values.end_date} onInput={(e) => set({ end_date: e.currentTarget.value })} />
          </label>
        )}
        {values.ends === 'after' && (
          <label class="field"><span>Times</span>
            <input type="number" min={1} max={1000} value={values.times} onInput={(e) => set({ times: Math.max(1, Number(e.currentTarget.value) || 1) })} />
          </label>
        )}
        <label class="field repeat-form__action">
          <span>Each time</span>
          <select value={values.action} onChange={(e) => set({ action: e.currentTarget.value as Repeat['action'] })}>
            <option value="draft">{ACTIONS.draft}</option>
            <option value="approve">{ACTIONS.approve}</option>
            {kind === 'invoice' && <option value="send">{ACTIONS.send}</option>}
          </select>
        </label>
      </div>
    </div>
  );
}

function plusMonth(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`);
  const day = d.getUTCDate();
  const target = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1));
  const last = new Date(Date.UTC(target.getUTCFullYear(), target.getUTCMonth() + 1, 0)).getUTCDate();
  target.setUTCDate(Math.min(day, last));
  return target.toISOString().slice(0, 10);
}

/** On an invoice or bill: "Repeat…" sets up a repeat with its contact and lines. */
export function RepeatPanel({ doc, onCancel }: { doc: Doc; onCancel: () => void }) {
  const kind = doc.kind === 'bill' ? 'bill' : 'invoice';
  const [values, setValues] = useState<ScheduleValues>({
    every: 1, unit: 'month', date: plusMonth(doc.date), ends: 'never', end_date: '', times: 12, due_days: '', action: 'draft',
  });
  const [name, setName] = useState(doc.lines[0]?.description ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <section class="card form-card repeat-panel">
      <h2>Repeat this {kind}</h2>
      <p class="muted small">
        Makes a new {kind} for {doc.contact.name} with the same lines on each date. In a line's description,{' '}
        <code>{'{month}'}</code> becomes the month it's for ("Rent for {'{month}'}" → "Rent for {new Date(`${values.date}T00:00:00Z`).toLocaleString(undefined, { month: 'long', year: 'numeric', timeZone: 'UTC' })}").
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      <label class="field"><span>Name</span><input value={name} onInput={(e) => setName(e.currentTarget.value)} placeholder="Shop rent" /></label>
      <ScheduleFields values={values} onChange={setValues} kind={kind} dateLabel="First one on" />
      <div class="actions">
        <Button
          variant="primary"
          busy={busy}
          onClick={() => {
            setBusy(true);
            setError(null);
            api<Repeat>('/repeats', 'POST', {
              document_id: doc.id,
              name,
              every: values.every,
              unit: values.unit,
              start_date: values.date,
              end_date: values.ends === 'on' && values.end_date ? values.end_date : null,
              times: values.ends === 'after' ? values.times : null,
              due_days: values.due_days === '' ? null : Number(values.due_days),
              action: values.action,
            })
              .then((r) => navigate(`/repeating/${r.id}`))
              .catch((e: unknown) => { setError(describe(e)); setBusy(false); });
          }}
        >
          Set it up
        </Button>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </section>
  );
}

/** One repeat: what it makes, when, and what it has made. */
export function RepeatDetail({ id }: { id: string }) {
  const money = useMoney();
  const [result, reload] = useLoad(() => api<Repeat>(`/repeats/${id}`), [id]);
  const [edit, setEdit] = useState<{ values: ScheduleValues; lines: RepeatLine[]; name: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const patch = (body: Record<string, unknown>, message: string) => {
    setBusy(true);
    setError(null);
    setDone(null);
    api(`/repeats/${id}`, 'PATCH', body)
      .then(() => { reload(); setEdit(null); setDone(message); })
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };

  return (
    <Loading result={result}>
      {() => {
        const r = (result as { data: Repeat }).data;
        const list = r.kind === 'invoice' ? '/repeating-invoices' : '/repeating-bills';
        const docPath = r.kind === 'invoice' ? KINDS.invoice.path : KINDS.bill.path;
        const startEdit = () =>
          setEdit({
            name: r.name,
            lines: r.template.lines.map((l) => ({ ...l })),
            values: {
              every: r.every,
              unit: r.unit,
              date: r.next_date ?? r.start_date,
              ends: r.end_date ? 'on' : r.times ? 'after' : 'never',
              end_date: r.end_date ?? '',
              times: r.times ?? 12,
              due_days: r.due_days === null ? '' : String(r.due_days),
              action: r.action,
            },
          });
        return (
          <>
            <p class="crumbs"><Link href={list}>Repeating {r.kind}s</Link></p>
            <PageHeader
              title={r.name || `Repeating ${r.kind}`}
              intro={`${r.contact.name} · ${r.schedule} · ${money(r.total)} each`}
              actions={<span class={`badge badge--big ${r.status === 'active' ? 'badge--sent' : r.status === 'paused' ? 'badge--paused' : 'badge--cancelled'}`}>{capitalise(r.status)}</span>}
            />
            {error && <Notice tone="error">{error}</Notice>}
            {done && <Notice tone="success">{done}</Notice>}
            {r.last_error && <Notice tone="error">Last time: {r.last_error}</Notice>}

            {r.status !== 'ended' && !edit && (
              <div class="toolbar actions-bar">
                <Button onClick={startEdit}>Change</Button>
                {r.status === 'active' && <Button busy={busy} onClick={() => patch({ status: 'paused' }, 'Paused: nothing is made until you resume it.')}>Pause</Button>}
                {r.status === 'paused' && <Button variant="primary" busy={busy} onClick={() => patch({ status: 'active' }, 'Resumed.')}>Resume</Button>}
                <Button variant="danger" busy={busy} onClick={() => confirm('End this repeat? Nothing more is made, and it can\'t be restarted.') && patch({ status: 'ended' }, 'Ended.')}>End</Button>
              </div>
            )}

            {edit ? (
              <section class="card form-card">
                <h2>Change</h2>
                <label class="field"><span>Name</span><input value={edit.name} onInput={(e) => setEdit({ ...edit, name: e.currentTarget.value })} /></label>
                <ScheduleFields values={edit.values} onChange={(values) => setEdit({ ...edit, values })} kind={r.kind} dateLabel="Next one on" />
                <table class="table table--plain table--compact repeat-lines">
                  <thead><tr><th>Description</th><th class="num">Quantity</th><th class="num">Unit price</th></tr></thead>
                  <tbody>
                    {edit.lines.map((line, i) => {
                      const setLine = (p: Partial<RepeatLine>) => setEdit({ ...edit, lines: edit.lines.map((l, j) => (j === i ? { ...l, ...p } : l)) });
                      return (
                        <tr key={i}>
                          <td><input aria-label="Description" value={line.description} onInput={(e) => setLine({ description: e.currentTarget.value })} /></td>
                          <td class="num"><input aria-label="Quantity" inputMode="decimal" value={line.quantity} onInput={(e) => setLine({ quantity: e.currentTarget.value })} /></td>
                          <td class="num"><input aria-label="Unit price" inputMode="decimal" value={line.unit_price} onInput={(e) => setLine({ unit_price: e.currentTarget.value })} /></td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                <div class="actions">
                  <Button
                    variant="primary"
                    busy={busy}
                    onClick={() => {
                      const v = edit.values;
                      patch(
                        {
                          name: edit.name,
                          every: v.every,
                          unit: v.unit,
                          next_date: v.date,
                          end_date: v.ends === 'on' && v.end_date ? v.end_date : null,
                          times: v.ends === 'after' ? v.times : null,
                          due_days: v.due_days === '' ? null : Number(v.due_days),
                          action: v.action,
                          template: { ...r.template, lines: edit.lines },
                        },
                        'Saved.',
                      );
                    }}
                  >
                    Save
                  </Button>
                  <Button onClick={() => setEdit(null)}>Cancel</Button>
                </div>
              </section>
            ) : (
              <div class="columns">
                <section class="card">
                  <h2 class="card__title">Each time</h2>
                  <table class="table table--plain">
                    <tbody>
                      {r.template.lines.map((l, i) => (
                        <tr key={i}>
                          <td>{l.description}</td>
                          <td class="muted num">{l.quantity !== '1' ? `${l.quantity} ×` : ''}</td>
                          <td class="num">{money(l.unit_price)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <p class="muted small">
                    {ACTIONS[r.action]}. Due {r.due_days === null ? 'on the usual terms' : `${r.due_days} days after its date`}.
                    {r.end_date ? ` Last one by ${formatDay(r.end_date)}.` : ''}
                    {r.times ? ` ${r.times} in all.` : ''}
                  </p>
                </section>
                <section class="card">
                  <h2 class="card__title">Coming up</h2>
                  {r.upcoming.length ? (
                    <ul class="plain-list">{r.upcoming.map((d) => <li key={d}>{formatDay(d)}</li>)}</ul>
                  ) : (
                    <p class="muted">{r.status === 'paused' ? 'Paused.' : 'Nothing more.'}</p>
                  )}
                </section>
              </div>
            )}

            <section class="card">
              <h2 class="card__title">Made so far ({r.made_count})</h2>
              {r.made.length === 0 ? (
                <p class="muted">Nothing yet. The first is made on {r.next_date ? formatDay(r.next_date) : '—'}.</p>
              ) : (
                <table class="table table--plain">
                  <tbody>
                    {r.made.map((m, i) => (
                      <tr key={i}>
                        <td>{formatDay(m.date)}</td>
                        <td>
                          {m.document_id ? <Link href={`/${docPath}/${m.document_id}`}>{m.number ?? 'Draft'}</Link> : <span class="repeat__error">Not made: {m.error}</span>}
                        </td>
                        <td class="muted">{m.status ? capitalise(m.status) : ''}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>
          </>
        );
      }}
    </Loading>
  );
}
