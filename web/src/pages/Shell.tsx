import { SampleBanner } from '../entities';
import { RepeatDetail, RepeatingList } from '../repeating';
import { Overdue } from '../chasing';
/**
 * The signed-in layout. Loads the organisation first: until it has been set up from a
 * country pack, the setup questions are all there is. After that, the app bar across
 * the top and the current screen below.
 */

import { Opening } from './Opening';
import type { JSX } from 'preact';
import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { api, type Organisation } from '../api';
import { kindByPath, type KindInfo } from '../docs';
import { NoBooks } from '../entities';
import { AppBar } from '../nav';
import { SidePanels } from '../panels';
import { useSession } from '../session';
import { OrgContext } from '../org';
import { match, usePath } from '../router';
import { describe, Notice } from '../ui';
import { Account } from './Account';
import { Help } from './Help';
import { Accounts } from './Accounts';
import { ContactDetail } from './ContactDetail';
import { Bank } from './Bank';
import { Contacts } from './Contacts';
import { DocumentDetail } from './DocumentDetail';
import { DocumentEditor } from './DocumentEditor';
import { Purchases, Sales } from './Documents';
import { Designer } from './Designer';
import { Designs } from './Designs';
import { Home } from './Home';
import { Inbox } from './Inbox';
import { Items } from './Items';
import { NotFound } from './NotFound';
import { Reports } from './Reports';
import { SettingsPage } from './Settings';
import { TransactionDetail } from './TransactionDetail';
import { TransactionForm } from './TransactionForm';
import { Transactions } from './Transactions';
import { Users } from './Users';
import { Welcome } from './Welcome';

type Params = Record<string, string>;

/** Exact patterns, most specific first. */
const ROUTES: Array<[string, (p: Params) => JSX.Element]> = [
  ['/', () => <Home />],
  ['/money-in', () => <Transactions direction="in" />],
  ['/money-in/new', () => <TransactionForm direction="in" />],
  ['/money-out', () => <Transactions direction="out" />],
  ['/money-out/new', () => <TransactionForm direction="out" />],
  ['/transactions/:id', (p) => <TransactionDetail key={p.id} id={p.id!} />],
  ['/contacts', () => <Contacts />],
  ['/contacts/:id', (p) => <ContactDetail key={p.id} id={p.id!} />],
  ['/items', () => <Items />],
  ['/reports', () => <Reports />],
  ['/reports/:tab', () => <Reports />],
  ['/bank', () => <Bank />],
  ['/inbox', () => <Inbox />],
  ['/settings', () => <SettingsPage />],
  ['/settings/accounts', () => <Accounts />],
  ['/settings/users', () => <Users />],
  ['/settings/designs', () => <Designs />],
  ['/settings/opening-balances', () => <Opening />],
  ['/overdue', () => <Overdue />],
  ['/repeating-invoices', () => <RepeatingList key="invoice" kind="invoice" />],
  ['/repeating-bills', () => <RepeatingList key="bill" kind="bill" />],
  ['/repeating/:id', (p) => <RepeatDetail key={p.id} id={p.id!} />],
  ['/account', () => <Account />],
  ['/help', () => <Help />],
];

/** /invoices, /invoices/new, /invoices/:id, /invoices/:id/edit, and the same for every kind. */
function documentPage(path: string): JSX.Element | null {
  const parts = path.split('/').filter(Boolean);
  const kind: KindInfo | null = parts[0] ? kindByPath(parts[0]) : null;
  if (!kind) return null;
  const related = new URLSearchParams(location.search).get('for') ?? undefined;
  if (parts.length === 1) return kind.side === 'sale' ? <Sales key={kind.kind} kind={kind} /> : purchasesPage(kind);
  if (parts.length === 2 && parts[1] === 'new') return <DocumentEditor key={`${kind.kind}-new`} kind={kind} relatedTo={related} />;
  if (parts.length === 2) return <DocumentDetail key={parts[1]} kind={kind} id={parts[1]!} />;
  if (parts.length === 3 && parts[2] === 'edit') return <DocumentEditor key={`${parts[1]}-edit`} kind={kind} id={parts[1]!} />;
  return null;
}

function purchasesPage(kind: KindInfo): JSX.Element {
  return <Purchases key={kind.kind} kind={kind} />;
}

export function Shell() {
  const { session } = useSession();
  if (!session.entity_id) return <NoBooks />;
  return <Books />;
}

function Books() {
  const path = usePath();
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
      <div class="shell">
        <AppBar />
        <SampleBanner />
        <SidePanels path={path}>
          <main class="content" ref={main}><div class="content__page">{page ?? <NotFound />}</div></main>
        </SidePanels>
      </div>
    </OrgContext.Provider>
  );
}
