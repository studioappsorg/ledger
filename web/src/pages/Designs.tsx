/** Settings → Designs: the looks of quotes, invoices and credit notes, and which each uses. */

import { useState } from 'preact/hooks';
import { api, titleProblem, type DocumentTitles } from '../api';
import { useOrg } from '../org';
import { ask, FormBox } from '../box';
import { Link, navigate } from '../router';
import { Button, Field, Loading, Notice, PageHeader, Select, describe, useLoad, useSubmit } from '../ui';

export interface LayoutSummary {
  id: string;
  name: string;
  definition: LayoutDefinition;
  used_for: string[];
  updated_at: string;
}

// The page and its blocks, as the server stores them (see server/studioapps/ledger/layouts.py).
export interface LayoutDefinition {
  version: 1;
  page: PageSettings;
  blocks: BlockData[];
}

export interface PageSettings {
  size: 'A4' | 'Letter';
  margin: number;
  font: 'Helvetica' | 'Times' | 'Courier';
  ink: string;
  muted: string;
  accent: string;
  rule: string;
  page_numbers: boolean;
}

export interface BlockStyle {
  size: number;
  bold: boolean;
  italic: boolean;
  align: 'L' | 'C' | 'R';
  colour?: string;
}

export interface ItemColumn { key: string; label: string; width: number }

export interface BlockData {
  id: string;
  type: string;
  x: number;
  y: number;
  w: number;
  h: number;
  anchor: 'page' | 'after_items';
  style: BlockStyle;
  // Per type:
  text?: string;
  heading?: string;
  show_name?: boolean;
  name_size?: number;
  rows?: string[];
  columns?: ItemColumn[];
  header_fill?: string;
  stripes?: boolean;
  attachment_id?: string;
  thickness?: number;
  colour?: string;
  fill?: string;
  border?: string;
}

export interface LayoutList {
  data: LayoutSummary[];
  use: Record<'quote' | 'invoice' | 'credit_note', string | null>;
  starters: Array<{ key: string; name: string }>;
  fields: string[];
}

const KIND_WORDS: Array<['quote' | 'invoice' | 'credit_note', string]> = [
  ['quote', 'Quotes'],
  ['invoice', 'Invoices'],
  ['credit_note', 'Credit notes'],
];

export function Designs() {
  const [result, reload] = useLoad(() => api<LayoutList>('/layouts'));
  const [part, setPart] = useState<'designs' | 'use' | 'names'>('designs');
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <>
      <PageHeader title="Designs" intro="How your quotes and invoices look to customers."
                  actions={<Button variant="primary" onClick={() => setAdding(true)}>New design</Button>} />
      <div class="segmented" role="group" aria-label="Parts of Designs">
        {([['designs', 'Your designs'], ['use', 'What uses which'], ['names', 'What they’re called']] as const).map(([key, label]) => (
          <button key={key} type="button" class={part === key ? 'is-active' : ''} aria-pressed={part === key} onClick={() => setPart(key)}>{label}</button>
        ))}
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={result}>
        {() => {
          const list = (result as { data: LayoutList }).data;
          const options: Array<[string, string]> = [['', 'Classic (built in)'], ...list.data.map((l): [string, string] => [l.id, l.name])];
          return (
            <>
              {part === 'use' && (
              <section class="card form-card">
                <h2>What each document uses</h2>
                <div class="form-grid form-grid--3">
                  {KIND_WORDS.map(([kind, label]) => (
                    <Select
                      key={kind}
                      label={label}
                      value={list.use[kind] ?? ''}
                      onValue={(value) =>
                        api('/layouts/use/' + kind, 'PUT', { layout_id: value || null })
                          .then(reload)
                          .catch((e: unknown) => setError(describe(e)))
                      }
                      options={options}
                    />
                  ))}
                </div>
              </section>
              )}
              {part === 'names' && <DocumentNames />}
              {part === 'designs' && (
              <section class="card form-card">
                <h2>Your designs</h2>
                {list.data.length === 0 ? (
                  <p class="muted">None yet. Everything uses the built-in Classic design until you make your own.</p>
                ) : (
                  <table class="table">
                    <thead>
                      <tr><th>Design</th><th>Used for</th><th>Changed</th><th /></tr>
                    </thead>
                    <tbody>
                      {list.data.map((layout) => (
                        <tr key={layout.id}>
                          <td><Link href={`/settings/designs/${layout.id}`}>{layout.name}</Link></td>
                          <td class="muted">
                            {layout.used_for.map((k) => KIND_WORDS.find(([kind]) => kind === k)?.[1]).join(', ') || '—'}
                          </td>
                          <td class="muted">{new Date(layout.updated_at).toLocaleDateString()}</td>
                          <td class="cell-actions">
                            <Button
                              onClick={() =>
                                api<LayoutSummary>('/layouts', 'POST', { name: `${layout.name} (copy)`, copy_of: layout.id })
                                  .then(reload)
                                  .catch((e: unknown) => setError(describe(e)))
                              }
                            >
                              Copy
                            </Button>
                            <Button
                              variant="danger"
                              onClick={async () => {
                                if (!(await ask(`Delete the design “${layout.name}”?`, 'Delete', 'Anything using it goes back to Classic.'))) return;
                                api(`/layouts/${layout.id}`, 'DELETE').then(reload).catch((e: unknown) => setError(describe(e)));
                              }}
                            >
                              Delete
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </section>
              )}
              {adding && <NewDesign starters={list.starters} onClose={() => setAdding(false)} />}
            </>
          );
        }}
      </Loading>
    </>
  );
}

function NewDesign({ starters, onClose }: { starters: LayoutList['starters']; onClose: () => void }) {
  const [name, setName] = useState('');
  const [starter, setStarter] = useState(starters[0]?.key ?? 'classic');
  const [size, setSize] = useState('A4');
  const { busy, error, onSubmit } = useSubmit(async () => {
    const made = await api<LayoutSummary>('/layouts', 'POST', { name: name.trim() || 'My design', starter, size });
    navigate(`/settings/designs/${made.id}`);
  });
  return (
    <FormBox title="New design" intro="Start from one of these, then move things around and add your logo." action="Create and open" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      <div class="form-grid form-grid--3">
        <Field label="Name" value={name} onValue={setName} placeholder="My design" />
        <Select label="Start from" value={starter} onValue={setStarter} options={starters.map((s): [string, string] => [s.key, s.name])} />
        <Select label="Paper" value={size} onValue={setSize} options={[['A4', 'A4'], ['Letter', 'US Letter']]} />
      </div>
    </FormBox>
  );
}

const NAMED: Array<[keyof DocumentTitles['titles'], string]> = [
  ['invoice', 'Invoice'],
  ['credit_note', 'Credit note'],
  ['quote', 'Quote'],
  ['statement', 'Statement'],
];

/** What each printed document is called. The country's usual names until changed. */
function DocumentNames() {
  const { refresh } = useOrg();
  const [result, reload] = useLoad(() => api<DocumentTitles>('/organisation/document-titles'));
  const [draft, setDraft] = useState<Partial<Record<keyof DocumentTitles['titles'], string>> | null>(null);
  const [saved, setSaved] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api('/organisation/document-titles', 'PUT', draft ?? {});
    setDraft(null);
    setSaved(true);
    reload();
    refresh();
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>Document names</h2>
      <Loading result={result}>
        {() => {
          const rules = (result as { data: DocumentTitles }).data;
          const value = (kind: keyof DocumentTitles['titles']) => draft?.[kind] ?? rules.custom[kind] ?? '';
          return (
            <>
              <p class="muted small">
                The title printed on each document and used in emails. Leave one empty to use the usual name for your
                country.{rules.required_note ? ` ${rules.required_note}` : ''}
              </p>
              {error && <Notice tone="error">{error}</Notice>}
              {saved && !draft && <Notice tone="success">Saved.</Notice>}
              <div class="form-grid form-grid--2">
                {NAMED.map(([kind, label]) => {
                  const shown = value(kind) || rules.defaults[kind];
                  const problem = titleProblem(rules, kind, shown);
                  return (
                    <div key={kind}>
                      <Field
                        label={label}
                        value={value(kind)}
                        placeholder={rules.defaults[kind]}
                        onValue={(v) => { setSaved(false); setDraft({ ...(draft ?? {}), [kind]: v }); }}
                      />
                      {problem && <p class="field-warning small">{problem}</p>}
                    </div>
                  );
                })}
              </div>
              <div class="actions">
                <Button type="submit" variant="primary" busy={busy} disabled={!draft}>Save names</Button>
              </div>
            </>
          );
        }}
      </Loading>
    </form>
  );
}
