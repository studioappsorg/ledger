/**
 * The side panels on wide screens, fixed to the left and right edges of the window. Left:
 * what needs doing, and the cash position. Right: about what's on screen (a document's
 * contact, a contact at a glance, recent entries and a tax calculator, or the matching help).
 * Each is resized by dragging its edge and folds away; both stay as you left them.
 */

import type { ComponentChildren } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import { api, type Doc, type Page, type Transaction } from './api';
import { KINDS, kindByPath } from './docs';
import { DropZone } from './inbox';
import { formatDay, useLabels, useMoney } from './org';
import { usePref } from './prefs';
import { Link } from './router';
import { Splitter, usePanelWidths } from './splitter';
import { Field, Loading, Select, useLoad } from './ui';

const isBool = (v: unknown): v is boolean => typeof v === 'boolean';

function Panel({ side, title, open, onToggle, children }: {
  side: 'left' | 'right';
  title: string;
  open: boolean;
  onToggle: () => void;
  children: ComponentChildren;
}) {
  const word = title.toLowerCase();
  return (
    <aside class={`side-panel side-panel--${side}${open ? '' : ' is-closed'}`} aria-label={title}>
      <div class="side-panel__head">
        {open && <h2 class="side-panel__title">{title}</h2>}
        <button
          type="button"
          class="side-panel__toggle"
          aria-expanded={open}
          title={open ? `Hide ${word}` : `Show ${word}`}
          aria-label={open ? `Hide ${word}` : `Show ${word}`}
          onClick={onToggle}
        >
          {side === 'left' ? (open ? '‹' : '›') : open ? '›' : '‹'}
        </button>
      </div>
      {open && <div class="side-panel__body">{children}</div>}
    </aside>
  );
}

// ---------------------------------------------------------------------------
// Left: needs doing

interface NeedsItem {
  key: string;
  tone: 'danger' | 'warning' | 'accent' | 'muted';
  title: string;
  detail?: string;
  amount?: string;
  href: string;
  items?: Array<{ id: string; label: string; amount: string; href: string }>;
}

interface NeedsDoingResult {
  items: NeedsItem[];
  cash: {
    accounts: Array<{ code: string; name: string; balance: string }>;
    month: { from: string; in: string; out: string };
  };
}

export function NeedsDoing({ compact = false }: { compact?: boolean }) {
  const money = useMoney();
  const words = useLabels();
  const [result] = useLoad(() => api<NeedsDoingResult>('/overview/needs-doing'));
  return (
    <Loading result={result}>
      {() => {
        const data = (result as { data: NeedsDoingResult }).data;
        const monthIn = Number(data.cash.month.in);
        const monthOut = Number(data.cash.month.out);
        const biggest = Math.max(monthIn, monthOut, 1);
        return (
          <div class="needs">
            {data.items.length === 0 ? (
              <p class="needs__clear">Nothing waiting. You're up to date.</p>
            ) : (
              <ul class="needs__list">
                {data.items.map((item) => (
                  <li key={item.key} class={`needs__item needs__item--${item.tone}`}>
                    <Link href={item.href} class="needs__link">
                      <span class="needs__title">{item.title}</span>
                      {item.amount && <span class="needs__amount">{money(item.amount)}</span>}
                    </Link>
                    {item.detail && <div class="needs__detail">{item.detail}</div>}
                    {!compact && item.items && item.items.length > 1 && (
                      <ul class="needs__sub">
                        {item.items.map((sub) => (
                          <li key={sub.id}>
                            <Link href={sub.href}>{sub.label}</Link>
                            <span>{money(sub.amount)}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {!compact && (
              <section class="cash">
                <h3>Cash</h3>
                <dl class="cash__accounts">
                  {data.cash.accounts.map((account) => (
                    <div key={account.code}>
                      <dt>{account.name}</dt>
                      <dd class={Number(account.balance) < 0 ? 'is-negative' : undefined}>{money(account.balance)}</dd>
                    </div>
                  ))}
                </dl>
                <div class="cash__month" aria-label="This month">
                  <div class="cash__bar">
                    <span>{words.moneyIn}</span>
                    <i style={{ width: `${(monthIn / biggest) * 100}%` }} class="cash__fill cash__fill--in" />
                    <b>{money(data.cash.month.in)}</b>
                  </div>
                  <div class="cash__bar">
                    <span>{words.moneyOut}</span>
                    <i style={{ width: `${(monthOut / biggest) * 100}%` }} class="cash__fill cash__fill--out" />
                    <b>{money(data.cash.month.out)}</b>
                  </div>
                  <small class="muted">Since {formatDay(data.cash.month.from)}</small>
                </div>
              </section>
            )}
          </div>
        );
      }}
    </Loading>
  );
}

// ---------------------------------------------------------------------------
// Right: about what's on screen

interface ContactSummary {
  owes_you: string;
  you_owe: string;
  invoiced_last_12_months: string;
  open_documents: Array<{ id: string; kind: string; number: string | null; date: string; due_date: string | null; status: string; amount: string }>;
  recent_payments: Array<{ id: string; direction: 'in' | 'out'; date: string; amount: string }>;
}

function ContactGlance({ contactId, name, exclude }: { contactId: string; name?: string; exclude?: string }) {
  const money = useMoney();
  const [result] = useLoad(() => api<ContactSummary>(`/contacts/${contactId}/summary`), [contactId]);
  return (
    <Loading result={result}>
      {() => {
        const s = (result as { data: ContactSummary }).data;
        const docs = s.open_documents.filter((d) => d.id !== exclude);
        return (
          <div class="glance">
            {name && (
              <h3>
                <Link href={`/contacts/${contactId}`}>{name}</Link>
              </h3>
            )}
            <dl class="glance__figures">
              {Number(s.owes_you) !== 0 && (
                <div><dt>Owes you</dt><dd>{money(s.owes_you)}</dd></div>
              )}
              {Number(s.you_owe) !== 0 && (
                <div><dt>You owe</dt><dd>{money(s.you_owe)}</dd></div>
              )}
              <div><dt>Invoiced, last 12 months</dt><dd>{money(s.invoiced_last_12_months)}</dd></div>
            </dl>
            {docs.length > 0 && (
              <>
                <h4>{exclude ? 'Their other open documents' : 'Open documents'}</h4>
                <ul class="glance__list">
                  {docs.map((d) => {
                    const kind = KINDS[d.kind as keyof typeof KINDS];
                    return (
                      <li key={d.id}>
                        <Link href={`/${kind.path}/${d.id}`}>{d.number ?? kind.one}</Link>
                        <span class="muted">{d.status}</span>
                        <span>{money(d.amount)}</span>
                      </li>
                    );
                  })}
                </ul>
              </>
            )}
            {s.recent_payments.length > 0 && (
              <>
                <h4>Recent payments</h4>
                <ul class="glance__list">
                  {s.recent_payments.map((p) => (
                    <li key={p.id}>
                      <span>{formatDay(p.date)}</span>
                      <span class="muted">{p.direction === 'in' ? 'received' : 'paid'}</span>
                      <span>{money(p.amount)}</span>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
        );
      }}
    </Loading>
  );
}

function DocumentContext({ kindPath, id }: { kindPath: string; id: string }) {
  const kind = kindByPath(kindPath)!;
  const [result] = useLoad(() => api<Doc>(`/${kind.path}/${id}`), [kind.path, id]);
  return (
    <Loading result={result}>
      {() => {
        const doc = (result as { data: Doc }).data;
        return <ContactGlance contactId={doc.contact.id} name={doc.contact.name} exclude={doc.id} />;
      }}
    </Loading>
  );
}

function RecentEntries({ direction }: { direction: 'in' | 'out' }) {
  const money = useMoney();
  const [result] = useLoad(
    () => api<Page<Transaction>>(`/transactions?direction=${direction}&limit=6`).then((r) => r.data.filter((t) => t.direction === direction)),
    [direction],
  );
  return (
    <Loading result={result}>
      {() => {
        const list = (result as { data: Transaction[] }).data;
        if (!list.length) return null;
        return (
          <div class="glance">
            <h4>Recent entries</h4>
            <ul class="glance__list">
              {list.map((t) => (
                <li key={t.id}>
                  <Link href={`/transactions/${t.id}`}>{t.contact?.name || t.description || t.lines[0]?.account.name}</Link>
                  <span class="muted">{formatDay(t.date)}</span>
                  <span>{money(t.total)}</span>
                </li>
              ))}
            </ul>
          </div>
        );
      }}
    </Loading>
  );
}

interface TaxCode { code: string; name: string }
interface Calculated { net: string; tax: string; total: string; taxes: Array<{ name: string; rate: string; amount: string }> }

/** Work out the tax on an amount, either way round. Nothing is saved. */
function TaxCalculator() {
  const money = useMoney();
  const words = useLabels();
  const [codes] = useLoad(() => api<{ data: TaxCode[] }>('/tax/codes').then((r) => r.data));
  const [code, setCode] = useState('');
  const [amount, setAmount] = useState('');
  const [inclusive, setInclusive] = useState('true');
  const [answer, setAnswer] = useState<Calculated | null>(null);
  const valid = /^\d+(\.\d{1,2})?$/.test(amount.trim());

  const work = async (nextCode: string, nextAmount: string, nextInclusive: string) => {
    if (!/^\d+(\.\d{1,2})?$/.test(nextAmount.trim()) || !nextCode) {
      setAnswer(null);
      return;
    }
    try {
      setAnswer(
        await api<Calculated>('/tax/calculate', 'POST', {
          tax_code: nextCode,
          amount: nextAmount.trim(),
          inclusive: nextInclusive === 'true',
          date: new Date().toISOString().slice(0, 10),
        }),
      );
    } catch {
      setAnswer(null);
    }
  };

  return (
    <Loading result={codes}>
      {() => {
        const list = (codes as { data: TaxCode[] }).data;
        const chosen = code || list[0]?.code || '';
        if (!list.length) return null;
        return (
          <div class="glance calculator">
            <h4>{words.tax} calculator</h4>
            <Select
              label="Tax code"
              value={chosen}
              onValue={(v) => {
                setCode(v);
                void work(v, amount, inclusive);
              }}
              options={list.map((c) => [c.code, c.name])}
            />
            <div class="calculator__row">
              <Field
                label="Amount"
                value={amount}
                onValue={(v) => {
                  setAmount(v);
                  void work(chosen, v, inclusive);
                }}
              />
              <Select
                label="It"
                value={inclusive}
                onValue={(v) => {
                  setInclusive(v);
                  void work(chosen, amount, v);
                }}
                options={[['true', `includes ${words.tax}`], ['false', `excludes ${words.tax}`]]}
              />
            </div>
            {valid && answer && (
              <dl class="glance__figures">
                <div><dt>Before tax</dt><dd>{money(answer.net)}</dd></div>
                {answer.taxes.map((t) => (
                  <div key={t.name}><dt>{t.name} {Number(t.rate)}%</dt><dd>{money(t.amount)}</dd></div>
                ))}
                <div class="is-total"><dt>Total</dt><dd>{money(answer.total)}</dd></div>
              </dl>
            )}
          </div>
        );
      }}
    </Loading>
  );
}

const SECTION_HELP: Array<[RegExp, string, string]> = [
  [/^\/bank/, 'Matching the bank', 'Import a statement, then deal with each line: accept the suggested match, pay an invoice or bill from it, record it, or ignore it. Make a rule for lines that repeat, like bank fees.'],
  [/^\/reports\/tax/, 'The return', 'These are the figures for each box. Enter them on the return, then lock the period in Settings so they can\'t change.'],
  [/^\/reports\/year-end/, 'The year end', 'Match the bank up to the year end, enter closing stock if you sell goods, send your accountant the files, then lock the year.'],
  [/^\/reports/, 'Reports', 'Every report works from the same books, so they always agree. Download any of them for your accountant from "For your accountant".'],
  [/^\/(quotes|invoices|credit-notes)/, 'Sales', 'Quotes become invoices with one click. Approve an invoice to number it and send it; record payments against it when the money arrives.'],
  [/^\/(bills|supplier-credits)/, 'Purchases', 'Enter a supplier\'s bill when it arrives and pay it later. Attach their PDF so it\'s with the bill.'],
  [/^\/contacts/, 'Contacts', 'Customers and suppliers. Open one to see what they owe you, or you owe them.'],
  [/^\/items/, 'Items', 'Things you sell or buy often, with their price, account and tax code, so invoices fill themselves in.'],
  [/^\/settings/, 'Settings', 'Lock a period once its return is filed. Owners can add logins and start new sets of books here.'],
];

function SectionHelp({ path }: { path: string }) {
  const found = SECTION_HELP.find(([pattern]) => pattern.test(path));
  if (!found) return null;
  return (
    <div class="glance">
      <h4>{found[1]}</h4>
      <p class="small">{found[2]}</p>
      <p class="small"><Link href="/help">More help</Link></p>
    </div>
  );
}

/** Needs doing, which also takes receipts dropped on it (they go to the inbox). */
function NeedsDoingWithDrop({ path }: { path: string }) {
  const [version, setVersion] = useState(0);
  return (
    <>
      <NeedsDoing key={`${path}-${version}`} />
      <DropZone compact onAdded={() => setVersion((v) => v + 1)} />
    </>
  );
}

function contextTitle(path: string): string {
  const parts = path.split('/').filter(Boolean);
  if (parts.length === 2 && kindByPath(parts[0]!) && parts[1] !== 'new') return 'Contact';
  if (parts[0] === 'contacts' && parts[1]) return 'At a glance';
  return 'Handy';
}

function ContextBody({ path }: { path: string }) {
  const parts = path.split('/').filter(Boolean);
  const first = parts[0] ?? '';
  if (parts.length === 2 && kindByPath(first) && parts[1] !== 'new') {
    return <DocumentContext key={path} kindPath={first} id={parts[1]!} />;
  }
  if (first === 'contacts' && parts[1]) return <ContactGlance key={parts[1]} contactId={parts[1]} />;
  return (
    <>
      {(first === 'money-in' || first === 'money-out') && <RecentEntries direction={first === 'money-in' ? 'in' : 'out'} />}
      <TaxCalculator />
      <SectionHelp path={path} />
    </>
  );
}

const WIDE = '(min-width: 1400px)';

/** Whether there's room for the panels; follows the window as it's resized. */
function useWide(): boolean {
  const [wide, setWide] = useState(() => window.matchMedia(WIDE).matches);
  useEffect(() => {
    const query = window.matchMedia(WIDE);
    const changed = () => setWide(query.matches);
    query.addEventListener('change', changed);
    return () => query.removeEventListener('change', changed);
  }, []);
  return wide;
}

/** Keeps --bar-height in step with the app bar, so the panels fill the window below it. */
function useBarHeight(): void {
  useEffect(() => {
    const bar = document.querySelector<HTMLElement>('.app-bar');
    if (!bar) return;
    const set = () => document.documentElement.style.setProperty('--bar-height', `${bar.offsetHeight}px`);
    set();
    const watch = new ResizeObserver(set);
    watch.observe(bar);
    return () => watch.disconnect();
  }, []);
}

export function SidePanels({ path, children }: { path: string; children: ComponentChildren }) {
  const wide = useWide();
  const workspace = useRef<HTMLDivElement>(null);
  const { widths, resize } = usePanelWidths(workspace);
  const [leftOpen, setLeftOpen] = usePref<boolean>('panel_left', true, isBool);
  const [rightOpen, setRightOpen] = usePref<boolean>('panel_right', true, isBool);
  useBarHeight();
  if (!wide) return <>{children}</>;
  const left = leftOpen ? `${widths.left}px` : '40px';
  const right = rightOpen ? `${widths.right}px` : '40px';
  return (
    <div class="workspace" ref={workspace} style={`--left: ${left}; --right: ${right}`}>
      <Panel side="left" title="Needs doing" open={leftOpen} onToggle={() => setLeftOpen(!leftOpen)}>
        <NeedsDoingWithDrop path={path} />
      </Panel>
      {leftOpen ? (
        <Splitter side="left" width={widths.left} onResize={(w) => resize('left', w)} label="Resize the needs doing panel" />
      ) : <span class="splitter-gap" />}
      {children}
      {rightOpen ? (
        <Splitter side="right" width={widths.right} onResize={(w) => resize('right', w)} label="Resize the right panel" />
      ) : <span class="splitter-gap" />}
      <Panel side="right" title={contextTitle(path)} open={rightOpen} onToggle={() => setRightOpen(!rightOpen)}>
        <ContextBody path={path} />
      </Panel>
    </div>
  );
}
