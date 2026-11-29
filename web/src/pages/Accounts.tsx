/** The chart of accounts, by type, with adding, renaming, bank flags and archiving. */

import { useState } from 'preact/hooks';
import { api, type Account, type AccountType } from '../api';
import { TYPE_WORDS } from '../data';
import { Link } from '../router';
import { Button, Checkbox, Field, Loading, Notice, PageHeader, Select, useLoad, useSubmit } from '../ui';

const ORDER: AccountType[] = ['asset', 'liability', 'equity', 'income', 'expense'];

export function Accounts() {
  const [showArchived, setShowArchived] = useState(false);
  const [result, reload] = useLoad(
    () => api<{ data: Account[] }>(`/accounts?include_archived=${showArchived}`).then((r) => r.data),
    [showArchived],
  );
  const [editing, setEditing] = useState<Account | 'new' | null>(null);

  return (
    <>
      <p class="crumbs"><Link href="/settings">Settings</Link></p>
      <PageHeader
        title="Chart of accounts"
        intro="Everything you record lands in one of these. Your country's starter set covers most needs."
        actions={!editing && <Button variant="primary" onClick={() => setEditing('new')}>Add an account</Button>}
      />
      {editing && (
        <AccountForm
          key={editing === 'new' ? 'new' : editing.id}
          account={editing === 'new' ? null : editing}
          onDone={() => { setEditing(null); reload(); }}
          onCancel={() => setEditing(null)}
        />
      )}
      <div class="toolbar">
        <Checkbox label="Show archived accounts" checked={showArchived} onChecked={setShowArchived} />
      </div>
      <Loading result={result}>
        {() => {
          const accounts = (result as { data: Account[] }).data;
          return ORDER.map((type) => {
            const group = accounts.filter((a) => a.type === type);
            if (!group.length) return null;
            return (
              <section key={type} class="account-group">
                <h2 class="section-title">{TYPE_WORDS[type]}</h2>
                <table class="table table--compact">
                  <tbody>
                    {group.map((a) => (
                      <tr key={a.id} class={a.archived ? 'is-void' : undefined}>
                        <td class="code">{a.code}</td>
                        <td>
                          {a.name} {a.bank && <span class="badge">Bank</span>} {a.archived && <span class="badge">Archived</span>}
                          {a.report_line && <div class="muted small">{a.report_line}</div>}
                        </td>
                        <td class="muted">{a.tax_code ?? ''}</td>
                        <td class="cell-actions"><Button onClick={() => setEditing(a)}>Edit</Button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            );
          });
        }}
      </Loading>
    </>
  );
}

function AccountForm({ account, onDone, onCancel }: { account: Account | null; onDone: () => void; onCancel: () => void }) {
  const [code, setCode] = useState(account?.code ?? '');
  const [name, setName] = useState(account?.name ?? '');
  const [type, setType] = useState<AccountType>(account?.type ?? 'expense');
  const [bank, setBank] = useState(account?.bank ?? false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    const body = { code, name, type, bank };
    if (account) await api(`/accounts/${account.id}`, 'PATCH', body);
    else await api('/accounts', 'POST', body);
    onDone();
  });
  return (
    <form class="card form-card wide" onSubmit={onSubmit}>
      <h2>{account ? `Edit ${account.name}` : 'New account'}</h2>
      {error && <Notice tone="error">{error}</Notice>}
      <div class="form-grid form-grid--3">
        <Field label="Code" value={code} onValue={setCode} required />
        <Field label="Name" value={name} onValue={setName} required />
        <Select label="Type" value={type} onValue={(t) => setType(t as AccountType)} options={ORDER.map((t) => [t, TYPE_WORDS[t]])} />
      </div>
      {(type === 'asset' || type === 'liability') && (
        <Checkbox label="This is a bank account" hint="A bank, cash or card account: money in and out goes through it." checked={bank} onChecked={setBank} />
      )}
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy}>Save</Button>
        <Button onClick={onCancel}>Cancel</Button>
        {account && (
          <Button onClick={() => void api(`/accounts/${account.id}`, 'PATCH', { archived: !account.archived }).then(onDone)}>
            {account.archived ? 'Restore' : 'Archive'}
          </Button>
        )}
      </div>
    </form>
  );
}
