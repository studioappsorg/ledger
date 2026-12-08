/**
 * Bank: import a statement, then go down the lines. Each is matched to something already
 * recorded, turned into money in or out, used to pay an invoice or bill, or ignored. When
 * nothing is left, the books agree with the bank.
 */

import { Pages } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, uploadForm, type Account, type BankAccountStatus, type BankLine, type BankRule, type TaxCode } from '../api';
import { accountLabel, TYPE_WORDS } from '../data';
import { formatDay, useLabels, useMoney, useOrg } from '../org';
import { Link, navigate, usePath } from '../router';
import { TabPage } from '../tabs';
import { Button, describe, EmptyState, Field, formatDate, Loading, Notice, PageHeader, Select, useLoad } from '../ui';

export function Bank() {
  const money = useMoney();
  const path = usePath();
  const [accounts, reloadAccounts] = useLoad(() => api<{ data: BankAccountStatus[] }>('/bank-accounts').then((r) => r.data));
  const [selected, setSelected] = useState('');
  const [notice, setNotice] = useState<string | null>(null);

  return (
    <>
      <PageHeader title="Bank" intro="Bring in a statement from your bank, then match each line to your records." />
      <Loading result={accounts}>
        {() => {
          const list = (accounts as { data: BankAccountStatus[] }).data;
          const current = list.find((a) => a.account.id === selected) ?? list[0];
          if (!current) return <EmptyState title="No bank accounts"><p class="muted">Mark an account as a bank account in Settings → Accounts.</p></EmptyState>;
          const choose = list.length > 1 && (
            <div class="bank-choose" role="group" aria-label="Which account">
              {list.map((a) => (
                <button type="button" key={a.account.id} class={`bank-choose__one${current === a ? ' is-active' : ''}`} aria-pressed={current === a} onClick={() => setSelected(a.account.id)}>
                  <strong>{a.account.name}</strong> {money(a.balance)}
                  <small class={a.unmatched ? 'warn' : 'muted'}>{a.unmatched ? `${a.unmatched} to match` : a.matched ? 'All matched' : 'Nothing imported'}</small>
                </button>
              ))}
            </div>
          );
          return (
            <TabPage label="Bank" current={['/bank/import', '/bank/rules'].includes(path) ? path : '/bank'}
                     tabs={[['/bank', current.unmatched ? `To match (${current.unmatched})` : 'To match'], ['/bank/import', 'Bring in a statement'], ['/bank/rules', 'Rules']]}>
              {path === '/bank/rules' ? <Rules /> : path === '/bank/import' ? (
                <>
                  {choose}
                  <Import key={current.account.id} account={current} onDone={(message) => { setNotice(message); reloadAccounts(); navigate('/bank'); }} />
                </>
              ) : (
                <>
                  {choose}
                  {notice && <Notice tone="success">{notice}</Notice>}
                  <AccountLines key={current.account.id} status={current} onChange={reloadAccounts} onNotice={setNotice} />
                </>
              )}
            </TabPage>
          );
        }}
      </Loading>
    </>
  );
}

function AccountLines({ status, onChange, onNotice }: { status: BankAccountStatus; onChange: () => void; onNotice: (message: string) => void }) {
  const [lines, reload] = useLoad(() => api<{ data: BankLine[] }>(`/bank-lines?bank_account=${status.account.id}`).then((r) => r.data), [status.account.id]);
  const [lookups] = useLoad(async () => {
    const [accounts, codes] = await Promise.all([
      api<{ data: Account[] }>('/accounts').then((r) => r.data),
      api<{ data: TaxCode[] }>('/tax/codes').then((r) => r.data),
    ]);
    return { accounts, codes };
  });
  const [error, setError] = useState<string | null>(null);
  const refresh = () => { reload(); onChange(); };
  const act = (work: Promise<unknown>, message?: string) => {
    setError(null);
    work.then(() => { refresh(); if (message) onNotice(message); }).catch((e: unknown) => setError(describe(e)));
  };

  return (
    <>
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={lines}>
        {() => {
          const data = (lines as { data: BankLine[] }).data;
          if (!data.length) {
            return (
              <EmptyState title="Nothing to match">
                <p class="muted">{status.matched ? 'Every line is matched. Your books agree with your bank.' : 'Bring in a statement to start.'}</p>
                <p><Link href="/bank/import" class="btn btn--primary">Bring in a statement</Link></p>
              </EmptyState>
            );
          }
          return (
            <div class="bank-lines">
              <Pages items={data} row={96} head={40}>
                {(shown) => (
                  <div class="bank-lines">
                    {shown.map((line) => (
                      <LineCard key={line.id} line={line} lookups={lookups.state === 'ready' ? lookups.data : null} act={act} />
                    ))}
                  </div>
                )}
              </Pages>
              <div class="actions">
                <Button onClick={() => act(api<{ created: number }>(`/bank-accounts/${status.account.id}/apply-rules`, 'POST').then((r) => onNotice(`${r.created} recorded by rules.`)))}>
                  Apply rules
                </Button>
              </div>
            </div>
          );
        }}
      </Loading>
    </>
  );
}

function LineCard({ line, lookups, act }: {
  line: BankLine;
  lookups: { accounts: Account[]; codes: TaxCode[] } | null;
  act: (work: Promise<unknown>, message?: string) => void;
}) {
  const money = useMoney();
  const { org } = useOrg();
  const words = useLabels();
  const [recording, setRecording] = useState(false);
  const [account, setAccount] = useState('');
  const [taxCode, setTaxCode] = useState('');
  const [remember, setRemember] = useState(false);
  const incoming = !line.amount.startsWith('-');

  const record = (event: Event) => {
    event.preventDefault();
    const chosen = lookups?.accounts.find((a) => a.id === account);
    const work = api(`/bank-lines/${line.id}/create`, 'POST', { account, tax_code: org.tax.registered ? taxCode || chosen?.tax_code || undefined : undefined }).then(() =>
      remember
        ? api('/bank-rules', 'POST', { contains: line.description.slice(0, 40), direction: incoming ? 'in' : 'out', account, tax_code: taxCode || undefined })
        : undefined,
    );
    act(work, 'Recorded.');
  };

  return (
    <div class="card bank-line" data-opened={recording || undefined}>
      <div class="bank-line__head">
        <span class="muted">{formatDay(line.date)}</span>
        <strong class="bank-line__desc">{line.description}</strong>
        <strong class={`num ${incoming ? 'amount-in' : ''}`}>{money(line.amount)}</strong>
      </div>
      <div class="bank-line__actions">
        {line.suggestions?.map((s, i) => {
          if (s.action === 'match') return <Button key={i} variant={i === 0 ? 'primary' : 'plain'} onClick={() => act(api(`/bank-lines/${line.id}/match`, 'POST', { type: s.type, id: s.id }), 'Matched.')}>Match: {s.label} ({formatDay(s.date)})</Button>;
          if (s.action === 'pay') return <Button key={i} variant={i === 0 ? 'primary' : 'plain'} onClick={() => act(api(`/bank-lines/${line.id}/pay`, 'POST', { document_id: s.document_id }), 'Payment recorded.')}>Pay {s.label}</Button>;
          return <Button key={i} variant={i === 0 ? 'primary' : 'plain'} onClick={() => act(api(`/bank-lines/${line.id}/create`, 'POST', { account: s.account, tax_code: s.tax_code ?? undefined, contact_id: s.contact_id ?? undefined }), 'Recorded.')}>Record to {s.label}</Button>;
        })}
        {!recording && <Button onClick={() => setRecording(true)}>Record as {incoming ? words.moneyInOne : words.moneyOutOne}…</Button>}
        <Button onClick={() => act(api(`/bank-lines/${line.id}/ignore`, 'POST'), 'Ignored.')}>Ignore</Button>
      </div>
      {recording && lookups && (
        <form class="bank-line__form" onSubmit={record}>
          <select aria-label="Account" required value={account} onChange={(e) => { setAccount(e.currentTarget.value); setTaxCode(lookups.accounts.find((a) => a.id === e.currentTarget.value)?.tax_code ?? ''); }}>
            <option value="">Account…</option>
            {(incoming ? ['income', 'equity', 'liability', 'asset', 'expense'] as const : ['expense', 'asset', 'liability', 'equity', 'income'] as const).map((type) => (
              <optgroup key={type} label={TYPE_WORDS[type]}>
                {lookups.accounts.filter((a) => a.type === type && !a.bank).map((a) => <option key={a.id} value={a.id}>{accountLabel(a)}</option>)}
              </optgroup>
            ))}
          </select>
          {org.tax.registered && (
            <select aria-label={words.tax} value={taxCode} onChange={(e) => setTaxCode(e.currentTarget.value)}>
              <option value="">{words.tax}: account's default</option>
              {lookups.codes.map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}
            </select>
          )}
          <label class="check inline"><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.currentTarget.checked)} /><span>Always do this for “{line.description.slice(0, 40)}”</span></label>
          <Button type="submit" variant="primary">Record</Button>
          <Button onClick={() => setRecording(false)}>Cancel</Button>
        </form>
      )}
    </div>
  );
}

function Import({ account, onDone }: { account: BankAccountStatus; onDone: (message: string) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [needColumns, setNeedColumns] = useState(false);
  const [columns, setColumns] = useState({ date_column: '', description_column: '', amount_column: '', debit_column: '', credit_column: '', date_format: '' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [header, setHeader] = useState<string[]>([]);

  useEffect(() => {
    if (!file || !file.name.toLowerCase().endsWith('.csv')) return;
    void file.text().then((text) => setHeader((text.split(/\r?\n/)[0] ?? '').split(',').map((h) => h.trim().replace(/^"|"$/g, ''))));
  }, [file]);

  const send = (event: Event) => {
    event.preventDefault();
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    if (needColumns) for (const [k, v] of Object.entries(columns)) if (v) form.append(k, v);
    setBusy(true);
    setError(null);
    uploadForm<{ added: number; skipped: number }>(`/bank-accounts/${account.account.id}/import`, form)
      .then((r) => { setFile(null); setNeedColumns(false); onDone(`${r.added} new lines imported${r.skipped ? `, ${r.skipped} already there` : ''}.`); })
      .catch((e: unknown) => {
        const message = describe(e);
        setError(message);
        if (message.includes('columns')) setNeedColumns(true);
      })
      .finally(() => setBusy(false));
  };
  const options: Array<[string, string]> = [['', '—'], ...header.map((h): [string, string] => [h, h])];
  return (
    <form class="card form-card wide import" onSubmit={send}>
      <h2>Import a statement</h2>
      <p class="muted small">
        Download a CSV, OFX, QFX or QIF file from your online banking for {account.account.name}. Lines already imported are skipped.
        {account.last_import && ` Last import: ${account.last_import.filename}, ${formatDate(account.last_import.at)}.`}
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      <div class="actions">
        <label class="btn upload">
          {file ? file.name : 'Choose a file'}
          <input type="file" accept=".csv,.ofx,.qfx,.qif,text/csv" onChange={(e) => setFile(e.currentTarget.files?.[0] ?? null)} />
        </label>
        <Button type="submit" variant="primary" busy={busy} disabled={!file}>Import</Button>
      </div>
      {needColumns && (
        <div class="form-grid form-grid--3">
          <Select label="Date column" value={columns.date_column} onValue={(v) => setColumns({ ...columns, date_column: v })} options={options} />
          <Select label="Description column" value={columns.description_column} onValue={(v) => setColumns({ ...columns, description_column: v })} options={options} />
          <Select label="Amount column" value={columns.amount_column} onValue={(v) => setColumns({ ...columns, amount_column: v })} options={options} hint="Or money out and money in below" />
          <Select label="Money out column" value={columns.debit_column} onValue={(v) => setColumns({ ...columns, debit_column: v })} options={options} />
          <Select label="Money in column" value={columns.credit_column} onValue={(v) => setColumns({ ...columns, credit_column: v })} options={options} />
          <Field label="Date format" value={columns.date_format} onValue={(v) => setColumns({ ...columns, date_format: v })} placeholder="%d/%m/%Y" hint="Leave blank to guess." />
        </div>
      )}
    </form>
  );
}

function Rules() {
  const [rules, reload] = useLoad(() => api<{ data: BankRule[] }>('/bank-rules').then((r) => r.data));
  if (rules.state !== 'ready') return null;
  if (!rules.data.length) return <EmptyState title="No rules yet"><p class="muted">When you record a line, tick “Always do this” and it becomes a rule.</p></EmptyState>;
  return (
    <section class="card">
      <h2 class="card__title">Rules</h2>
      <p class="muted small">Lines whose description contains these words are recorded the same way each time.</p>
      <table class="table table--plain">
        <tbody>
          {rules.data.map((rule) => (
            <tr key={rule.id}>
              <td>“{rule.contains}”</td>
              <td class="muted">{rule.direction === 'any' ? 'In or out' : rule.direction === 'in' ? 'Money in' : 'Money out'}</td>
              <td>{rule.account.code} {rule.account.name}</td>
              <td class="muted">{rule.tax_code ?? ''}</td>
              <td class="cell-actions"><Button variant="danger" onClick={() => void api(`/bank-rules/${rule.id}`, 'DELETE').then(reload)}>Remove</Button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
