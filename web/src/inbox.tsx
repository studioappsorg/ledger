/**
 * The inbox, shared pieces: dropping files in, how many are waiting, and showing an item's
 * files beside the form that records it.
 */

import type { ComponentChildren } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import { api, uploadForm } from './api';
import { Button, Notice, describe } from './ui';
import { BASE } from './studio';

export interface InboxFile {
  id: string;
  filename: string;
  content_type: string;
  size: number;
}

export interface InboxItem {
  id: string;
  source: 'upload' | 'email' | 'api';
  status: 'waiting' | 'done' | 'dismissed';
  title: string;
  sender: string;
  received_at: string;
  note: string;
  files: InboxFile[];
  result: { type: 'transaction' | 'document'; id: string; kind?: string | null } | null;
  done_at: string | null;
}

export const ACCEPT = 'application/pdf,image/jpeg,image/png,image/gif,image/webp,image/heic';
const CHANGED = 'ledgerstudio:inbox-changed';

/** Tell the badge and panels the inbox has changed. */
export function inboxChanged(): void {
  window.dispatchEvent(new Event(CHANGED));
}

export async function sendToInbox(files: File[], together = false, note = ''): Promise<InboxItem[]> {
  const form = new FormData();
  for (const file of files) form.append('files', file);
  if (together) form.append('together', 'true');
  if (note) form.append('note', note);
  const result = await uploadForm<{ data: InboxItem[] }>('/inbox', form);
  inboxChanged();
  return result.data;
}

/** How many items are waiting; follows changes made anywhere in the app. */
export function useInboxCount(path: string): number {
  const [count, setCount] = useState(0);
  useEffect(() => {
    let current = true;
    const load = () =>
      api<{ waiting: number }>('/inbox?limit=1')
        .then((r) => current && setCount(r.waiting))
        .catch(() => undefined);
    void load();
    window.addEventListener(CHANGED, load);
    return () => {
      current = false;
      window.removeEventListener(CHANGED, load);
    };
  }, [path]);
  return count;
}

/** Drop files here (or choose them) to put them in the inbox. */
export function DropZone({ onAdded, compact = false, children }: { onAdded?: (items: InboxItem[]) => void; compact?: boolean; children?: ComponentChildren }) {
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [together, setTogether] = useState(false);

  const add = async (list: FileList | null) => {
    const files = [...(list ?? [])];
    if (!files.length) return;
    setBusy(true);
    setError(null);
    try {
      onAdded?.(await sendToInbox(files, together));
    } catch (e) {
      setError(describe(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      class={`inbox-drop${over ? ' is-over' : ''}${compact ? ' inbox-drop--compact' : ''}`}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        void add(e.dataTransfer?.files ?? null);
      }}
    >
      {children ?? (
        <p>{busy ? 'Adding…' : compact ? 'Drop receipts here' : 'Drop receipts and bills here (PDFs or photos)'}</p>
      )}
      <label class="btn">
        {busy ? 'Adding…' : compact ? 'Add…' : 'Choose files'}
        <input
          type="file"
          multiple
          accept={ACCEPT}
          hidden
          disabled={busy}
          onChange={(e) => {
            void add(e.currentTarget.files);
            e.currentTarget.value = '';
          }}
        />
      </label>
      {!compact && (
        <label class="check small">
          <input type="checkbox" checked={together} onChange={(e) => setTogether(e.currentTarget.checked)} />
          <span>Several files are one bill (e.g. its pages)</span>
        </label>
      )}
      {error && <Notice tone="error">{error}</Notice>}
    </div>
  );
}

export function fileUrl(file: InboxFile): string {
  return `${BASE}/api/v1/attachments/${file.id}/file?inline=true`;
}

/** The files themselves: images shown, PDFs embedded. */
export function FilePreview({ files, tall = false }: { files: InboxFile[]; tall?: boolean }) {
  return (
    <div class={`file-preview${tall ? ' file-preview--tall' : ''}`}>
      {files.map((file) =>
        file.content_type.startsWith('image/') && file.content_type !== 'image/heic' ? (
          <a key={file.id} href={fileUrl(file)} target="_blank" rel="noreferrer">
            <img src={fileUrl(file)} alt={file.filename} />
          </a>
        ) : file.content_type === 'application/pdf' ? (
          <iframe key={file.id} src={fileUrl(file)} title={file.filename} />
        ) : (
          <a key={file.id} href={fileUrl(file)} target="_blank" rel="noreferrer" class="file-preview__link">{file.filename}</a>
        ),
      )}
    </div>
  );
}

/** The inbox item a form was opened from (`?inbox=<id>`), if any. */
export function inboxParam(): string | null {
  return new URLSearchParams(location.search).get('inbox');
}

/** Above a form opened from the inbox: what's being recorded. */
export function FromInbox({ id }: { id: string }) {
  const [item, setItem] = useState<InboxItem | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(true);
  useEffect(() => {
    api<InboxItem>(`/inbox/${id}`).then(setItem).catch((e: unknown) => setError(describe(e)));
  }, [id]);
  if (error) return <Notice tone="error">{error}</Notice>;
  if (!item) return null;
  return (
    <section class="card from-inbox">
      <div class="from-inbox__head">
        <div>
          <strong>From your inbox: {item.title}</strong>
          {item.note && <div class="muted small">{item.note}</div>}
          <div class="muted small">Its files will be attached when you save.</div>
        </div>
        <Button onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Show'}</Button>
      </div>
      {open && <FilePreview files={item.files} />}
    </section>
  );
}

/** After saving a record made from an inbox item: move the files across. */
export async function fileInboxItem(id: string, objectType: 'transaction' | 'document', objectId: string): Promise<void> {
  await api(`/inbox/${id}/file`, 'POST', { object_type: objectType, object_id: objectId });
  inboxChanged();
}
