/**
 * The setup questions: who the books are for, where, and whether they charge GST or sales
 * tax. One screen, sensible defaults, and a plain-words note on what each answer means.
 */

import { useEffect, useMemo, useState } from 'preact/hooks';
import { api, type PackSummary } from '../api';
import { openEntity, SampleButton } from '../entities';
import { Brand } from '../nav';
import { useSession } from '../session';
import { formatMoney } from '../org';
import { Button, Checkbox, describe, Field, Notice, Select, useSubmit } from '../ui';
import { HUB } from '../studio';

const BASIS_WORDS: Record<string, string> = {
  cash: 'Cash: report tax when money is received or paid',
  accrual: 'Accrual: report tax when invoices and bills are dated',
  payments: 'Payments: report GST when money is received or paid',
  invoice: 'Invoice: report GST when invoices and bills are dated',
  hybrid: 'Hybrid: sales by invoice, purchases by payment',
};

const PERIOD_WORDS: Record<string, string> = {
  monthly: 'Monthly',
  'two-monthly': 'Every two months',
  quarterly: 'Quarterly',
  'six-monthly': 'Every six months',
  annual: 'Yearly',
};

export function Welcome({ onDone, initialName = '' }: { onDone: () => Promise<void>; initialName?: string }) {
  const { session, signOut } = useSession();
  const others = session.entities.filter((e) => e.id !== session.entity_id);
  const [packs, setPacks] = useState<PackSummary[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [name, setName] = useState(initialName);
  const [entityType, setEntityType] = useState<'business' | 'club'>('business');
  const [country, setCountry] = useState('AU');
  const [registered, setRegistered] = useState(false);
  const [basis, setBasis] = useState('');
  const [period, setPeriod] = useState('');
  const [region, setRegion] = useState('');
  // Another country: what a pack would otherwise supply.
  const [countryName, setCountryName] = useState('');
  const [currency, setCurrency] = useState('');
  const [taxName, setTaxName] = useState('VAT');
  const [taxRate, setTaxRate] = useState('');
  const [yearEndMonth, setYearEndMonth] = useState('12');

  useEffect(() => {
    api<{ data: PackSummary[] }>('/packs')
      .then((result) => setPacks(result.data))
      .catch((e: unknown) => setLoadError(describe(e)));
  }, []);

  const pack = useMemo(() => packs?.find((p) => p.country === country) ?? null, [packs, country]);
  useEffect(() => {
    if (!pack) return;
    setBasis(pack.tax.bases[0] ?? '');
    setPeriod(pack.tax.default_period);
  }, [pack]);

  const { busy, error, onSubmit } = useSubmit(async () => {
    await api('/setup', 'POST', {
      name,
      entity_type: entityType,
      country,
      tax_registered: registered,
      tax_basis: registered ? basis : undefined,
      tax_period: registered ? period : undefined,
      region: pack?.regions.length ? region : undefined,
      ...(pack?.custom
        ? {
            country_name: countryName.trim() || undefined,
            currency: currency.trim().toUpperCase(),
            tax_name: registered ? taxName.trim() : undefined,
            tax_rate: registered ? taxRate.trim() : undefined,
            year_end: { month: Number(yearEndMonth), day: lastDay(Number(yearEndMonth)) },
          }
        : {}),
    });
    await onDone();
  });

  const packTax = pack?.custom ? taxName || 'tax' : pack?.tax.name ?? 'GST';
  const threshold =
    (entityType === 'club' ? pack?.tax.not_for_profit_threshold : undefined) ?? pack?.tax.registration_threshold;

  return (
    <main class="auth">
      <form class="card auth__card welcome" onSubmit={onSubmit}>
        <Brand />
        <h1>About your books</h1>
        {others.length > 0 && (
          <p class="muted small">
            You're setting up new books. To go back instead, open{' '}
            {others.map((other, i) => (
              <span key={other.id}>
                {i > 0 && ', '}
                <button type="button" class="link-button" onClick={() => void openEntity(other.id)}>{other.name}</button>
              </span>
            ))}
            . Books that aren't set up can be deleted in Settings.
          </p>
        )}
        <p class="muted">A few questions to set things up. You can change most of them later in Settings.</p>
        {session.entities.length === 1 && (  // a new install: offer a look around first
          <div class="welcome__sample">
            <p class="small">
              <strong>Just looking?</strong> Try a sample company first: six months of a small plumbing business in every
              part of the app. Your own books stay here, waiting for these questions.
            </p>
            <SampleButton initialCountry={country} />
          </div>
        )}
        {loadError && <Notice tone="error">{loadError}</Notice>}
        {error && <Notice tone="error">{error}</Notice>}

        <Field
          label={entityType === 'club' ? "Your club's name" : 'Your business name'}
          value={name}
          onValue={setName}
          required
        />

        <fieldset class="choice">
          <legend>These books are for</legend>
          <label class="check">
            <input type="radio" name="entity" checked={entityType === 'business'} onChange={() => setEntityType('business')} />
            <span>A business<small class="muted">A sole trader, startup, side business or company</small></span>
          </label>
          <label class="check">
            <input type="radio" name="entity" checked={entityType === 'club'} onChange={() => setEntityType('club')} />
            <span>A club or community group<small class="muted">Uses "income" and "expenditure" wording, with membership and donation accounts</small></span>
          </label>
        </fieldset>

        <Select
          label="Country"
          value={country}
          onValue={(value) => {
            setCountry(value);
            setRegion('');
          }}
          options={[...(packs ?? [])]
            .sort((a, b) => Number(a.custom) - Number(b.custom) || a.name.localeCompare(b.name))
            .map((p) => [p.country, p.name])}
          hint={pack && !pack.custom ? `Amounts in ${pack.currency}. Year ends ${monthDay(pack.year_end)}.` : undefined}
        />

        {pack && pack.regions.length > 0 && (
          <Select
            label={pack.region_label ?? 'Region'}
            value={region}
            onValue={setRegion}
            options={[['', 'Choose…'] as [string, string], ...pack.regions.map((r) => [r.code, r.name] as [string, string])]}
            hint="Sets the tax most of your sales and purchases use. You can choose another on any line."
          />
        )}

        {pack?.custom && (
          <div class="form-grid">
            <Field label="Country name" value={countryName} onValue={setCountryName} hint="For your records" />
            <Field label="Currency" value={currency} onValue={setCurrency} required hint="The three-letter code, e.g. EUR, INR, ZAR" />
            <Select
              label="Financial year ends"
              value={yearEndMonth}
              onValue={setYearEndMonth}
              options={MONTHS.map((m, i) => [String(i + 1), `${lastDay(i + 1)} ${m}`] as [string, string])}
            />
          </div>
        )}

        <Checkbox
          label={pack?.tax.registered_label ?? `We're registered for ${packTax}`}
          checked={registered}
          onChecked={setRegistered}
          hint={
            pack?.tax.registered_hint
              ? pack.tax.registered_hint
              : threshold
                ? `Registration is required once turnover reaches ${formatMoney(threshold, pack?.currency ?? 'AUD').replace(/\.00$/, '')} a year. Below that it's optional.`
                : undefined
          }
        />

        {registered && pack?.custom && (
          <div class="form-grid">
            <Field label="What it's called" value={taxName} onValue={setTaxName} required hint="e.g. VAT, GST, sales tax" />
            <Field label="Standard rate (%)" value={taxRate} onValue={setTaxRate} required hint="e.g. 16 or 7.5" />
          </div>
        )}

        {registered && pack && (
          <div class="form-grid">
            <Select
              label="Accounting basis"
              value={basis}
              onValue={setBasis}
              options={pack.tax.bases.map((b) => [b, BASIS_WORDS[b] ?? b])}
            />
            <Select
              label="How often you file"
              value={period}
              onValue={setPeriod}
              options={pack.tax.periods.map((p) => [p, PERIOD_WORDS[p] ?? p])}
            />
          </div>
        )}

        <Button type="submit" variant="primary" busy={busy} disabled={!packs || (!!pack?.regions.length && !region)}>
          Set up my books
        </Button>
        {!HUB && (
          <p class="small muted">
            Not now? <button type="button" class="link-button" onClick={() => void signOut()}>Log out</button> and
            these questions will be here next time.
          </p>
        )}
      </form>
    </main>
  );
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

/** The last day of a month. February is 29, which LedgerStudio reads as "the end of February". */
function lastDay(month: number): number {
  return new Date(Date.UTC(2000, month, 0)).getUTCDate();
}

function monthDay(end: { month: number; day: number }): string {
  const date = new Date(Date.UTC(2001, end.month - 1, end.day));
  return new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'long', timeZone: 'UTC' }).format(date);
}
