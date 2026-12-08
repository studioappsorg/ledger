/** Settings: the organisation, tax, the lock date, and links to accounts and logins. */

import { Tabs, type Tab } from '@studioapps/ui';
import type { JSX } from 'preact';
import { useState } from 'preact/hooks';
import { EntitiesCard } from '../entities';
import { AccountCard, InstallAccounts } from '../account';
import { api, type BackupStatus, type EmailSettings, type PackSummary, type TaxComponent } from '../api';
import { formatDay, useLabels, useOrg } from '../org';
import { Link, usePath } from '../router';
import { useSession } from '../session';
import { Button, Checkbox, Field, Loading, Notice, PageHeader, Select, TextArea, useLoad, useSubmit } from '../ui';
import { BASE, HUB } from '../studio';
import { Accounts } from './Accounts';
import { Designs } from './Designs';
import { Opening } from './Opening';
import { Users } from './Users';
import { SETTINGS_REASON } from '../nav';

const PERIOD_WORDS: Record<string, string> = {
  monthly: 'Monthly',
  'two-monthly': 'Every two months',
  quarterly: 'Quarterly',
  'six-monthly': 'Every six months',
  annual: 'Yearly',
};

interface HubView {
  hub: boolean;
  mail_through_hub?: boolean;
  business_name?: string;
  change_url?: string;
}

/** These were open to everyone who keeps the books before Settings had tabs, and still are. */
const OPEN_TO_ALL: Record<string, () => JSX.Element> = {
  '/settings/accounts': () => <Accounts />,
  '/settings/users': () => <Users />,
  '/settings/designs': () => <Designs />,
  '/settings/opening-balances': () => <Opening />,
};

export function SettingsPage() {
  const { session } = useSession();
  const path = usePath();
  if (session.user.role !== 'owner') {
    const open = OPEN_TO_ALL[path];
    if (open) return open();
    // The rest is owner-only (StudioHub design §3.5); the server checks too.
    return (
      <>
        <PageHeader title="Settings" />
        <div class="gate" role="status"><span aria-hidden="true">🔒</span> {SETTINGS_REASON}</div>
      </>
    );
  }
  return <OwnerSettings path={path} />;
}

function OwnerSettings({ path }: { path: string }) {
  const { org } = useOrg();
  const { session } = useSession();
  const words = useLabels();
  const [hub] = useLoad(() => api<HubView>('/organisation/studiohub'));
  const shared = hub.state === 'ready' && hub.data.hub ? hub.data : null;
  const tabs: Tab[] = [
    ['/settings', 'Business', () => (
      <>
        <OrganisationCard />
        {shared && (
          <p class="muted small settings-note">
            <span class="locked__hub" aria-hidden="true">◆</span> New sets of books start with your business's details
            from StudioHub. <a href={shared.change_url} target="_top">Change in StudioHub</a>
          </p>
        )}
      </>
    )],
    ['/settings/tax', words.tax, () => <><TaxCard />{org.features.tax_rates && org.tax.registered && <SalesTaxRates />}</>],
    ['/settings/invoices', 'Invoices', () => <DocumentsCard />],
    ['/settings/designs', 'Designs', () => <Designs />],
    ['/settings/email', 'Email', () => (hub.state === 'loading' ? null : shared?.mail_through_hub ? (
      <section class="card">
        <h2 class="card__title">Email</h2>
        <p>Quotes, invoices, statements and reminders are emailed through StudioHub, with your business's sending settings.</p>
        <p class="locked__why"><span class="locked__hub" aria-hidden="true">◆</span> Set in StudioHub.{' '}
          <a href={`${shared.change_url}/sending`} target="_top">Change in StudioHub</a></p>
      </section>
    ) : <EmailCard />)],
    ['/settings/accounts', 'Accounts', () => <Accounts />],
    // Behind StudioHub, people are looked after in the hub.
    ...(HUB ? [] : [['/settings/users', 'Logins', () => <Users />] as Tab]),
    ['/settings/opening-balances', 'Starting balances', () => <Opening />],
    ['/settings/lock', 'Lock', () => <LockCard />],
    ['/settings/backups', 'Backups', () => <BackupsCard owner />],
    ['/settings/books', 'Books', () => <EntitiesCard />],
    ['/settings/account', 'Account', () => <AccountCard />],
    ...(session.is_admin ? [['/settings/server', 'Server', () => <><InstallAccounts /><InstallCards /></>] as Tab] : []),
  ];
  return (
    <>
      <PageHeader title="Settings" />
      <Tabs label="Settings" tabs={tabs} address={path} />
    </>
  );
}

function OrganisationCard() {
  const { org, refresh } = useOrg();
  const [name, setName] = useState(org.name);
  const [saved, setSaved] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(false);
    await api('/organisation', 'PATCH', { name });
    await refresh();
    setSaved(true);
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>{org.entity_type === 'club' ? 'Your club' : 'Your business'}</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Saved.</Notice>}
      <Field label="Name" value={name} onValue={setName} required />
      <dl class="facts">
        <div><dt>Country</dt><dd>{org.labels.country}{org.labels.region ? ` (${org.labels.region})` : ''}</dd></div>
        <div><dt>Currency</dt><dd>{org.currency}</dd></div>
        <div><dt>Year ends</dt><dd>{org.year_end.day}/{org.year_end.month}</dd></div>
      </dl>
      <div class="actions"><Button type="submit" variant="primary" busy={busy}>Save</Button></div>
    </form>
  );
}

function TaxCard() {
  const { org, refresh } = useOrg();
  const words = useLabels();
  const [pack] = useLoad(() => api<PackSummary>(`/packs/${org.country}`), [org.country]);
  const [registered, setRegistered] = useState(org.tax.registered);
  const [basis, setBasis] = useState(org.tax.basis);
  const [period, setPeriod] = useState(org.tax.period);
  const [saved, setSaved] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(false);
    await api('/organisation', 'PATCH', { tax_registered: registered, tax_basis: basis, tax_period: period });
    await refresh();
    setSaved(true);
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>{words.tax}</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Saved.</Notice>}
      <Checkbox label={org.labels.registered} checked={registered} onChecked={setRegistered} />
      <Loading result={pack}>
        {() => {
          const p = (pack as { data: PackSummary }).data;
          return registered ? (
            <div class="form-grid">
              <Select label="Accounting basis" value={basis} onValue={setBasis} options={p.tax.bases.map((b) => [b, b[0]!.toUpperCase() + b.slice(1)])} />
              <Select label="How often you file" value={period} onValue={setPeriod} options={p.tax.periods.map((x) => [x, PERIOD_WORDS[x] ?? x])} />
            </div>
          ) : null;
        }}
      </Loading>
      <div class="actions"><Button type="submit" variant="primary" busy={busy}>Save</Button></div>
    </form>
  );
}

function SalesTaxRates() {
  const { org } = useOrg();
  const words = useLabels();
  const [result, reload] = useLoad(() => api<{ data: TaxComponent[] }>('/tax/components').then((r) => r.data.filter((c) => c.user_rates)));
  const [from, setFrom] = useState(`${new Date().getFullYear()}-01-01`);
  const [rates, setRates] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(false);
    for (const [code, rate] of Object.entries(rates)) {
      if (rate !== '') await api(`/tax/components/${code}/rates/${from}`, 'PUT', { rate });
    }
    setRates({});
    reload();
    setSaved(true);
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>{org.country === 'US' ? 'Sales tax rates' : `${words.tax} rate`}</h2>
      <p class="muted small">
        {org.country === 'US'
          ? "Your location's rates, from your state's website. Leave a level at 0 if it doesn't apply."
          : `The standard ${words.tax} rate. A new rate applies from the date you give, so earlier records keep the old one.`}
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Saved.</Notice>}
      <Loading result={result}>
        {() => (
          <div class="form-grid">
            {(result as { data: TaxComponent[] }).data.map((c) => {
              const current = c.rates[c.rates.length - 1];
              return (
                <Field
                  key={c.code}
                  label={`${c.name} (%)`}
                  value={rates[c.code] ?? ''}
                  placeholder={current ? `${current.rate} since ${formatDay(current.from)}` : '0'}
                  onValue={(value) => setRates((r) => ({ ...r, [c.code]: value }))}
                />
              );
            })}
          </div>
        )}
      </Loading>
      <Field label="New rates apply from" type={'date' as 'text'} value={from} onValue={setFrom} />
      <div class="actions"><Button type="submit" variant="primary" busy={busy}>Save rates</Button></div>
    </form>
  );
}

function LockCard() {
  const { org, refresh } = useOrg();
  const [date, setDate] = useState(org.locked_through ?? '');
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api('/organisation/lock', 'PUT', { locked_through: date || null });
    await refresh();
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>Lock the books</h2>
      <p class="muted small">
        Nothing can be recorded on or before the lock date. Lock a period once its {useLabels().tax} return is filed or
        the year is closed, so the figures you reported can't change by accident.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      {org.locked_through && <Notice>Locked up to and including {formatDay(org.locked_through)}.</Notice>}
      <Field label="Lock up to and including" type={'date' as 'text'} value={date} onValue={setDate} />
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy} disabled={!date && !org.locked_through}>
          {date || !org.locked_through ? 'Set lock date' : 'Remove lock'}
        </Button>
      </div>
    </form>
  );
}

function BackupsCard({ owner }: { owner: boolean }) {
  const [result] = useLoad(() => api<BackupStatus>('/backups/status'));
  return (
    <section class="card form-card">
      <h2>Backups</h2>
      <Loading result={result}>
        {() => {
          const status = (result as { data: BackupStatus }).data;
          return (
            <>
              <p class="small">
                {status.last_backup
                  ? `Last backup: ${formatWhen(status.last_backup.at)} (${status.last_backup.file}).`
                  : 'No backup has been made on this server yet.'}
              </p>
              {status.last_check && (
                <Notice tone={status.last_check.ok ? 'success' : 'error'}>
                  {status.last_check.ok
                    ? `Last check ${formatWhen(status.last_check.at)}: every entry balances.`
                    : `Last check ${formatWhen(status.last_check.at)} found problems: ${status.last_check.problems.join('; ')}`}
                </Notice>
              )}
            </>
          );
        }}
      </Loading>
      <p class="muted small">
        A server set up with the installer backs up every night and keeps two weeks. Keep a copy off the server too.
      </p>
      {owner && (
        <div class="actions">
          <a class="btn" href={`${BASE}/api/v1/backups/download`} download>Download a backup now</a>
        </div>
      )}
    </section>
  );
}

function formatWhen(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

function DocumentsCard() {
  const { org, refresh } = useOrg();
  const [values, setValues] = useState({
    business_number: org.business_number,
    address: org.address,
    email: org.email,
    phone: org.phone,
    payment_terms_days: String(org.payment_terms_days),
    quote_valid_days: String(org.quote_valid_days),
    payment_details: org.payment_details,
  });
  const set = (patch: Partial<typeof values>) => setValues((v) => ({ ...v, ...patch }));
  const [saved, setSaved] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(false);
    await api('/organisation', 'PATCH', {
      ...values,
      payment_terms_days: Number(values.payment_terms_days),
      quote_valid_days: Number(values.quote_valid_days),
    });
    await refresh();
    setSaved(true);
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>Quotes and invoices</h2>
      <p class="muted small">Printed on every quote, invoice and credit note.</p>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Saved.</Notice>}
      <div class="form-grid">
        <Field label={org.labels.number} value={values.business_number} onValue={(business_number) => set({ business_number })} />
        <Field label="Email" type="email" value={values.email} onValue={(email) => set({ email })} hint="Replies to emailed invoices go here." />
        <Field label="Phone" value={values.phone} onValue={(phone) => set({ phone })} />
        <Field label="Payment terms (days)" type="number" value={values.payment_terms_days} onValue={(payment_terms_days) => set({ payment_terms_days })} />
        <Field label="Quotes valid for (days)" type="number" value={values.quote_valid_days} onValue={(quote_valid_days) => set({ quote_valid_days })} />
      </div>
      <div class="form-grid">
      <TextArea label="Address" rows={3} value={values.address} onValue={(address) => set({ address })} />
      <TextArea label="How to pay" rows={3} value={values.payment_details} onValue={(payment_details) => set({ payment_details })} hint="Your bank details, printed on invoices." />
      </div>
      <div class="actions"><Button type="submit" variant="primary" busy={busy}>Save</Button></div>
    </form>
  );
}

const BOOKS_EMAIL = {
  key: 'email',
  path: '/settings/email',
  title: 'Email',
  intro: "Quotes and invoices are emailed through your own email server (SMTP). Your email provider's help pages list these settings.",
};

const INSTALL_EMAIL = {
  key: 'install-email',
  path: '/admin/email',
  title: 'Install email',
  intro:
    'Sends sign-up confirmations, password resets, invitations and two-factor codes for everyone on this install. Each set of books still sends its own invoices with its own settings above.',
};

function EmailCard({ where = BOOKS_EMAIL, onSaved }: { where?: typeof BOOKS_EMAIL; onSaved?: () => void }) {
  const [result, reload] = useLoad(() => api<EmailSettings>(where.path));
  return (
    <Loading result={result}>
      {() => (
        <EmailForm
          where={where}
          current={(result as { data: EmailSettings }).data}
          onSaved={() => { reload(); onSaved?.(); }}
        />
      )}
    </Loading>
  );
}

function EmailForm({ where, current, onSaved }: { where: typeof BOOKS_EMAIL; current: EmailSettings; onSaved: () => void }) {
  const [host, setHost] = useState(current.host);
  const [port, setPort] = useState(String(current.port));
  const [security, setSecurity] = useState(current.security);
  const [username, setUsername] = useState(current.username);
  const [password, setPassword] = useState('');
  const [fromEmail, setFromEmail] = useState(current.from_email);
  const [fromName, setFromName] = useState(current.from_name);
  const [testTo, setTestTo] = useState('');
  const [message, setMessage] = useState<{ tone: 'success' | 'error'; text: string } | null>(null);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setMessage(null);
    await api(where.path, 'PUT', {
      host, port: Number(port), security, username, password: password || undefined,
      from_email: fromEmail || undefined, from_name: fromName,
    });
    setPassword('');
    onSaved();
    setMessage({ tone: 'success', text: 'Saved.' });
  });
  const test = () => {
    setMessage(null);
    api(`${where.path}/test`, 'POST', { to: testTo || fromEmail })
      .then(() => setMessage({ tone: 'success', text: `Test email sent to ${testTo || fromEmail}.` }))
      .catch((e: unknown) => setMessage({ tone: 'error', text: e instanceof Error ? e.message : String(e) }));
  };
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>{where.title}</h2>
      <p class="muted small">{where.intro}</p>
      {error && <Notice tone="error">{error}</Notice>}
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <div class="form-grid">
        <Field id={`${where.key}-host`} label="Server" value={host} onValue={setHost} placeholder="smtp.example.com" />
        <Field id={`${where.key}-port`} label="Port" type="number" value={port} onValue={setPort} />
        <Select id={`${where.key}-security`} label="Security" value={security} onValue={(v) => setSecurity(v as EmailSettings['security'])} options={[['starttls', 'STARTTLS (port 587)'], ['tls', 'TLS (port 465)'], ['none', 'None']]} />
        <Field id={`${where.key}-username`} label="Username" value={username} onValue={setUsername} />
        <Field id={`${where.key}-password`} label="Password" type="password" value={password} onValue={setPassword} placeholder={current.password_set ? 'Saved — leave blank to keep' : ''} />
        <Field id={`${where.key}-from-email`} label="Send from (email)" type="email" value={fromEmail} onValue={setFromEmail} />
        <Field id={`${where.key}-from-name`} label="Send from (name)" value={fromName} onValue={setFromName} />
      </div>
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy}>Save</Button>
        {current.configured && (
          <>
            <input class="inline-input" type="email" aria-label="Send a test to" placeholder="Send a test to…" value={testTo} onInput={(e) => setTestTo(e.currentTarget.value)} />
            <Button onClick={test}>Send test</Button>
          </>
        )}
      </div>
    </form>
  );
}

/** Administrator only: the install's own email, who can sign up, and invitations to start an account. */
function InstallCards() {
  const [status, reload] = useLoad(() => api<{ mode: SignupMode; email_ready: boolean }>('/admin/signup'));
  return (
    <>
      <EmailCard where={INSTALL_EMAIL} onSaved={reload} />
      <Loading result={status}>
        {() => {
          const now = (status as { data: { mode: SignupMode; email_ready: boolean } }).data;
          return (
            <>
              <SignupCard mode={now.mode} emailReady={now.email_ready} onSaved={reload} />
              {now.email_ready && <InviteAccountCard />}
            </>
          );
        }}
      </Loading>
    </>
  );
}

type SignupMode = 'closed' | 'invite' | 'open';

const SIGNUP_WORDS: Record<SignupMode, string> = {
  closed: 'Closed: only the logins you add',
  invite: 'By invitation: people you invite can start an account of their own',
  open: 'Open: anyone can sign up from the login page, after confirming their email',
};

function SignupCard({ mode, emailReady, onSaved }: { mode: SignupMode; emailReady: boolean; onSaved: () => void }) {
  const [chosen, setChosen] = useState<SignupMode>(mode);
  const [saved, setSaved] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(false);
    await api('/admin/signup', 'PUT', { mode: chosen });
    setSaved(true);
    onSaved();
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>Sign-up</h2>
      <p class="muted small">
        Who can make a new account on this install. Each account keeps its own books in its own folder, out of sight
        of the others.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Saved.</Notice>}
      {!emailReady && <Notice>Set up the install email above first: sign-up needs it to confirm addresses.</Notice>}
      <Select
        id="signup-mode"
        label="Sign-up"
        value={chosen}
        onValue={(v) => setChosen(v as SignupMode)}
        options={(Object.keys(SIGNUP_WORDS) as SignupMode[]).map((m) => [m, SIGNUP_WORDS[m]])}
      />
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy} disabled={!emailReady && chosen !== 'closed'}>
          Save
        </Button>
      </div>
    </form>
  );
}

function InviteAccountCard() {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [sent, setSent] = useState<string | null>(null);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSent(null);
    await api('/admin/invitations', 'POST', { name, email });
    setSent(email);
    setName('');
    setEmail('');
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>Invite someone to start an account</h2>
      <p class="muted small">
        They get their own account and books, separate from yours. To have someone help with these books instead, add
        them under <Link href="/settings/users">Logins</Link>.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      {sent && <Notice tone="success">Invitation sent to {sent}. The link works for 7 days.</Notice>}
      <div class="form-grid">
        <Field id="invite-account-name" label="Name" value={name} onValue={setName} />
        <Field id="invite-account-email" label="Email" type="email" value={email} onValue={setEmail} required />
      </div>
      <div class="actions"><Button type="submit" variant="primary" busy={busy}>Send invitation</Button></div>
    </form>
  );
}
