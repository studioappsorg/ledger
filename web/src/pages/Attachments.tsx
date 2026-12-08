/** Receipts and documents attached to a record, with an upload button. */

import { useState } from 'preact/hooks';
import { api, uploadForm, type Attachment } from '../api';
import { Button, describe, Notice, useLoad } from '../ui';
import { ask } from '../box';
import { BASE } from '../studio';

export function Attachments({ objectType, objectId, title = 'Receipts', empty = 'No receipt attached yet.' }: {
  objectType: string;
  objectId: string;
  title?: string;
  empty?: string;
}) {
  const [result, reload] = useLoad(
    () => api<{ data: Attachment[] }>(`/attachments?object_type=${objectType}&object_id=${objectId}`).then((r) => r.data),
    [objectType, objectId],
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const items = result.state === 'ready' ? result.data : [];

  const upload = (file: File) => {
    const form = new FormData();
    form.append('file', file);
    form.append('object_type', objectType);
    form.append('object_id', objectId);
    setBusy(true);
    setError(null);
    uploadForm('/attachments', form)
      .then(reload)
      .catch((e: unknown) => setError(describe(e)))
      .finally(() => setBusy(false));
  };

  return (
    <section class="card">
      <h2 class="card__title">{title}</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {result.state === 'ready' && items.length === 0 && <p class="muted">{empty}</p>}
      <ul class="plain-list">
        {items.map((a) => (
          <li key={a.id}>
            <span>
              <a href={`${BASE}/api/v1/attachments/${a.id}/file`} target="_blank" rel="noopener">{a.filename}</a>{' '}
              <span class="muted small">{Math.ceil(a.size / 1024)} KB</span>
            </span>
            <Button variant="danger" onClick={async () => { if (await ask(`Remove ${a.filename}?`, 'Remove')) void api(`/attachments/${a.id}`, 'DELETE').then(reload); }}>
              Remove
            </Button>
          </li>
        ))}
      </ul>
      <label class={`btn upload${busy ? ' is-busy' : ''}`}>
        {busy ? 'Uploading…' : 'Attach a file'}
        <input
          type="file"
          accept="application/pdf,image/*,text/csv,text/plain"
          onChange={(e) => {
            const file = e.currentTarget.files?.[0];
            if (file) upload(file);
            e.currentTarget.value = '';
          }}
        />
      </label>
    </section>
  );
}
