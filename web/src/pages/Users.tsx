/** Logins: who can use these books, and what they can do. Changes are for the owner. */

import { SignInActivity } from '../audit';
import { useState } from 'preact/hooks';
import { api, type AuthStatus, type Role, type User } from '../api';
import { useSession } from '../session';
import { Button, Checkbox, CopyText, Field, formatDate, Loading, Notice, PageHeader, Select, useLoad, useSubmit } from '../ui';
import { ask, FormBox } from '../box';
import { HUB } from '../studio';

const ROLE_WORDS: Record<Role, string> = {
  owner: 'Owner — everything, including logins and the lock date',
  bookkeeper: 'Bookkeeper — records day-to-day entries',
  accountant: 'Accountant — can see everything, change nothing',
};

export function Users() {
  const { session } = useSession();
  // Behind StudioHub, people and their roles are changed there; this page only lists them.
  const owner = !HUB && session.user.role === 'owner';
  const [result, reload] = useLoad(() => api<{ data: User[] }>('/users').then((r) => r.data));
  const [created, setCreated] = useState<{ email: string; password: string | null; invited?: boolean } | null>(null);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const change = (work: Promise<unknown>) => {
    setError(null);
    work.then(reload).catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  };

  return (
    <>
      {HUB && (
        <Notice tone="info">
          People, and what they can do in Ledger, are managed in StudioHub. Their role there applies to every set
          of books in this account.
        </Notice>
      )}
      <PageHeader title="Logins" intro="Everyone who can use these books." actions={owner && <Button variant="primary" onClick={() => setAdding(true)}>Add a login</Button>} />
      {error && <Notice tone="error">{error}</Notice>}
      {created && (
        <Notice tone="success">
          {created.invited ? (
            <>
              Invitation sent to {created.email}. The link works for 7 days; they choose their own password.
            </>
          ) : created.password ? (
            <>
              Login created for {created.email}. Their temporary password is <CopyText text={created.password} /> Pass
              it on; they can change it after logging in. It won't be shown again.
            </>
          ) : (
            <>
              {created.email} already has a login on this server, for other books. They can now open these books too,
              with their usual password.
            </>
          )}
        </Notice>
      )}
      <Loading result={result}>
        {() => (
          <table class="table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Email</th>
                <th>Role</th>
                <th>Last login</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(result as { data: User[] }).data.map((user) => (
                <tr key={user.id}>
                  <td>{user.name}</td>
                  <td>{user.email}</td>
                  <td>
                    {owner && user.id !== session.user.id ? (
                      <select aria-label="Role" value={user.role} onChange={(e) => change(api(`/users/${user.id}`, 'PATCH', { role: e.currentTarget.value }))}>
                        <option value="owner">Owner</option>
                        <option value="bookkeeper">Bookkeeper</option>
                        <option value="accountant">Accountant</option>
                      </select>
                    ) : (
                      user.role[0]!.toUpperCase() + user.role.slice(1)
                    )}
                  </td>
                  <td class="muted">{formatDate(user.last_login_at)}</td>
                  <td class="cell-actions">
                    {owner && user.id !== session.user.id && (
                      <Button variant="danger" onClick={async () => { if (await ask(`Remove ${user.email}'s login?`, 'Remove')) change(api(`/users/${user.id}`, 'DELETE')); }}>
                        Remove
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Loading>
      {adding && <AddUser onClose={() => setAdding(false)} onAdded={(email, password, invited) => { setAdding(false); setCreated({ email, password, invited }); reload(); }} />}
      {owner && <RequireTwoFactor />}
      {owner && <SignInActivity />}
    </>
  );
}

function AddUser({ onClose, onAdded }: { onClose: () => void; onAdded: (email: string, password: string | null, invited: boolean) => void }) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<Role>('bookkeeper');
  const [emailReady] = useLoad(() => api<AuthStatus>('/auth/status').then((s) => s.can_reset_password));
  const canInvite = emailReady.state === 'ready' && emailReady.data;
  const [how, setHow] = useState<'invite' | 'password'>('invite');
  const invite = canInvite && how === 'invite';
  const { busy, error, onSubmit } = useSubmit(async () => {
    const result = await api<{ user: User | null; temporary_password: string | null; invited?: boolean; email?: string }>(
      '/users',
      'POST',
      { name, email, role, invite },
    );
    setName('');
    setEmail('');
    onAdded(result.user?.email ?? result.email ?? email, result.temporary_password, result.invited ?? false);
  });
  return (
    <FormBox title="Add a login" action={invite ? 'Send invitation' : 'Add login'} busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      <div class="form-grid">
        <Field label="Name" value={name} onValue={setName} required />
        <Field label="Email" type="email" value={email} onValue={setEmail} required />
      </div>
      <Select label="Role" value={role} onValue={(r) => setRole(r as Role)} options={(Object.keys(ROLE_WORDS) as Role[]).map((r) => [r, ROLE_WORDS[r]])} />
      {canInvite && (
        <Select
          label="How they get in"
          value={how}
          onValue={(v) => setHow(v as 'invite' | 'password')}
          options={[
            ['invite', 'Email them an invitation: they choose their own password'],
            ['password', 'Make a temporary password for me to pass on'],
          ]}
        />
      )}
    </FormBox>
  );
}

interface TwoFactorRule {
  required: boolean;
  email_ready: boolean;
  on: string[];
}

/** Owner: everyone using these books must enter an emailed code when they log in. */
function RequireTwoFactor() {
  const [result, reload] = useLoad(() => api<TwoFactorRule>('/users/two-factor'));
  const [error, setError] = useState<string | null>(null);
  return (
    <section class="card">
      <h2 class="card__title">Two-factor login</h2>
      <Loading result={result}>
        {() => {
          const rule = (result as { data: TwoFactorRule }).data;
          return (
            <>
              {error && <Notice tone="error">{error}</Notice>}
              <Checkbox
                label="Require it for everyone who uses these books"
                hint="Each login then needs a 6-digit code sent to the person's email, unless they've ticked
                  “don't ask again on this device”."
                checked={rule.required}
                disabled={!rule.email_ready && !rule.required}
                onChecked={(required) => {
                  setError(null);
                  api('/users/two-factor', 'PUT', { required })
                    .then(reload)
                    .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
                }}
              />
              {!rule.email_ready && <p class="muted small">Set up email first (Settings → Email): codes are sent by email.</p>}
              {!rule.required && rule.on.length > 0 && (
                <p class="muted small">{rule.on.length === 1 ? '1 person has' : `${rule.on.length} people have`} turned it on for themselves.</p>
              )}
            </>
          );
        }}
      </Loading>
    </section>
  );
}
