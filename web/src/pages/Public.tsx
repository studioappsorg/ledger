/**
 * The pages you can reach without logging in: signing up, confirming an email
 * address, a forgotten password, and accepting an invitation. The links in the
 * emails land on /verify, /reset and /invite with a `token` in the address.
 */

import type { ComponentChildren } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import { api, type Session } from '../api';
import { Brand } from '../nav';
import { navigate } from '../router';
import { Button, describe, Field, Notice, useSubmit } from '../ui';

const PASSWORD_HINT = 'At least 10 characters. A few random words works well.';

export const PUBLIC_PATHS = ['/signup', '/verify', '/forgot', '/reset', '/invite'];

/** Which public page the address is for, or null for the login page. */
export function publicPage(path: string): string | null {
  return PUBLIC_PATHS.includes(path) ? path : null;
}

function token(): string {
  return new URLSearchParams(location.search).get('token') ?? '';
}

function Card({ title, children }: { title: string; children: ComponentChildren }) {
  return (
    <main class="auth">
      <div class="card auth__card">
        <Brand />
        <h1>{title}</h1>
        {children}
      </div>
    </main>
  );
}

function BackToLogin({ label = 'Back to log in' }: { label?: string }) {
  return (
    <p class="small">
      <a href="/" onClick={(e) => { e.preventDefault(); navigate('/'); }}>{label}</a>
    </p>
  );
}

export function PublicPage({ path, onDone }: { path: string; onDone: (session: Session) => void }) {
  switch (path) {
    case '/signup':
      return <SignUp />;
    case '/verify':
      return <Verify onDone={onDone} />;
    case '/forgot':
      return <Forgot />;
    case '/reset':
      return <Reset />;
    case '/invite':
      return <Accept onDone={onDone} />;
    default:
      return null;
  }
}

function SignUp() {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [business, setBusiness] = useState('');
  const [sent, setSent] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api('/auth/register', 'POST', { name, email, password, account_name: business });
    setSent(true);
  });

  if (sent) {
    return (
      <Card title="Check your email">
        <p>
          We've sent a link to <strong>{email}</strong>. Follow it within 24 hours to finish signing up.
        </p>
        <p class="muted small">Nothing there? Check your spam folder, or sign up again to send another link.</p>
        <BackToLogin />
      </Card>
    );
  }
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={onSubmit}>
        <Brand />
        <h1>Create an account</h1>
        <p class="muted">Free. You'll get your own books; invite your bookkeeper or accountant later.</p>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="Your name" value={name} onValue={setName} autoComplete="name" required />
        <Field label="Email" type="email" value={email} onValue={setEmail} autoComplete="email" required />
        <Field
          label="Password"
          type="password"
          value={password}
          onValue={setPassword}
          autoComplete="new-password"
          hint={PASSWORD_HINT}
          required
        />
        <Field
          label="Business or club name"
          value={business}
          onValue={setBusiness}
          autoComplete="organization"
          hint="Optional. You can change it later."
        />
        <Button type="submit" variant="primary" busy={busy}>
          Create account
        </Button>
        <BackToLogin label="Already have a login? Log in" />
      </form>
    </main>
  );
}

function Verify({ onDone }: { onDone: (session: Session) => void }) {
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<Session>('/auth/verify', 'POST', { token: token() })
      .then((session) => {
        navigate('/', { replace: true });
        onDone(session);
      })
      .catch((e: unknown) => setError(describe(e)));
  }, [onDone]);

  if (!error) return <Card title="Confirming your email…"><p class="muted">One moment.</p></Card>;
  return (
    <Card title="That link didn't work">
      <Notice tone="error">{error}</Notice>
      <p class="muted small">Links work once, for 24 hours. Sign up again to get a new one.</p>
      <BackToLogin />
    </Card>
  );
}

function Forgot() {
  const [email, setEmail] = useState('');
  const [sent, setSent] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api('/auth/forgot', 'POST', { email });
    setSent(true);
  });

  if (sent) {
    return (
      <Card title="Check your email">
        <p>
          If <strong>{email}</strong> has a login here, a link to choose a new password is on its way. It works
          for an hour.
        </p>
        <BackToLogin />
      </Card>
    );
  }
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={onSubmit}>
        <Brand />
        <h1>Forgotten your password?</h1>
        <p class="muted">We'll email you a link to choose a new one.</p>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="Email" type="email" value={email} onValue={setEmail} autoComplete="username" required />
        <Button type="submit" variant="primary" busy={busy}>
          Send the link
        </Button>
        <BackToLogin />
      </form>
    </main>
  );
}

function Reset() {
  const [password, setPassword] = useState('');
  const [done, setDone] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api('/auth/reset', 'POST', { token: token(), password });
    setDone(true);
  });

  if (done) {
    return (
      <Card title="Password changed">
        <p>You've been logged out everywhere. Log in with your new password.</p>
        <BackToLogin label="Log in" />
      </Card>
    );
  }
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={onSubmit}>
        <Brand />
        <h1>Choose a new password</h1>
        {error && <Notice tone="error">{error}</Notice>}
        <Field
          label="New password"
          type="password"
          value={password}
          onValue={setPassword}
          autoComplete="new-password"
          hint={PASSWORD_HINT}
          required
        />
        <Button type="submit" variant="primary" busy={busy}>
          Change password
        </Button>
        <BackToLogin />
      </form>
    </main>
  );
}

interface Invitation {
  email: string;
  kind: 'books' | 'account';
  name: string;
  books: string | null;
  role: string | null;
  invited_by: string;
}

function Accept({ onDone }: { onDone: (session: Session) => void }) {
  const [invite, setInvite] = useState<Invitation | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  useEffect(() => {
    api<Invitation>(`/auth/invitation?token=${encodeURIComponent(token())}`)
      .then((found) => {
        setInvite(found);
        setName(found.name);
      })
      .catch((e: unknown) => setProblem(describe(e)));
  }, []);
  const { busy, error, onSubmit } = useSubmit(async () => {
    const session = await api<Session>('/auth/accept', 'POST', { token: token(), name, password });
    navigate('/', { replace: true });
    onDone(session);
  });

  if (problem) {
    return (
      <Card title="That invitation didn't work">
        <Notice tone="error">{problem}</Notice>
        <p class="muted small">Invitations work once, for 7 days. Ask for a new one.</p>
        <BackToLogin />
      </Card>
    );
  }
  if (!invite) return <Card title="Opening your invitation…"><p class="muted">One moment.</p></Card>;
  const who = invite.invited_by || 'Someone';
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={onSubmit}>
        <Brand />
        <h1>{invite.kind === 'books' ? `Join ${invite.books ?? 'the books'}` : 'Start your account'}</h1>
        <p class="muted">
          {invite.kind === 'books'
            ? `${who} has invited you to work on ${invite.books ?? 'their books'}${invite.role ? ` as ${roleName(invite.role)}` : ''}.`
            : `${who} has invited you to keep your own books here.`}{' '}
          Choose a password for <strong>{invite.email}</strong>.
        </p>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="Your name" value={name} onValue={setName} autoComplete="name" required />
        <Field
          label="Password"
          type="password"
          value={password}
          onValue={setPassword}
          autoComplete="new-password"
          hint={PASSWORD_HINT}
          required
        />
        <Button type="submit" variant="primary" busy={busy}>
          Accept and log in
        </Button>
      </form>
    </main>
  );
}

function roleName(role: string): string {
  return ({ owner: 'an owner', bookkeeper: 'a bookkeeper', accountant: 'their accountant' } as Record<string, string>)[role] ?? role;
}
