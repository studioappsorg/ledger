/** Customers and suppliers: a searchable list, and a quick form to add one. */

import { ServerPages } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, type Contact } from '../api';
import { useOrg } from '../org';
import { Link, navigate } from '../router';
import { FormBox } from '../box';
import { Button, describe, EmptyState, PageHeader, useDebounced } from '../ui';
import { ContactFields, emptyContact, type ContactDraft } from './ContactDetail';

const KIND_WORDS = { customer: 'Customer', supplier: 'Supplier', both: 'Customer and supplier' };

export function Contacts() {
  const [q, setQ] = useState('');
  const [kind, setKind] = useState('');
  const [adding, setAdding] = useState(false);
  const search = useDebounced(q);
  const params = new URLSearchParams();
  if (search) params.set('q', search);
  if (kind) params.set('kind', kind);

  return (
    <>
      <PageHeader
        title="Contacts"
        intro="The people and businesses you deal with."
        actions={<Button variant="primary" onClick={() => setAdding(true)}>Add a contact</Button>}
      />
      {adding && <NewContact onCancel={() => setAdding(false)} />}
      <div class="toolbar">
        <input class="search" type="search" placeholder="Search names and emails" aria-label="Search" value={q} onInput={(e) => setQ(e.currentTarget.value)} />
        <select aria-label="Show" value={kind} onChange={(e) => setKind(e.currentTarget.value)}>
          <option value="">Everyone</option>
          <option value="customer">Customers</option>
          <option value="supplier">Suppliers</option>
        </select>
      </div>
      <ServerPages<Contact>
        of={params.toString()} row={42} problem={describe}
        load={(limit, offset) => api(`/contacts?${params.toString()}&limit=${limit}&offset=${offset}`)}
        empty={(
          <EmptyState title={search || kind ? 'No matches' : 'No contacts yet'}>
            <p class="muted">Add customers and suppliers so you can pick them when recording money in and out.</p>
          </EmptyState>
        )}
      >
        {(shown) => (
        <table class="table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Email</th>
              <th>Phone</th>
              <th>Type</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((c) => (
              <tr key={c.id}>
                <td><Link href={`/contacts/${c.id}`}>{c.name}</Link></td>
                <td>{c.email}</td>
                <td>{c.phone}</td>
                <td class="muted">{KIND_WORDS[c.kind]}</td>
              </tr>
            ))}
          </tbody>
        </table>
        )}
      </ServerPages>
    </>
  );
}

function NewContact({ onCancel }: { onCancel: () => void }) {
  const { org } = useOrg();
  const [draft, setDraft] = useState<ContactDraft>(emptyContact());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = (event: Event) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    api<Contact>('/contacts', 'POST', draft)
      .then((created) => navigate(`/contacts/${created.id}`))
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };
  return (
    <FormBox title="Add a contact" action="Add contact" busy={busy} error={error} onSubmit={save} onClose={onCancel}>
      <ContactFields draft={draft} onChange={setDraft} country={org.country} />
    </FormBox>
  );
}
