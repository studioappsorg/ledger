/** The audit trail: a record's history (hidden behind a link until asked for), the full
 * trail on Reports, and sign-in activity for the owner. */

import { useEffect, useState } from 'preact/hooks';
import { api } from './api';
import { ServerPages } from '@studioapps/ui';
import { describe, formatDate } from './ui';
import { BASE } from './studio';

export interface AuditEntry {
  id: string;
  at: string;
  actor: { id: string | null; name: string; kind: 'user' | 'key' | 'system' | null };
  ip: string | null;
  user_agent: string | null;
  action: string;
  object: { type: string; id: string };
  entity_id: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
}

const THINGS: Record<string, string> = {
  transaction: 'Money in/out',
  journal: 'Journal entry',
  journal_entry: 'Journal entry',
  quote: 'Quote',
  invoice: 'Invoice',
  credit_note: 'Credit note',
  bill: 'Bill',
  supplier_credit: 'Supplier credit',
  payment: 'Payment',
  bank: 'Bank',
  bank_line: 'Bank line',
  bank_rule: 'Bank rule',
  inbox: 'Inbox',
  contact: 'Contact',
  item: 'Item',
  account: 'Account',
  attachment: 'Attachment',
  organisation: 'Business details',
  pack: 'Country setup',
  tax: 'Tax rate',
  settings: 'Settings',
  layout: 'Design',
  user: 'Login',
  api_key: 'API key',
  export: 'Export',
  backup: 'Backup',
  year_end: 'Year end',
  period: 'Period',
  login: 'Login',
  access: 'Access',
  entity: 'Books',
  password: 'Password',
  check: 'Check',
};

const DOINGS: Record<string, string> = {
  in: 'recorded (money in)',
  out: 'recorded (money out)',
  create: 'created',
  update: 'changed',
  delete: 'deleted',
  void: 'voided',
  post: 'posted',
  reverse: 'reversed',
  approve: 'approved',
  send: 'emailed',
  convert: 'converted',
  lock: 'locked',
  unlock: 'unlocked',
  match: 'matched',
  unmatch: 'unmatched',
  ignore: 'ignored',
  import: 'statement imported',
  apply_rules: 'rules applied',
  receive: 'received',
  file: 'filed',
  use: 'chosen',
  setup: 'set up',
  email: 'email settings changed',
  rate: 'changed',
  revoke: 'revoked',
  grant: 'given',
  role: 'role changed',
  success: 'signed in',
  failed: 'failed sign-in',
  blocked: 'blocked (too many tries)',
  first: 'first login created',
  change: 'changed',
  reset: 'reset',
  download: 'downloaded',
  restore: 'restored',
  run: 'run',
  closing_stock: 'closing stock posted',
};

/** "invoice.approve" → "Invoice approved". */
export function describeAction(action: string): string {
  if (action === 'logout') return 'Signed out';
  if (action === 'upgrade') return 'Upgraded';
  if (action === 'login.success') return 'Signed in';
  if (action === 'user.first') return 'First login created';
  const special: Record<string, string> = {
    'login.code_sent': 'Login code emailed',
    'login.code_failed': 'Wrong login code',
    'login.code_unsent': "Login code couldn't be sent",
    'invoice.remind': 'Reminder emailed',
    'contact.statement': 'Statement emailed',
    'opening.enter': 'Opening balances entered',
    'opening.undo': 'Opening balances undone',
    'two_factor.on': 'Two-factor login turned on',
    'two_factor.off': 'Two-factor login turned off',
    'two_factor.forget_devices': 'Remembered devices forgotten',
    'access.two_factor_required': 'Two-factor login required for these books',
    'access.two_factor_optional': 'Two-factor login no longer required',
    'access.invite': 'Invited to these books',
    'access.grant': 'Given access to these books',
    'account.invite': 'Invited to start an account',
    'install.email': 'Install email changed',
    'install.signup': 'Sign-up setting changed',
    signup: 'Signed up and confirmed their email',
    'invite.accept': 'Accepted an invitation',
    'password.reset': 'Password reset from an emailed link',
  };
  if (special[action]) return special[action];
  if (action === 'login.failed') return 'Sign-in failed';
  if (action === 'login.blocked') return 'Sign-in blocked (too many tries)';
  const [thing, doing = ''] = action.split('.', 2);
  if (thing === 'export') return `Exported ${doing.replace(/_/g, ' ')}`;
  return `${THINGS[thing] ?? thing.replace(/_/g, ' ')} ${DOINGS[doing] ?? doing.replace(/_/g, ' ')}`.trim();
}

/** What the entry was about, by its number or name where it has one. */
function label(entry: AuditEntry): string {
  const record = entry.after ?? entry.before ?? {};
  for (const key of ['number', 'name', 'filename', 'email']) {
    const value = record[key];
    if (typeof value === 'string' || typeof value === 'number') return key === 'number' ? `#${value}` : String(value);
  }
  return entry.object.id;
}

function how(entry: AuditEntry): string {
  if (entry.actor.kind === 'key') return 'API key';
  if (entry.actor.kind === 'system') return 'automatic';
  return '';
}

/** A short device description from the user agent, e.g. "Chrome on Windows". */
export function device(agent: string | null): string {
  if (!agent) return '';
  const browser = /Edg\//.test(agent) ? 'Edge' : /Firefox\//.test(agent) ? 'Firefox' : /Chrome\//.test(agent) ? 'Chrome' : /Safari\//.test(agent) ? 'Safari' : '';
  const system = /Windows/.test(agent) ? 'Windows' : /iPhone|iPad/.test(agent) ? 'iOS' : /Android/.test(agent) ? 'Android' : /Mac OS X/.test(agent) ? 'Mac' : /Linux/.test(agent) ? 'Linux' : '';
  if (browser || system) return [browser, system].filter(Boolean).join(' on ');
  return agent.length > 40 ? `${agent.slice(0, 40)}…` : agent;
}

const SHOWN = ['code', 'name', 'type', 'description', 'quantity', 'unit_price', 'amount', 'tax_code'];

/** A nested record in a few words: an account as "4100 Services income", a line as
 * "Tap repair · Dr 150.00". Lists show one item per line. */
function brief(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  if (Array.isArray(value)) return value.map(brief).join('\n') || '—';
  if (typeof value !== 'object') return String(value);
  const record = value as Record<string, unknown>;
  const parts: string[] = [];
  if (record.account && typeof record.account === 'object') parts.push(brief(record.account));
  for (const key of SHOWN) {
    const v = record[key];
    if (v !== null && v !== undefined && v !== '' && typeof v !== 'object') parts.push(String(v));
  }
  if (record.debit) parts.push(`Dr ${String(record.debit)}`);
  if (record.credit) parts.push(`Cr ${String(record.credit)}`);
  if (parts.length === 0 && typeof record.id === 'string') parts.push(record.id);
  return parts.join(' · ') || JSON.stringify(value);
}

function show(value: unknown): string {
  return brief(value);
}

/** Only what changed: one row per field, before and after. A new record shows its values. */
export function Changes({ before, after }: { before: AuditEntry['before']; after: AuditEntry['after'] }) {
  const keys = Array.from(new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})]));
  const rows = keys.filter((k) => JSON.stringify(before?.[k]) !== JSON.stringify(after?.[k]));
  if (rows.length === 0) return <p class="muted small">No field values recorded.</p>;
  return (
    <table class="table table--plain table--compact audit-changes">
      <thead>
        <tr>
          <th>Field</th>
          {before && <th>Before</th>}
          {after && <th>After</th>}
        </tr>
      </thead>
      <tbody>
        {rows.map((k) => (
          <tr key={k}>
            <td class="muted">{k.replace(/_/g, ' ')}</td>
            {before && <td>{show(before[k])}</td>}
            {after && <td>{show(after[k])}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function EntryRow({ entry, showThing = true }: { entry: AuditEntry; showThing?: boolean }) {
  const [open, setOpen] = useState(false);
  const via = how(entry);
  const where = [entry.ip, device(entry.user_agent)].filter(Boolean).join(' · ');
  const hasChanges = Boolean(entry.before || entry.after);
  return (
    <li class="audit-entry" data-opened={open || undefined}>
      <div class="audit-entry__line">
        <span class="audit-entry__when">{formatDate(entry.at)}</span>
        <span class="audit-entry__who">
          {entry.actor.name}
          {via && <span class="muted"> ({via})</span>}
        </span>
        <span class="audit-entry__what">
          {describeAction(entry.action)}
          {showThing && label(entry) && <span class="muted small"> {label(entry)}</span>}
        </span>
        {hasChanges && (
          <button type="button" class="link-button small" aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? 'Hide changes' : 'Changes'}
          </button>
        )}
      </div>
      {where && <div class="muted small audit-entry__where">From {where}</div>}
      {open && <Changes before={entry.before} after={entry.after} />}
    </li>
  );
}

/** A "History" link under a record. Nothing is loaded or shown until it's clicked. */
/** `shown`: open from the start, with no button (it has a tab of its own). */
export function History({ type, id, shown = false }: { type: string; id: string; shown?: boolean }) {
  const [open, setOpen] = useState(false);
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next) {
      setError(null);
      api<{ data: AuditEntry[] }>(`/history/${type}/${encodeURIComponent(id)}`)
        .then((r) => setEntries(r.data))
        .catch((e: unknown) => setError(describe(e)));
    }
  };

  useEffect(() => {
    if (shown) toggle();
  }, []);

  return (
    <div class="history">
      {!shown && <button type="button" class="link-button small history__link" aria-expanded={open} onClick={toggle}>
        {open ? 'Hide history' : 'History'}
      </button>}
      {open && (
        <section class="card history__card" aria-label="History">
          {error && <p class="muted">{error}</p>}
          {!error && entries === null && <p class="muted">Loading…</p>}
          {entries && entries.length === 0 && <p class="muted">Nothing recorded yet.</p>}
          {entries && entries.length > 0 && (
            <ol class="audit-list">
              {entries.map((e) => <EntryRow key={e.id} entry={e} showThing={e.object.id !== id} />)}
            </ol>
          )}
        </section>
      )}
    </div>
  );
}

interface Person { id: string; name: string; kind: string; entries: number }

/** Reports → Audit trail: everything, newest first, filtered by date, person and area. */
export function AuditTrailReport({ from: start, to: end }: { from: string; to: string }) {
  const [from, setFrom] = useState(start);
  const [to, setTo] = useState(end);
  const [person, setPerson] = useState('');
  const [area, setArea] = useState('');
  const [people, setPeople] = useState<{ data: Person[]; areas: string[] } | null>(null);
  useEffect(() => {
    api<{ data: Person[]; areas: string[] }>('/audit-log/people').then(setPeople).catch(() => undefined);
  }, []);
  const query = new URLSearchParams({ from, to, ...(person ? { actor_id: person } : {}), ...(area ? { area } : {}) });

  return (
    <section class="card report">
      <div class="toolbar">
        <label class="field"><span>From</span><input type="date" value={from} onInput={(e) => e.currentTarget.value && setFrom(e.currentTarget.value)} /></label>
        <label class="field"><span>To</span><input type="date" value={to} onInput={(e) => e.currentTarget.value && setTo(e.currentTarget.value)} /></label>
        <label class="field">
          <span>Who</span>
          <select value={person} onChange={(e) => setPerson(e.currentTarget.value)}>
            <option value="">Everyone</option>
            {people?.data.map((p) => (
              <option key={p.id} value={p.id}>{p.name}{p.kind === 'key' ? ' (API key)' : ''}</option>
            ))}
          </select>
        </label>
        <label class="field">
          <span>Area</span>
          <select value={area} onChange={(e) => setArea(e.currentTarget.value)}>
            <option value="">Everything</option>
            {people?.areas.map((a) => <option key={a} value={a}>{a[0].toUpperCase() + a.slice(1)}</option>)}
          </select>
        </label>
        <a class="btn" href={`${BASE}/api/v1/export/audit-trail.csv?from=${from}&to=${to}`} download>Download CSV</a>
      </div>
      <p class="muted small">
        Every change is kept: who made it, when, from where, and the record before and after. Entries can't be
        edited or removed, and each is chained to the one before so tampering shows up in the nightly check.
      </p>
      <ServerPages<AuditEntry>
        of={query.toString()} row={64} head={0} problem={describe}
        load={(limit, offset) => api(`/audit-log?${query.toString()}&limit=${limit}&offset=${offset}`)}
        empty={<p class="muted">Nothing in this period.</p>}
      >
        {(shown) => <ol class="audit-list">{shown.map((e) => <EntryRow key={e.id} entry={e} />)}</ol>}
      </ServerPages>
    </section>
  );
}

/** Settings → Logins (owner): sign-ins, failed attempts, and access changes for these books. */
export function SignInActivity() {
  const [open, setOpen] = useState(false);
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next)
      api<{ data: AuditEntry[] }>('/users/activity')
        .then((r) => setEntries(r.data))
        .catch((e: unknown) => setError(describe(e)));
  };
  return (
    <section class="card">
      <h2 class="card__title">Sign-in activity</h2>
      <p class="muted small">Logins, failed attempts, password changes and access given or taken away.</p>
      <button type="button" class="link-button" aria-expanded={open} onClick={toggle}>
        {open ? 'Hide sign-in activity' : 'Show sign-in activity'}
      </button>
      {open && error && <p class="muted">{error}</p>}
      {open && !error && entries === null && <p class="muted">Loading…</p>}
      {open && entries && entries.length === 0 && <p class="muted">Nothing recorded yet.</p>}
      {open && entries && entries.length > 0 && (
        <ol class="audit-list">
          {entries.map((e) => <EntryRow key={e.id} entry={e} showThing={e.action.startsWith('access.')} />)}
        </ol>
      )}
    </section>
  );
}
