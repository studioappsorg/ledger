/**
 * The inbox: receipts and bills waiting to go into the books. Record one as money out,
 * enter it as a bill, file it with something already recorded, or put it aside.
 */

import { Pages } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, type Doc, type Page, type Transaction } from '../api';
import { KINDS } from '../docs';
import { DropZone, FilePreview, inboxChanged, type InboxItem } from '../inbox';
import { formatDay, useLabels, useMoney } from '../org';
import { Link, navigate } from '../router';
import { Button, Loading, Notice, PageHeader, Select, describe, useLoad } from '../ui';

type Tab = 'waiting' | 'done' | 'dismissed';

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

export function Inbox() {
  const words = useLabels();
  const [tab, setTab] = useState<Tab>('waiting');
  const [result, reload] = useLoad(() => api<{ data: InboxItem[]; waiting: number }>(`/inbox?status=${tab}`), [tab]);
  const refresh = () => {
    inboxChanged();
    reload();
  };
  return (
    <>
      <PageHeader
        title="Inbox"
        intro={`Receipts and bills waiting to go into the books. Drop them in as they come, then record each one as ${words.moneyOutOne} or a bill.`}
      />
      <DropZone onAdded={refresh} />
      <nav class="tabs" aria-label="Inbox">
        {(['waiting', 'done', 'dismissed'] as Tab[]).map((t) => (
          <button key={t} type="button" class={tab === t ? 'is-active' : undefined} onClick={() => setTab(t)}>
            {t === 'waiting' ? 'Waiting' : t === 'done' ? 'Recorded' : 'Put aside'}
          </button>
        ))}
      </nav>
      <Loading result={result}>
        {() => {
          const items = (result as { data: { data: InboxItem[] } }).data.data;
          if (!items.length) {
            return (
              <div class="empty">
                <strong>{tab === 'waiting' ? 'Nothing waiting' : 'Nothing here yet'}</strong>
                {tab === 'waiting' && <p>Drop receipts in above, from your phone or computer, whenever you get them.</p>}
              </div>
            );
          }
          return (
            <div>
              <Pages items={items} row={230} head={0}>
                {(shown) => <div class="inbox-list">{shown.map((item) => <InboxCard key={item.id} item={item} onChange={refresh} />)}</div>}
              </Pages>
            </div>
          );
        }}
      </Loading>
    </>
  );
}

function InboxCard({ item, onChange }: { item: InboxItem; onChange: () => void }) {
  const words = useLabels();
  const [filing, setFiling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const act = (path: string) =>
    api(`/inbox/${item.id}/${path}`, 'POST')
      .then(onChange)
      .catch((e: unknown) => setError(describe(e)));
  return (
    <article class="card inbox-card" data-opened={filing || undefined}>
      <FilePreview files={item.files} />
      <div class="inbox-card__body">
        <h2>{item.title || 'Untitled'}</h2>
        <p class="muted small">
          {item.source === 'email' ? `Emailed by ${item.sender} · ` : ''}
          {when(item.received_at)}
        </p>
        {item.note && <p>{item.note}</p>}
        {error && <Notice tone="error">{error}</Notice>}
        {item.status === 'waiting' && !filing && (
          <div class="actions">
            <Button variant="primary" onClick={() => navigate(`/money-out/new?inbox=${item.id}`)}>
              Record as {words.moneyOutOne}
            </Button>
            <Button onClick={() => navigate(`/bills/new?inbox=${item.id}`)}>Enter as a bill</Button>
            <Button onClick={() => setFiling(true)}>File with…</Button>
            <Button variant="danger" onClick={() => void act('dismiss')}>Put aside</Button>
          </div>
        )}
        {item.status === 'waiting' && filing && (
          <FileWith item={item} onDone={onChange} onCancel={() => setFiling(false)} />
        )}
        {item.status === 'done' && item.result && (
          <p class="small">
            Recorded:{' '}
            <Link
              href={
                item.result.type === 'transaction'
                  ? `/transactions/${item.result.id}`
                  : `/${KINDS[(item.result.kind ?? 'bill') as keyof typeof KINDS].path}/${item.result.id}`
              }
            >
              open the record
            </Link>
            {item.done_at && ` · ${when(item.done_at)}`}
          </p>
        )}
        {item.status === 'dismissed' && (
          <div class="actions">
            <Button onClick={() => void act('restore')}>Bring back</Button>
          </div>
        )}
      </div>
    </article>
  );
}

/** File the item with something already recorded: a recent bill, or money in or out. */
function FileWith({ item, onDone, onCancel }: { item: InboxItem; onDone: () => void; onCancel: () => void }) {
  const money = useMoney();
  const [choice, setChoice] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [options] = useLoad(async () => {
    const [bills, spent, received] = await Promise.all([
      api<Page<Doc>>('/bills?limit=20'),
      api<Page<Transaction>>('/transactions?direction=out&limit=20'),
      api<Page<Transaction>>('/transactions?direction=in&limit=10'),
    ]);
    const list: Array<[string, string]> = [['', 'Choose…']];
    for (const b of bills.data) list.push([`document:${b.id}`, `Bill · ${b.contact.name} · ${b.reference || b.number || 'draft'} · ${money(b.total)}`]);
    for (const t of [...spent.data, ...received.data]) {
      list.push([`transaction:${t.id}`, `${formatDay(t.date)} · ${t.contact?.name || t.description || t.lines[0]?.account.name} · ${money(t.total)}`]);
    }
    return list;
  });
  const save = async () => {
    const [type, id] = choice.split(':');
    try {
      await api(`/inbox/${item.id}/file`, 'POST', { object_type: type, object_id: id });
      onDone();
    } catch (e) {
      setError(describe(e));
    }
  };
  return (
    <div class="file-with">
      {error && <Notice tone="error">{error}</Notice>}
      <Loading result={options}>
        {() => <Select label="Recorded as" value={choice} onValue={setChoice} options={(options as { data: Array<[string, string]> }).data} />}
      </Loading>
      <div class="actions">
        <Button variant="primary" disabled={!choice} onClick={() => void save()}>File it there</Button>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}
