import { useEffect, useState } from 'preact/hooks';
import { api, type AuthStatus, type CodeNeeded, type Session } from '../api';
import { Brand } from '../nav';
import { navigate } from '../router';
import { Button, Checkbox, describe, Field, Notice, useSubmit } from '../ui';

export function Login({ onDone, status }: { onDone: (session: Session) => void; status: AuthStatus | null }) {
  // After logging out there's no fresh status, so ask again for the sign-up and reset links.
  const [known, setKnown] = useState<AuthStatus | null>(status);
  useEffect(() => {
    if (!known) api<AuthStatus>('/auth/status').then(setKnown).catch(() => undefined);
  }, [known]);
  const go = (to: string) => (e: Event) => {
    e.preventDefault();
    navigate(to);
  };
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [waiting, setWaiting] = useState<CodeNeeded['two_factor'] | null>(null);
  const { busy, error, onSubmit } = useSubmit(async () => {
    const result = await api<Session | CodeNeeded>('/auth/login', 'POST', { email, password });
    if ('two_factor' in result) setWaiting(result.two_factor);
    else onDone(result);
  });

  if (waiting) return <CodeStep waiting={waiting} onDone={onDone} onBack={() => setWaiting(null)} />;
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={onSubmit}>
        <Brand />
        <h1>Log in</h1>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="Email" type="email" value={email} onValue={setEmail} autoComplete="username" required />
        <Field
          label="Password"
          type="password"
          value={password}
          onValue={setPassword}
          autoComplete="current-password"
          required
        />
        <Button type="submit" variant="primary" busy={busy}>
          Log in
        </Button>
        {(known?.can_reset_password || known?.signup === 'open') && (
          <p class="small auth__links">
            {known.can_reset_password ? <a href="/forgot" onClick={go('/forgot')}>Forgot password?</a> : <span />}
            {known.signup === 'open' && <a href="/signup" onClick={go('/signup')}>Create an account</a>}
          </p>
        )}
        {!known?.can_reset_password && (
          <p class="muted small">
            Locked out? Someone with access to the server can run <code>ledgerstudio reset-password --email you@…</code>
          </p>
        )}
      </form>
    </main>
  );
}

/** The second step: the 6-digit code from the email. */
function CodeStep({ waiting, onDone, onBack }: {
  waiting: CodeNeeded['two_factor'];
  onDone: (session: Session) => void;
  onBack: () => void;
}) {
  const [code, setCode] = useState('');
  const [remember, setRemember] = useState(false);
  const [sent, setSent] = useState<string | null>(null);
  const [resendError, setResendError] = useState<string | null>(null);
  const { busy, error, onSubmit } = useSubmit(async () => {
    onDone(await api<Session>('/auth/login/code', 'POST', { challenge: waiting.challenge, code, remember }));
  });
  const resend = () => {
    setSent(null);
    setResendError(null);
    api('/auth/login/resend', 'POST', { challenge: waiting.challenge })
      .then(() => setSent('A new code is on its way. The earlier one no longer works.'))
      .catch((e: unknown) => setResendError(describe(e)));
  };

  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={onSubmit}>
        <Brand />
        <h1>Check your email</h1>
        <p class="muted">We've sent a 6-digit code to {waiting.sent_to}. It works for 10 minutes.</p>
        {error && <Notice tone="error">{error}</Notice>}
        {sent && <Notice tone="success">{sent}</Notice>}
        {resendError && <Notice tone="error">{resendError}</Notice>}
        <label class="field code-input" for="field-code">
          <span>Code</span>
          <input
            id="field-code"
            value={code}
            onInput={(e) => setCode(e.currentTarget.value.replace(/[^0-9]/g, '').slice(0, 6))}
            inputMode="numeric"
            autoComplete="one-time-code"
            autoFocus
            required
          />
        </label>
        <Checkbox label="Don't ask again on this device for 30 days" checked={remember} onChecked={setRemember} />
        <Button type="submit" variant="primary" busy={busy}>
          Log in
        </Button>
        <p class="small auth__links">
          <button type="button" class="link-button" onClick={resend}>Send another code</button>
          <button type="button" class="link-button" onClick={onBack}>Back</button>
        </p>
        <p class="muted small">
          No email? Check your spam folder. Someone with access to the server can turn two-factor login off for
          you with <code>ledgerstudio two-factor-off you@…</code>
        </p>
      </form>
    </main>
  );
}
