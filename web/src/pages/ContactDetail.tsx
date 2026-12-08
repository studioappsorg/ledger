import { StatementCard } from '../chasing';
/** One contact: their details, and archiving. */

import { History } from '../audit';
import { Tabs, type Tab } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, type Contact } from '../api';
import { useOrg } from '../org';
import { Link, usePath } from '../router';
import { Button, Checkbox, Field, Loading, Notice, PageHeader, Select, TextArea, useLoad, useSubmit } from '../ui';

export type ContactDraft = Pick<
  Contact,
  'name' | 'kind' | 'email' | 'phone' | 'address' | 'business_number' | 'tax_id' | 'is_1099' | 'notes'
>;

export const emptyContact = (): ContactDraft => ({
  name: '',
  kind: 'customer',
  email: '',
  phone: '',
  address: '',
  business_number: '',
  tax_id: '',
  is_1099: false,
  notes: '',
});

const NUMBER_LABEL: Record<string, string> = { AU: 'ABN', NZ: 'NZBN', US: 'EIN', CA: 'Business number', GB: 'VAT number' };

export function ContactFields({ draft, onChange, country }: { draft: ContactDraft; onChange: (d: ContactDraft) => void; country: string }) {
  const set = (patch: Partial<ContactDraft>) => onChange({ ...draft, ...patch });
  return (
    <>
      <div class="form-grid">
        <Field label="Name" value={draft.name} onValue={(name) => set({ name })} required />
        <Select
          label="Type"
          value={draft.kind}
          onValue={(kind) => set({ kind: kind as ContactDraft['kind'] })}
          options={[['customer', 'Customer'], ['supplier', 'Supplier'], ['both', 'Customer and supplier']]}
        />
        <Field label="Email" type="email" value={draft.email} onValue={(email) => set({ email })} />
        <Field label="Phone" value={draft.phone} onValue={(phone) => set({ phone })} />
        <Field label={NUMBER_LABEL[country] ?? 'Business number'} value={draft.business_number} onValue={(business_number) => set({ business_number })} />
      </div>
      <TextArea label="Address" rows={3} value={draft.address} onValue={(address) => set({ address })} />
      {country === 'US' && draft.kind !== 'customer' && (
        <div class="form-grid">
          <Checkbox
            label="Contractor who may need a 1099-NEC"
            checked={draft.is_1099}
            onChecked={(is_1099) => set({ is_1099 })}
            hint="For people you pay for services who aren't employees."
          />
          {draft.is_1099 && <Field label="Taxpayer ID (TIN)" value={draft.tax_id} onValue={(tax_id) => set({ tax_id })} hint="From their W-9." />}
        </div>
      )}
      <TextArea label="Notes" rows={2} value={draft.notes} onValue={(notes) => set({ notes })} />
    </>
  );
}

export function ContactDetail({ id }: { id: string }) {
  const { org } = useOrg();
  const path = usePath();
  const [result, reload] = useLoad(() => api<Contact>(`/contacts/${id}`), [id]);
  const [draft, setDraft] = useState<ContactDraft | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    if (result.state === 'ready') setDraft({ ...emptyContact(), ...pick(result.data) });
  }, [result]);

  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(false);
    await api(`/contacts/${id}`, 'PATCH', draft);
    setSaved(true);
    reload();
  });

  return (
    <Loading result={result}>
      {() => {
        const contact = (result as { data: Contact }).data;
        return (
          <>
            <p class="crumbs"><Link href="/contacts">Contacts</Link></p>
            <PageHeader
              title={contact.name}
              actions={
                <Button onClick={() => void api(`/contacts/${id}`, 'PATCH', { archived: !contact.archived }).then(reload)}>
                  {contact.archived ? 'Restore' : 'Archive'}
                </Button>
              }
            />
            {contact.archived && <Notice>Archived: hidden from lists, kept on past records.</Notice>}
            <Tabs label={contact.name} address={path} tabs={[
              [`/contacts/${id}`, 'Details', () => (
                <>
            {draft && (
              <form class="card form-card wide" onSubmit={onSubmit}>
                {error && <Notice tone="error">{error}</Notice>}
                {saved && <Notice tone="success">Saved.</Notice>}
                <ContactFields draft={draft} onChange={setDraft} country={org.country} />
                <div class="actions">
                  <Button type="submit" variant="primary" busy={busy}>Save</Button>
                </div>
              </form>
            )}
                </>
              )],
              ...(contact.kind === 'supplier' ? [] : [[`/contacts/${id}/statement`, 'Statement', () => <StatementCard contact={contact} />] as Tab]),
              [`/contacts/${id}/history`, 'History', () => <History type="contact" id={id} shown />],
            ]} />
          </>
        );
      }}
    </Loading>
  );
}

function pick(contact: Contact): ContactDraft {
  const { name, kind, email, phone, address, business_number, tax_id, is_1099, notes } = contact;
  return { name, kind, email, phone, address, business_number, tax_id, is_1099, notes };
}
