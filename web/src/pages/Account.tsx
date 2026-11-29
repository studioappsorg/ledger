import { useState } from 'preact/hooks';
import { api, type TwoFactor } from '../api';
import { useSession } from '../session';
import { Button, describe, Field, Loading, Notice, PageHeader, useLoad, useSubmit } from '../ui';
import { HUB } from '../studio';

export function Account() {
  const { session } = useSession();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [done, setDone] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setDone(false);
    await api('/auth/password', 'POST', { current_password: current, new_password: next });
    setCurrent('');
    setNext('');
    setDone(true);
  });

  if (HUB) {
    return (
      <>
        <PageHeader title="Your account" intro={`Signed in as ${session.user.email}.`} />
        <Notice tone="info">Your password and two-factor login are managed in StudioHub.</Notice>
      </>
    );
  }
  return (
    <>
      <PageHeader title="Your account" intro={`Logged in as ${session.user.email}.`} />
      <form class="card form-card" onSubmit={onSubmit}>
        <h2>Change password</h2>
        {error && <Notice tone="error">{error}</Notice>}
        {done && <Notice tone="success">Password changed. You've been logged out on your other devices.</Notice>}
        <Field
          label="Current password"
          type="password"
          value={current}
          onValue={setCurrent}
          autoComplete="current-password"
          required
        />
        <Field
          label="New password"
          type="password"
          value={next}
          onValue={setNext}
          autoComplete="new-password"
          hint="At least 10 characters."
          required
        />
        <div class="actions">
          <Button type="submit" variant="primary" busy={busy}>Change password</Button>
        </div>
      </form>
      <TwoFactorCard />
    </>
  );
}

/** Two-factor login: turn on (proved by entering a code), turn off (needs the password), and
 * stop skipping the code on remembered devices. */
function TwoFactorCard() {
  const { session } = useSession();
  const [result, reload] = useLoad(() => api<TwoFactor>('/auth/two-factor'));
  const [challenge, setChallenge] = useState<{ challenge: string; sent_to: string } | null>(null);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [turningOff, setTurningOff] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = (work: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    work()
      .then(() => { reload(); if (done) setMessage(done); })
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };

  return (
    <section class="card form-card">
      <h2>Two-factor login</h2>
      <p class="muted small">
        After your password, LedgerStudio emails a 6-digit code to {session.user.email}. Someone who learns your
        password still can't get in without your email.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      {message && <Notice tone="success">{message}</Notice>}
      <Loading result={result}>
        {() => {
          const tf = (result as { data: TwoFactor }).data;
          const required = tf.required_by.length > 0;
          if (challenge)
            return (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  run(async () => {
                    await api('/auth/two-factor/confirm', 'POST', { challenge: challenge.challenge, code });
                    setChallenge(null);
                    setCode('');
                  }, "Two-factor login is on. Next time you log in, we'll email you a code.");
                }}
              >
                <p>We've sent a code to {challenge.sent_to}. Enter it to finish turning on two-factor login.</p>
                <label class="field code-input" for="field-enable-code">
                  <span>Code</span>
                  <input id="field-enable-code" value={code} inputMode="numeric" autoComplete="one-time-code" required
                    onInput={(e) => setCode(e.currentTarget.value.replace(/[^0-9]/g, '').slice(0, 6))} />
                </label>
                <div class="actions">
                  <Button type="submit" variant="primary" busy={busy}>Turn on</Button>
                  <Button onClick={() => setChallenge(null)}>Cancel</Button>
                </div>
              </form>
            );
          return (
            <>
              <p class="two-factor__state">
                <span class={`badge ${tf.on || required ? 'badge--sent' : ''}`}>{tf.on || required ? 'On' : 'Off'}</span>
                {required && <span class="muted small">Required by the owner of books you use.</span>}
              </p>
              {!tf.on && !required && (
                tf.can_send ? (
                  <div class="actions">
                    <Button variant="primary" busy={busy} onClick={() => run(async () => setChallenge(await api('/auth/two-factor/start', 'POST')))}>
                      Turn on two-factor login
                    </Button>
                  </div>
                ) : (
                  <Notice>Codes are sent by email, so set up email first (Settings → Email).</Notice>
                )
              )}
              {tf.on && !required && !turningOff && (
                <div class="actions"><Button onClick={() => setTurningOff(true)}>Turn off…</Button></div>
              )}
              {turningOff && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    run(async () => {
                      await api('/auth/two-factor/off', 'POST', { password });
                      setPassword('');
                      setTurningOff(false);
                    }, 'Two-factor login is off.');
                  }}
                >
                  <Field label="Your password" type="password" value={password} onValue={setPassword} autoComplete="current-password" required />
                  <div class="actions">
                    <Button type="submit" variant="danger" busy={busy}>Turn off</Button>
                    <Button onClick={() => setTurningOff(false)}>Cancel</Button>
                  </div>
                </form>
              )}
              {tf.trusted_devices > 0 && (
                <p class="small">
                  {tf.trusted_devices === 1 ? '1 device skips' : `${tf.trusted_devices} devices skip`} the code.{' '}
                  <button type="button" class="link-button" onClick={() => run(() => api('/auth/trusted-devices', 'DELETE'), 'Every device will ask for a code next time.')}>
                    Ask for a code on every device
                  </button>
                </p>
              )}
            </>
          );
        }}
      </Loading>
    </section>
  );
}
