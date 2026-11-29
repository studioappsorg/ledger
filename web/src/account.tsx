/** Settings → Account: the account these books belong to (its name, people and books), and for
 * the install's administrator, every account on the install. */

import { useState } from 'preact/hooks';
import { api, type EntitySummary, type Session } from './api';
import { useSession } from './session';
import { Button, describe, formatDate, Loading, Notice, useLoad } from './ui';

interface Account {
  id: string;
  name: string;
  status: string;
  created_at: string;
  role: 'owner' | 'member' | null;
  people: Array<{ id: string; name: string; email: string; role: 'owner' | 'member' }>;
  books: EntitySummary[];
}

interface Listed {
  id: string;
  name: string;
  status: string;
  created_at: string;
  owners: string[];
  people: number;
  books: number;
  bytes: number;
}

function size(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function AccountCard() {
  const { updateUser } = useSession();
  const refresh = () => void api<Session>('/auth/me').then(updateUser);
  const [result, reload] = useLoad(() => api<Account>('/account'));
  const [name, setName] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <section class="card" id="account">
      <h2 class="card__title">Account</h2>
      <Loading result={result}>
        {() => {
          const account = (result as { data: Account }).data;
          const owner = account.role === 'owner';
          return (
            <>
              <p class="muted small">
                An account holds sets of books and the people who use them. Its owners can start and delete books
                and bring people in; members see only the books they've been given.
              </p>
              {error && <Notice tone="error">{error}</Notice>}
              {owner && name !== null ? (
                <form
                  class="account__rename"
                  onSubmit={(e) => {
                    e.preventDefault();
                    setBusy(true);
                    setError(null);
                    api('/account', 'PATCH', { name })
                      .then(() => { setName(null); reload(); refresh(); })
                      .catch((err: unknown) => setError(describe(err)))
                      .finally(() => setBusy(false));
                  }}
                >
                  <label class="field">
                    <span>Account name</span>
                    <input value={name} required maxLength={120} onInput={(e) => setName(e.currentTarget.value)} />
                  </label>
                  <div class="actions">
                    <Button type="submit" variant="primary" busy={busy}>Save</Button>
                    <Button onClick={() => setName(null)}>Cancel</Button>
                  </div>
                </form>
              ) : (
                <p>
                  <strong>{account.name || 'Unnamed account'}</strong>
                  <span class="muted"> · {account.books.length} set{account.books.length === 1 ? '' : 's'} of books
                    · since {formatDate(account.created_at)}</span>
                  {owner && (
                    <>
                      {' '}
                      <button type="button" class="link-button" onClick={() => setName(account.name)}>Rename</button>
                    </>
                  )}
                </p>
              )}
              {owner && account.people.length > 0 && (
                <table class="table table--plain table--compact">
                  <tbody>
                    {account.people.map((p) => (
                      <tr key={p.id}>
                        <td>{p.name || p.email}</td>
                        <td class="muted">{p.email}</td>
                        <td>{p.role === 'owner' ? 'Owner' : 'Member'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          );
        }}
      </Loading>
    </section>
  );
}

/** For whoever runs the server. */
export function InstallAccounts() {
  const { session } = useSession();
  const [result] = useLoad(() => api<{ data: Listed[] }>('/admin/accounts'));
  if (!session.is_admin) return null;
  return (
    <section class="card">
      <h2 class="card__title">Accounts on this install</h2>
      <p class="muted small">You run this server, so you can see every account on it. Their books stay private to them.</p>
      <Loading result={result}>
        {() => (
          <table class="table table--plain">
            <thead>
              <tr><th>Account</th><th>Owners</th><th class="num">People</th><th class="num">Books</th><th class="num">Space</th><th>Since</th></tr>
            </thead>
            <tbody>
              {(result as { data: { data: Listed[] } }).data.data.map((a) => (
                <tr key={a.id}>
                  <td>{a.name || <span class="muted">Unnamed</span>}{a.status !== 'active' && <span class="badge badge--cancelled">{a.status}</span>}</td>
                  <td class="muted">{a.owners.join(', ')}</td>
                  <td class="num">{a.people}</td>
                  <td class="num">{a.books}</td>
                  <td class="num">{size(a.bytes)}</td>
                  <td class="muted">{formatDate(a.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Loading>
    </section>
  );
}
