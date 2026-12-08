/**
 * What goes in the two side panels. Left: what needs doing, and the cash position. Right: how to
 * use what's on screen, or the contact it's about, with a tax calculator.
 */

import { HowToPanel } from './howto';
import type { ComponentChildren } from 'preact';
import { Workspace } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, type Doc, type Page, type Transaction } from './api';
import { KINDS, kindByPath } from './docs';
import { DropZone } from './inbox';
import { formatDay, useLabels, useMoney } from './org';
import { Link } from './router';
import { Field, Loading, Select, useLoad, type Loaded } from './ui';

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

function NeedsDoing({ result }: { result: Loaded<NeedsDoingResult> }) {
  const money = useMoney();
  const words = useLabels();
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
                    {item.items && item.items.length > 1 && (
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

function contextTitle(path: string): string {
  const parts = path.split('/').filter(Boolean);
  if (parts.length === 2 && kindByPath(parts[0]!) && parts[1] !== 'new') return 'Contact';
  if (parts[0] === 'contacts' && parts[1]) return 'At a glance';
  return 'How to';
}

/** Under what's on screen, with its own heading. */
function HowToBelow({ path }: { path: string }) {
  return <div class="glance"><h4>How to</h4><HowToPanel path={path} /></div>;
}

function ContextBody({ path }: { path: string }) {
  const parts = path.split('/').filter(Boolean);
  const first = parts[0] ?? '';
  if (parts.length === 2 && kindByPath(first) && parts[1] !== 'new') {
    return <><DocumentContext key={path} kindPath={first} id={parts[1]!} /><HowToBelow path={path} /></>;
  }
  if (first === 'contacts' && parts[1]) return <><ContactGlance key={parts[1]} contactId={parts[1]} /><HowToBelow path={path} /></>;
  return (
    <>
      <HowToPanel path={path} />
      {(first === 'money-in' || first === 'money-out') && <RecentEntries direction={first === 'money-in' ? 'in' : 'out'} />}
      <TaxCalculator />
    </>
  );
}

/** Every screen's two panels (the kit's): beside the page where there's room, otherwise opened
 * from the toolbar. */
export function SidePanels({ path, children }: { path: string; children: ComponentChildren }) {
  const [needs, reload] = useLoad(() => api<NeedsDoingResult>('/overview/needs-doing'));
  useEffect(() => reload(), [path]);
  return (
    <Workspace
      left={{
        title: 'Needs doing',
        count: needs.state === 'ready' ? needs.data.items.length : 0,
        body: <><NeedsDoing result={needs} /><DropZone compact onAdded={reload} /></>,
      }}
      right={{ title: contextTitle(path), body: <ContextBody path={path} /> }}
    >
      {children}
    </Workspace>
  );
}
