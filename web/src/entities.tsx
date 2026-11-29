/**
 * Entities: the separate sets of books on this install. Switching reloads the app, so
 * every screen starts clean on the books just opened.
 */

import { useState } from 'preact/hooks';
import { api, type EntitySummary, type Session } from './api';
import { Brand } from './nav';
import { Link, navigate } from './router';
import { useSession } from './session';
import { Button, describe, Field, Notice, useSubmit } from './ui';
import { HUB } from './studio';

const COUNTRIES: Record<string, string> = { AU: 'Australia', NZ: 'New Zealand', US: 'United States' };

export function describeEntity(entity: EntitySummary): string {
  if (!entity.setup_complete) return 'Not set up yet';
  const kind = entity.entity_type === 'club' ? 'Club' : 'Business';
  return `${kind}, ${COUNTRIES[entity.country ?? ''] ?? entity.country}`;
}

export const SAMPLE_COUNTRIES: Array<[string, string]> = [
  ['AU', 'Australia'],
  ['NZ', 'New Zealand'],
  ['GB', 'United Kingdom'],
  ['US', 'United States'],
  ['CA', 'Canada'],
];

/** Make a sample company (six months of a small plumbing business) and open it. */
export async function makeSample(country: string): Promise<void> {
  await api<Session>('/entities/sample', 'POST', { country });
  navigate('/', { replace: true });
  window.location.reload();
}

/** Above every page of a sample company: what it is, and how to get rid of it. */
export function SampleBanner() {
  const { session } = useSession();
  const current = session.entities.find((e) => e.id === session.entity_id);
  if (!current?.sample) return null;
  const own = session.entities.find((e) => !e.sample && e.id !== current.id);
  return (
    <div class="sample-banner" role="note">
      <strong>Sample company.</strong> Six months of a small plumbing business, to explore: open anything, change
      anything, try the reports. Nothing here is real.{' '}
      {own && (
        <>
          <button type="button" class="link-button" onClick={() => void openEntity(own.id)}>Back to {own.name}</button>
          {' · '}
        </>
      )}
      <Link href="/settings#entities">Delete it when you're done</Link>
    </div>
  );
}

/** "Try a sample company" with a choice of country. */
export function SampleButton({ initialCountry = 'AU', label = 'Try a sample company' }: { initialCountry?: string; label?: string }) {
  const [country, setCountry] = useState(SAMPLE_COUNTRIES.some(([c]) => c === initialCountry) ? initialCountry : 'AU');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <div class="sample-make">
      <select aria-label="Where the sample is" value={country} onChange={(e) => setCountry(e.currentTarget.value)}>
        {SAMPLE_COUNTRIES.map(([code, name]) => <option key={code} value={code}>{name}</option>)}
      </select>
      <Button
        busy={busy}
        onClick={() => {
          setBusy(true);
          setError(null);
          makeSample(country).catch((e: unknown) => { setError(describe(e)); setBusy(false); });
        }}
      >
        {busy ? 'Making it…' : label}
      </Button>
      {error && <Notice tone="error">{error}</Notice>}
    </div>
  );
}

export async function openEntity(id: string): Promise<void> {
  await api<Session>(`/entities/${id}/open`, 'POST');
  navigate('/', { replace: true });
  window.location.reload();
}

/** The switcher in the app bar; shown when there's more than one set of books. */
/** Books grouped by account, when there's more than one account to tell apart. */
export function byAccount(session: Session): Array<[string | null, EntitySummary[]]> {
  const ids = new Set(session.entities.map((e) => e.account?.id ?? ''));
  if (ids.size < 2) return [[null, session.entities]];
  const groups = new Map<string, EntitySummary[]>();
  for (const entity of session.entities) {
    const label = accountLabel(session, entity.account);
    groups.set(label, [...(groups.get(label) ?? []), entity]);
  }
  return [...groups.entries()];
}

function accountLabel(session: Session, account: EntitySummary['account']): string {
  if (!account) return 'Other books';
  const mine = session.accounts.find((a) => a.id === account.id);
  if (account.name) return account.name;
  return mine?.role === 'owner' ? 'Your account' : 'Shared with you';
}

export function EntitySwitcher() {
  const { session } = useSession();
  if (session.entities.length < 2) return null;
  return (
    <select
      class="entity-switch"
      aria-label="Books"
      value={session.entity_id ?? ''}
      onChange={(event) => {
        const id = (event.target as HTMLSelectElement).value;
        if (id === 'manage') navigate('/settings#entities');
        else if (id !== session.entity_id) void openEntity(id);
      }}
    >
      {byAccount(session).map(([label, list]) =>
        label === null ? (
          list.map((entity) => <option key={entity.id} value={entity.id}>{entity.name}</option>)
        ) : (
          <optgroup key={label} label={label}>
            {list.map((entity) => <option key={entity.id} value={entity.id}>{entity.name}</option>)}
          </optgroup>
        ),
      )}
      <option value="manage">Manage…</option>
    </select>
  );
}

/** Start a new set of books; the setup questions follow. */
export function NewEntityForm({ onCancel }: { onCancel?: () => void }) {
  const [name, setName] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api<Session>('/entities', 'POST', { name: name.trim() });
    navigate('/', { replace: true });
    window.location.reload();
  });
  return (
    <form class="entity-new" onSubmit={onSubmit}>
      {error && <Notice tone="error">{error}</Notice>}
      <Field
        label="Name"
        hint="The business, club or person these books are for. You can change it in the next step."
        value={name}
        onValue={setName}
      />
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy}>Create and set up</Button>
        {onCancel && <Button onClick={onCancel}>Cancel</Button>}
      </div>
    </form>
  );
}

/** Delete, after a plain warning and the name typed again. */
function DeleteEntity({ entity, onCancel }: { entity: EntitySummary; onCancel: () => void }) {
  const [typed, setTyped] = useState('');
  const matches = typed.trim().toLowerCase() === entity.name.trim().toLowerCase();
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api(`/entities/${entity.id}`, 'DELETE', { confirm_name: typed });
    navigate('/settings', { replace: true });
    window.location.reload();
  });
  return (
    <form class="entity-delete" onSubmit={onSubmit}>
      <Notice tone="error">
        <strong>Deleting {entity.name} is permanent.</strong> Every transaction, invoice, bill, contact, report and
        attached file in these books is deleted, and everyone loses access to them. This can't be undone in
        LedgerStudio.
        {entity.entries > 0 && ` These books have ${entity.entries} ${entity.entries === 1 ? 'entry' : 'entries'}.`}
      </Notice>
      <p class="muted small">
        If you might need them later, download a backup first (open these books, then Settings → Backups). The server
        also keeps a final backup in its backups folder, which only the server's administrator can restore.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      <Field label={`Type ${entity.name} to confirm`} value={typed} onValue={setTyped} />
      <div class="actions">
        <Button type="submit" variant="danger-solid" busy={busy} disabled={!matches}>
          Delete permanently
        </Button>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}

const ROLE_WORDS: Record<string, string> = { owner: 'Owner', bookkeeper: 'Bookkeeper', accountant: 'Accountant (read only)' };

/** The Entities card in Settings: list, open, create, delete. */
export function EntitiesCard() {
  const { session } = useSession();
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [opening, setOpening] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  return (
    <section class="card form-card" id="entities">
      <h2>Entities</h2>
      <p class="muted small">
        Each business, club or person has its own separate set of books, with its own country, tax settings and
        logins. Switch between them from the top bar.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      <ul class="entity-list">
        {session.entities.map((entity) => {
          const current = entity.id === session.entity_id;
          return (
            <li key={entity.id} class={current ? 'is-current' : undefined}>
              <div class="entity-list__row">
                <div>
                  <strong>{entity.name}</strong>
                  {current && <span class="badge">Open</span>}
                  {entity.sample && <span class="badge badge--paused">Sample</span>}
                  <div class="muted small">
                    {describeEntity(entity)} · {ROLE_WORDS[entity.role ?? ''] ?? entity.role}
                  </div>
                </div>
                <div class="entity-list__actions">
                  {!current && (
                    <Button
                      busy={opening === entity.id}
                      onClick={() => {
                        setOpening(entity.id);
                        openEntity(entity.id).catch((e: unknown) => {
                          setOpening(null);
                          setError(String(e));
                        });
                      }}
                    >
                      Open
                    </Button>
                  )}
                  {entity.role === 'owner' && deleting !== entity.id && (
                    <Button variant="danger" onClick={() => setDeleting(entity.id)}>
                      Delete…
                    </Button>
                  )}
                </div>
              </div>
              {deleting === entity.id && <DeleteEntity entity={entity} onCancel={() => setDeleting(null)} />}
            </li>
          );
        })}
      </ul>
      {session.can_create_entities &&
        (creating ? (
          <NewEntityForm onCancel={() => setCreating(false)} />
        ) : (
          <div class="actions">
            <Button variant="primary" onClick={() => setCreating(true)}>New entity</Button>
            <SampleButton label="Add a sample company" />
          </div>
        ))}
    </section>
  );
}

/** When no books are open: the ones you can open, or a new one. */
export function NoBooks() {
  const { session, signOut } = useSession();
  return (
    <main class="auth">
      <div class="card auth__card">
        <Brand />
        <h1>Choose your books</h1>
        {session.entities.length > 0 ? (
          <ul class="entity-list">
            {session.entities.map((entity) => (
              <li key={entity.id}>
                <div class="entity-list__row">
                  <div>
                    <strong>{entity.name}</strong>
                    <div class="muted small">{describeEntity(entity)}</div>
                  </div>
                  <Button variant="primary" onClick={() => void openEntity(entity.id)}>Open</Button>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p class="muted">You don't have access to any books on this server yet.</p>
        )}
        {session.can_create_entities && (
          <>
            <h2>Start new books</h2>
            <NewEntityForm />
          </>
        )}
        {!session.can_create_entities && session.entities.length === 0 && (
          <p class="muted small">Ask the owner of the books you work on to give you access.</p>
        )}
        {!HUB && (
          <p>
            <button type="button" class="link-button" onClick={() => void signOut()}>Log out</button>
          </p>
        )}
      </div>
    </main>
  );
}
