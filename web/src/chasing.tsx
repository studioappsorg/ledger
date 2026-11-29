/** Getting paid: the overdue list with reminders, an invoice's reminder, and a customer's
 * statement. */

import { useEffect, useState } from 'preact/hooks';
import { api, type Contact, type Doc } from './api';
import { formatDay, today, useMoney } from './org';
import { Link } from './router';
import { Button, Checkbox, describe, formatDate, Loading, Notice, PageHeader, useLoad } from './ui';
import { SideTabs } from './repeating';
import { BASE } from './studio';

interface OverdueInvoice {
  id: string;
  number: string;
  due_date: string;
  days_late: number;
  owing: string;
  reminders: number;
  reminded_at: string | null;
}

interface OverdueCustomer {
  contact: { id: string; name: string; email: string };
  invoices: OverdueInvoice[];
  owing: string;
  oldest_days: number;
  last_reminded: string | null;
}

interface RemindResult {
  sent: Array<{ contact: { name: string }; invoices: number; owing: string }>;
  skipped: Array<{ contact: { id: string; name: string }; reason: string }>;
}

/** Sales → Overdue: who's late, by how much, and one click to remind them. */
export function Overdue() {
  const money = useMoney();
  const [result, reload] = useLoad(() => api<{ data: OverdueCustomer[]; email_ready: boolean }>('/overdue'));
  const [chosen, setChosen] = useState<Set<string> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<RemindResult | null>(null);

  return (
    <>
      <PageHeader title="Sales" intro="Quotes, invoices and credit notes. Who owes you, and how late it is." />
      <SideTabs side="sale" current="/overdue" />
      {error && <Notice tone="error">{error}</Notice>}
      {outcome && (
        <Notice tone={outcome.skipped.length ? 'info' : 'success'}>
          {outcome.sent.length
            ? `Reminders sent to ${outcome.sent.map((s) => s.contact.name).join(', ')}.`
            : 'No reminders were sent.'}
          {outcome.skipped.map((s) => (
            <span key={s.contact.id}> {s.contact.name}: {s.reason.toLowerCase()} (<Link href={`/contacts/${s.contact.id}`}>add one</Link>).</span>
          ))}
        </Notice>
      )}
      <Loading result={result}>
        {() => {
          const { data, email_ready } = (result as { data: { data: OverdueCustomer[]; email_ready: boolean } }).data;
          if (!data.length)
            return (
              <div class="empty">
                <h2>Nobody's overdue</h2>
                <p class="muted">Every invoice is paid or not yet due.</p>
              </div>
            );
          const selected = chosen ?? new Set(data.filter((d) => d.contact.email).map((d) => d.contact.id));
          const toggle = (id: string) => {
            const next = new Set(selected);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            setChosen(next);
          };
          return (
            <>
              <section class="card">
                <p class="muted small">
                  A reminder is one friendly email per customer listing their overdue invoices, with their statement
                  attached. You can also remind about one invoice, with your own words, from the invoice itself.
                </p>
                {!email_ready && <Notice>Set up email first (Settings → Email) to send reminders.</Notice>}
                <table class="table table--plain overdue">
                  <thead>
                    <tr>
                      <th />
                      <th>Customer</th>
                      <th>Invoices</th>
                      <th class="num">Most days late</th>
                      <th class="num">Overdue</th>
                      <th>Last reminded</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {data.map((d) => (
                      <tr key={d.contact.id}>
                        <td>
                          <input
                            type="checkbox"
                            aria-label={`Remind ${d.contact.name}`}
                            disabled={!d.contact.email}
                            checked={selected.has(d.contact.id)}
                            onChange={() => toggle(d.contact.id)}
                          />
                        </td>
                        <td>
                          <Link href={`/contacts/${d.contact.id}`}>{d.contact.name}</Link>
                          {!d.contact.email && <div class="muted small">No email address</div>}
                        </td>
                        <td class="overdue__invoices">
                          {d.invoices.map((i) => (
                            <Link key={i.id} href={`/invoices/${i.id}`}>{i.number}</Link>
                          ))}
                        </td>
                        <td class="num">{d.oldest_days}</td>
                        <td class="num">{money(d.owing)}</td>
                        <td class="muted">{d.last_reminded ? formatDate(d.last_reminded) : 'Never'}</td>
                        <td class="cell-actions">
                          <a class="link-button" href={`${BASE}/api/v1/contacts/${d.contact.id}/statement.pdf`} target="_blank" rel="noopener">Statement</a>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div class="actions">
                  <Button
                    variant="primary"
                    busy={busy}
                    disabled={!email_ready || selected.size === 0}
                    onClick={() => {
                      if (!confirm(`Email reminders to ${selected.size} customer${selected.size === 1 ? '' : 's'}?`)) return;
                      setBusy(true);
                      setError(null);
                      setOutcome(null);
                      api<RemindResult>('/overdue/remind', 'POST', { contact_ids: [...selected] })
                        .then((r) => { setOutcome(r); setChosen(null); reload(); })
                        .catch((e: unknown) => setError(describe(e)))
                        .finally(() => setBusy(false));
                    }}
                  >
                    Send reminders ({selected.size})
                  </Button>
                </div>
              </section>
            </>
          );
        }}
      </Loading>
    </>
  );
}

interface Draft {
  to: string;
  subject: string;
  text: string;
  reminders: number;
  reminded_at: string | null;
}

/** On an overdue invoice: write (or accept) the reminder and send it. */
export function ReminderPanel({ doc, onSent, onCancel }: { doc: Doc; onSent: (to: string) => void; onCancel: () => void }) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [statement, setStatement] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<Draft>(`/invoices/${doc.id}/reminder`).then(setDraft).catch((e: unknown) => setError(describe(e)));
  }, [doc.id]);
  return (
    <section class="card form-card reminder">
      <h2>Send a reminder</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {!draft && !error && <p class="muted">Loading…</p>}
      {draft && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setBusy(true);
            setError(null);
            api(`/invoices/${doc.id}/remind`, 'POST', {
              to: draft.to || undefined,
              subject: draft.subject,
              message: draft.text,
              attach_statement: statement,
            })
              .then(() => onSent(draft.to))
              .catch((err: unknown) => setError(describe(err)))
              .finally(() => setBusy(false));
          }}
        >
          {draft.reminders > 0 && (
            <p class="muted small">
              Reminded {draft.reminders === 1 ? 'once' : `${draft.reminders} times`}, last on {formatDate(draft.reminded_at)}.
            </p>
          )}
          <label class="field"><span>To</span>
            <input type="email" value={draft.to} required onInput={(e) => setDraft({ ...draft, to: e.currentTarget.value })} />
          </label>
          <label class="field"><span>Subject</span>
            <input value={draft.subject} required onInput={(e) => setDraft({ ...draft, subject: e.currentTarget.value })} />
          </label>
          <label class="field"><span>Message</span>
            <textarea rows={10} value={draft.text} onInput={(e) => setDraft({ ...draft, text: e.currentTarget.value })} />
          </label>
          <Checkbox label="Attach their statement too" hint="The invoice is always attached." checked={statement} onChecked={setStatement} />
          <div class="actions">
            <Button type="submit" variant="primary" busy={busy}>Send reminder</Button>
            <Button onClick={onCancel}>Cancel</Button>
          </div>
        </form>
      )}
    </section>
  );
}

function monthBefore(): { from: string; to: string } {
  const now = new Date(`${today()}T00:00:00Z`);
  const end = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 0));
  const start = new Date(Date.UTC(end.getUTCFullYear(), end.getUTCMonth(), 1));
  return { from: start.toISOString().slice(0, 10), to: end.toISOString().slice(0, 10) };
}

/** On a customer: their statement, to download or email. */
export function StatementCard({ contact }: { contact: Contact }) {
  const money = useMoney();
  const last = monthBefore();
  const [kind, setKind] = useState<'outstanding' | 'activity'>('outstanding');
  const [asAt, setAsAt] = useState(today());
  const [from, setFrom] = useState(last.from);
  const [to, setTo] = useState(last.to);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const query = kind === 'outstanding' ? `kind=outstanding&as_at=${asAt}` : `kind=activity&from=${from}&to=${to}`;
  const [preview] = useLoad(() => api<{ balance: string }>(`/contacts/${contact.id}/statement?${query}`), [query]);
  if (contact.kind === 'supplier') return null;
  return (
    <section class="card statement-card">
      <h2 class="card__title">Statement</h2>
      <div class="segmented" role="group" aria-label="Kind of statement">
        <button type="button" class={kind === 'outstanding' ? 'is-active' : ''} onClick={() => setKind('outstanding')}>What's owing</button>
        <button type="button" class={kind === 'activity' ? 'is-active' : ''} onClick={() => setKind('activity')}>Activity for a period</button>
      </div>
      <div class="toolbar">
        {kind === 'outstanding' ? (
          <label class="field"><span>As at</span><input type="date" value={asAt} onInput={(e) => e.currentTarget.value && setAsAt(e.currentTarget.value)} /></label>
        ) : (
          <>
            <label class="field"><span>From</span><input type="date" value={from} onInput={(e) => e.currentTarget.value && setFrom(e.currentTarget.value)} /></label>
            <label class="field"><span>To</span><input type="date" value={to} onInput={(e) => e.currentTarget.value && setTo(e.currentTarget.value)} /></label>
          </>
        )}
      </div>
      <p>
        Balance owing:{' '}
        <strong>{preview.state === 'ready' ? money(preview.data.balance) : '…'}</strong>
        {kind === 'outstanding' ? ` at ${formatDay(asAt)}` : ` at ${formatDay(to)}`}
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      {message && <Notice tone="success">{message}</Notice>}
      <div class="actions">
        <a class="btn" href={`${BASE}/api/v1/contacts/${contact.id}/statement.pdf?${query}`} target="_blank" rel="noopener">PDF</a>
        <Button
          busy={busy}
          disabled={!contact.email}
          onClick={() => {
            setBusy(true);
            setError(null);
            setMessage(null);
            const body = kind === 'outstanding' ? { kind, as_at: asAt } : { kind, from, to };
            api<{ sent_to: string }>(`/contacts/${contact.id}/statement/send`, 'POST', body)
              .then((r) => setMessage(`Statement emailed to ${r.sent_to}.`))
              .catch((e: unknown) => setError(describe(e)))
              .finally(() => setBusy(false));
          }}
        >
          Email it
        </Button>
        {!contact.email && <span class="muted small">Add an email address to send it.</span>}
      </div>
    </section>
  );
}
