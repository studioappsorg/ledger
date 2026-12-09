import { SampleBanner } from '../entities';
import { RepeatDetail, RepeatingList } from '../repeating';
import { Overdue } from '../chasing';
/**
 * The signed-in layout. Loads the organisation first: until it has been set up from a
 * country pack, the setup questions are all there is. After that, the app bar across
 * the top and the current screen below.
 */

import type { JSX } from 'preact';
import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { api, type Organisation } from '../api';
import { kindByPath, type KindInfo } from '../docs';
import { NoBooks } from '../entities';
import { AppBar } from '../nav';
import { SidePanels } from '../panels';
import { useSession } from '../session';
import { OrgContext } from '../org';
import { match, navigate, usePath } from '../router';
import { describe, Notice } from '../ui';
import { Account } from './Account';
import { Help } from './Help';
import { ContactDetail } from './ContactDetail';
import { Bank } from './Bank';
import { Contacts } from './Contacts';
import { DocumentDetail } from './DocumentDetail';
import { DocumentEditor } from './DocumentEditor';
import { Documents } from './Documents';
import { Designer } from './Designer';
import { Home } from './Home';
import { Inbox } from './Inbox';
import { Items } from './Items';
import { NotFound } from './NotFound';
import { Reports } from './Reports';
import { SettingsPage } from './Settings';
import { TransactionDetail } from './TransactionDetail';
import { TransactionForm } from './TransactionForm';
import { Transactions } from './Transactions';
import { Welcome } from './Welcome';

type Params = Record<string, string>;

/** Exact patterns, most specific first. */
const ROUTES: Array<[string, (p: Params) => JSX.Element]> = [
  ['/', () => <Home />],
  ['/money-in', () => <Transactions direction="in" />],
  ['/money-out', () => <Transactions direction="out" />],
  ['/transactions/:id', (p) => <TransactionDetail key={p.id} id={p.id!} />],
  ['/contacts', () => <Contacts />],
  ['/contacts/:id', (p) => <ContactDetail key={p.id} id={p.id!} />],
  ['/contacts/:id/:tab', (p) => <ContactDetail key={p.id} id={p.id!} />],
  ['/items', () => <Items />],
  ['/reports', () => <Reports />],
  ['/reports/:tab', () => <Reports />],
  ['/bank', () => <Bank />],
  ['/bank/:tab', () => <Bank />],
  ['/inbox', () => <Inbox />],
  ['/settings', () => <SettingsPage />],
  ['/settings/:tab', () => <SettingsPage />],
  ['/overdue', () => <Overdue />],
  ['/repeating-invoices', () => <RepeatingList key="invoice" kind="invoice" />],
  ['/repeating-bills', () => <RepeatingList key="bill" kind="bill" />],
  ['/repeating/:id', (p) => <RepeatDetail key={p.id} id={p.id!} />],
  ['/account', () => <Account />],
  ['/help', () => <Help />],
];

/** /invoices, /invoices/:id, and the same for every kind. */
function documentPage(path: string): JSX.Element | null {
  const parts = path.split('/').filter(Boolean);
  const kind: KindInfo | null = parts[0] ? kindByPath(parts[0]) : null;
  if (!kind) return null;
  if (parts.length === 1) return <Documents key={kind.kind} kind={kind} />;
  if (parts.length === 2) return <DocumentDetail key={parts[1]} kind={kind} id={parts[1]!} />;
  return null;
}

interface Box {
  /** The screen behind it when there wasn't one: a bookmark, or a reload. */
  behind: string;
  show: (done: { onSaved: () => void; onClose: () => void }) => JSX.Element;
}

/** Addresses that open a box over the screen: /money-in/new, /money-out/new, and /invoices/new,
 * /invoices/:id/edit and the same for every kind of document. */
function boxAt(path: string): Box | null {
  const [first, second, third, more] = path.split('/').filter(Boolean);
  if (!first || more) return null;
  if ((first === 'money-in' || first === 'money-out') && second === 'new' && !third) {
    const direction = first === 'money-in' ? 'in' : 'out';
    return { behind: `/${first}`, show: ({ onClose }) => <TransactionForm key={path} direction={direction} onClose={onClose} /> };
  }
  const kind = kindByPath(first);
  if (!kind) return null;
  if (second === 'new' && !third) {
    const related = new URLSearchParams(location.search).get('for') ?? undefined;
    return { behind: `/${first}`, show: (done) => <DocumentEditor key={path} kind={kind} relatedTo={related} {...done} /> };
  }
  if (second && third === 'edit') {
    return { behind: `/${first}/${second}`, show: (done) => <DocumentEditor key={path} kind={kind} id={second} {...done} /> };
  }
  return null;
}

export function Shell() {
  const { session } = useSession();
  if (!session.entity_id) return <NoBooks />;
  return <Books />;
}

function Books() {
  const address = usePath();
  // A box opens over the screen it was opened from, which stays as it is behind it.
  const box = boxAt(address);
  const screen = useRef<string | null>(null);
  if (!box) screen.current = address;
  const path = screen.current ?? box!.behind;
  const [saves, setSaves] = useState(0);
  const closeBox = () => {
    if (screen.current !== null) history.back();
    else navigate(box!.behind, { replace: true });
  };
  const main = useRef<HTMLElement>(null);
  const [org, setOrg] = useState<Organisation | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setOrg(await api<Organisation>('/organisation'));
  }, []);

  useEffect(() => {
    refresh().catch((e: unknown) => setError(describe(e)));
  }, [refresh]);

  // On a desktop this part scrolls, not the window, so a new page starts at its top.
  useEffect(() => main.current?.scrollTo(0, 0), [path]);

  if (error) {
    return (
      <main class="auth">
        <Notice tone="error">{error}</Notice>
      </main>
    );
  }
  if (!org) return null;
  if (!org.pack) return <Welcome onDone={refresh} initialName={org.name} />;

  // The design editor has the whole window.
  const design = match('/settings/designs/:id', path);
  if (design) {
    return (
      <OrgContext.Provider value={{ org, refresh }}>
        <Designer key={design.id} id={design.id!} />
      </OrgContext.Provider>
    );
  }

  let page: JSX.Element | null = documentPage(path);
  for (const [pattern, render] of page ? [] : ROUTES) {
    const params = match(pattern, path);
    if (params) {
      page = render(params);
      break;
    }
  }

  return (
    <OrgContext.Provider value={{ org, refresh }}>
      <div class="shell shell--app">
        <AppBar />
        <SampleBanner />
        <SidePanels path={path}>
          <main class="content" ref={main}><div class="content__page" key={saves}>{page ?? <NotFound />}</div></main>
        </SidePanels>
        {box?.show({ onSaved: () => setSaves((n) => n + 1), onClose: closeBox })}
      </div>
    </OrgContext.Provider>
  );
}
