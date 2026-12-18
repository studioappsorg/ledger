/**
 * The design editor: a page on screen with blocks you drag into place. Blocks on the left,
 * the page in the middle, the selected block's settings on the right. Changes save a moment
 * after you make them; "Preview PDF" shows exactly what customers will get.
 */

import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { toCss } from '@studioapps/ui';
import { api, postForBlob, titleProblem, uploadForm, type DocumentTitles } from '../api';
import { Brand } from '../nav';
import { useOrg } from '../org';
import { Link, navigate, onLeave } from '../router';
import { Button, Notice, describe, useLoad } from '../ui';
import type { BlockData, BlockStyle, ItemColumn, LayoutDefinition, LayoutSummary, PageSettings } from './Designs';
import { BASE } from '../studio';

const SAVE_DELAY_MS = 900;
const PAGE_MM: Record<string, [number, number]> = { A4: [210, 297], Letter: [215.9, 279.4] };
const PT_TO_MM = 0.3528;

const BLOCK_TYPES: Array<[string, string, Partial<BlockData>]> = [
  ['text', 'Text', { w: 80, h: 10, text: 'Your text. Fields like {document.due_date} are filled in.' }],
  ['title', 'Title', { w: 80, h: 10, style: { size: 18, bold: true, italic: false, align: 'L' } }],
  ['business', 'Your details', { w: 90, h: 32, show_name: true, name_size: 15, style: { size: 9.5, bold: false, italic: false, align: 'L' } }],
  ['customer', 'Customer', { w: 90, h: 26, heading: 'Bill to' }],
  ['facts', 'Number and dates', { w: 74, h: 24, rows: ['number', 'date', 'due_date', 'expiry_date', 'reference'], style: { size: 9.5, bold: false, italic: false, align: 'R' } }],
  ['items', 'Items table', { w: 174, h: 40 }],
  ['totals', 'Totals', { w: 87, h: 30, anchor: 'after_items' }],
  ['notes', 'Notes', { w: 174, h: 12, heading: 'Notes', anchor: 'after_items' }],
  ['payment', 'How to pay', { w: 174, h: 12, heading: 'How to pay', anchor: 'after_items' }],
  ['image', 'Image or logo', { w: 40, h: 24 }],
  ['line', 'Line', { w: 174, h: 1, thickness: 0.3 }],
  ['rect', 'Box', { w: 60, h: 30, fill: '#e8f2ef' }],
];

const TYPE_NAMES = Object.fromEntries(BLOCK_TYPES.map(([type, name]) => [type, name]));

const DEFAULT_STYLE: BlockStyle = { size: 10, bold: false, italic: false, align: 'L' };
const DEFAULT_COLUMNS: ItemColumn[] = [
  { key: 'description', label: 'Description', width: 46 },
  { key: 'quantity', label: 'Qty', width: 10 },
  { key: 'unit_price', label: 'Price', width: 16 },
  { key: 'tax_code', label: 'Tax', width: 10 },
  { key: 'amount', label: 'Amount', width: 18 },
];
const COLUMN_WORDS: Record<string, string> = {
  description: 'Description', quantity: 'Quantity', unit_price: 'Price', tax_code: 'Tax code', amount: 'Amount', account: 'Account',
};
const FACT_WORDS: Record<string, string> = {
  number: 'Number', date: 'Date', due_date: 'Due date', expiry_date: 'Valid until (quotes)', reference: 'Reference',
};

type SaveState = 'saved' | 'pending' | 'saving' | 'error';

function round(value: number): number {
  return Math.round(value * 2) / 2; // half-millimetre steps
}

function withDefaults(block: Partial<BlockData> & { id: string; type: string }): BlockData {
  return {
    x: 18, y: 18, w: 60, h: 10, anchor: 'page',
    ...block,
    style: { ...DEFAULT_STYLE, ...(block.style ?? {}) },
  } as BlockData;
}

export function Designer({ id }: { id: string }) {
  const [initial, setInitial] = useState<{ layout: LayoutSummary; fields: string[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    Promise.all([api<LayoutSummary>(`/layouts/${id}`), api<{ fields: string[] }>('/layouts')])
      .then(([layout, list]) => setInitial({ layout, fields: list.fields }))
      .catch((e: unknown) => setError(describe(e)));
  }, [id]);
  if (error) return <main class="auth"><Notice tone="error">{error}</Notice></main>;
  if (!initial) return null;
  return <Editor initial={initial.layout} fields={initial.fields} />;
}

function Editor({ initial, fields }: { initial: LayoutSummary; fields: string[] }) {
  const [name, setName] = useState(initial.name);
  const [layout, setLayout] = useState<LayoutDefinition>(() => ({
    ...initial.definition,
    blocks: initial.definition.blocks.map((b) => withDefaults(b)),
  }));
  const [selected, setSelected] = useState<string | null>(null);
  const [envelope, setEnvelope] = useState(false);
  const [saveState, setSaveState] = useState<SaveState>('saved');
  const [saveError, setSaveError] = useState<string | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const first = useRef(true);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const save = useCallback(async () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    setSaveState('saving');
    try {
      await api(`/layouts/${initial.id}`, 'PUT', { name: name.trim() || 'My design', definition: layout });
      setSaveState('saved');
      setSaveError(null);
    } catch (e) {
      setSaveState('error');
      setSaveError(describe(e));
      throw e;
    }
  }, [layout, name, initial.id]);

  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    setSaveState('pending');
    timer.current = setTimeout(() => void save().catch(() => undefined), SAVE_DELAY_MS);
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [save]);

  const pending = useRef({ save, waiting: false });
  pending.current = { save, waiting: saveState === 'pending' || saveState === 'saving' };
  useEffect(() => {
    const remove = onLeave(() => (pending.current.waiting ? pending.current.save() : undefined));
    const warn = (event: BeforeUnloadEvent) => {
      if (pending.current.waiting) event.preventDefault();
    };
    window.addEventListener('beforeunload', warn);
    return () => {
      remove();
      window.removeEventListener('beforeunload', warn);
    };
  }, []);

  const block = layout.blocks.find((b) => b.id === selected) ?? null;

  const change = (id: string, patch: Partial<BlockData>) =>
    setLayout((current) => ({ ...current, blocks: current.blocks.map((b) => (b.id === id ? { ...b, ...patch } : b)) }));
  const changePage = (patch: Partial<PageSettings>) => setLayout((current) => ({ ...current, page: { ...current.page, ...patch } }));

  const add = (type: string) => {
    const preset = BLOCK_TYPES.find(([t]) => t === type)?.[2] ?? {};
    const id = `${type}-${Math.random().toString(36).slice(2, 7)}`;
    const margin = layout.page.margin;
    const made = withDefaults({ id, type, x: margin, y: preset.anchor === 'after_items' ? 4 : margin + 10, ...preset, ...(type === 'items' ? { columns: DEFAULT_COLUMNS } : {}) });
    setLayout((current) => ({ ...current, blocks: [...current.blocks, made] }));
    setSelected(id);
  };
  const remove = (id: string) => {
    setLayout((current) => ({ ...current, blocks: current.blocks.filter((b) => b.id !== id) }));
    setSelected(null);
  };
  const reorder = (id: string, step: number) =>
    setLayout((current) => {
      const blocks = [...current.blocks];
      const index = blocks.findIndex((b) => b.id === id);
      const target = index + step;
      if (index < 0 || target < 0 || target >= blocks.length) return current;
      [blocks[index], blocks[target]] = [blocks[target]!, blocks[index]!];
      return { ...current, blocks };
    });

  // Arrow keys nudge the selected block (Shift for 5mm); Delete removes it.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      if (!block || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return;
      const step = event.shiftKey ? 5 : 0.5;
      const moves: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
      if (moves[event.key]) {
        event.preventDefault();
        const [dx, dy] = moves[event.key]!;
        change(block.id, { x: round(block.x + dx), y: round(block.y + dy) });
      } else if (event.key === 'Delete' || event.key === 'Backspace') {
        event.preventDefault();
        remove(block.id);
      } else if (event.key === 'Escape') {
        setSelected(null);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [block]);

  const showPreview = async () => {
    try {
      const blob = await postForBlob('/layouts/preview', { definition: layout, kind: 'invoice' });
      setPreview(URL.createObjectURL(blob));
    } catch (e) {
      setSaveError(describe(e));
    }
  };

  return (
    <div class="designer">
      <header class="designer__bar">
        <Brand link />
        <Link href="/settings/designs" class="designer__back">← Designs</Link>
        <input class="designer__name" aria-label="Design name" value={name} onInput={(e) => setName(e.currentTarget.value)} />
        <span class={`designer__state designer__state--${saveState}`}>
          {{ saved: 'Saved', pending: 'Changes…', saving: 'Saving…', error: 'Not saved' }[saveState]}
        </span>
        <label class="check small">
          <input type="checkbox" checked={envelope} onChange={(e) => setEnvelope(e.currentTarget.checked)} />
          <span>Window envelope guide</span>
        </label>
        <Button onClick={() => void showPreview()}>Preview PDF</Button>
        <Button variant="primary" onClick={() => void save().then(() => navigate('/settings/designs')).catch(() => undefined)}>Done</Button>
      </header>
      {saveError && <div class="designer__notice"><Notice tone="error">{saveError}</Notice></div>}
      <div class="designer__body">
        <aside class="designer__left" aria-label="Blocks">
          <h2>Add</h2>
          <div class="designer__add">
            {BLOCK_TYPES.map(([type, label]) => (
              <button key={type} type="button" class="btn" onClick={() => add(type)}>{label}</button>
            ))}
          </div>
          <h2>On the page</h2>
          <ol class="designer__list">
            {layout.blocks.map((b) => (
              <li key={b.id} class={b.id === selected ? 'is-selected' : undefined}>
                <button type="button" onClick={() => setSelected(b.id)}>
                  {TYPE_NAMES[b.type] ?? b.type}
                  {b.type === 'text' && b.text ? <small> {b.text.slice(0, 24)}</small> : null}
                  {b.anchor === 'after_items' ? <small class="muted"> · after items</small> : null}
                </button>
              </li>
            ))}
          </ol>
        </aside>
        <main class="designer__canvas" onClick={() => setSelected(null)}>
          <PageCanvas layout={layout} selected={selected} envelope={envelope} onSelect={setSelected} onChange={change} />
        </main>
        <aside class="designer__right" aria-label="Settings">
          {block ? (
            <BlockInspector
              key={block.id}
              block={block}
              fields={fields}
              layoutId={initial.id}
              onChange={(patch) => change(block.id, patch)}
              onRemove={() => remove(block.id)}
              onMove={(step) => reorder(block.id, step)}
            />
          ) : (
            <PageInspector page={layout.page} onChange={changePage} />
          )}
        </aside>
      </div>
      {preview && (
        <div class="designer__preview" role="dialog" aria-label="Preview" onClick={() => setPreview(null)}>
          <div class="designer__preview-box" onClick={(e) => e.stopPropagation()}>
            <div class="designer__preview-bar">
              <strong>Preview, with a made-up invoice</strong>
              <Button onClick={() => setPreview(null)}>Close</Button>
            </div>
            <iframe src={preview} title="Preview" />
          </div>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// The page

function PageCanvas({ layout, selected, envelope, onSelect, onChange }: {
  layout: LayoutDefinition;
  selected: string | null;
  envelope: boolean;
  onSelect: (id: string) => void;
  onChange: (id: string, patch: Partial<BlockData>) => void;
}) {
  const [pageW, pageH] = PAGE_MM[layout.page.size] ?? PAGE_MM.A4!;
  const holder = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(3);
  useEffect(() => {
    const fit = () => {
      const width = holder.current?.parentElement?.clientWidth ?? 700;
      setScale(Math.max(2, Math.min(4.2, (width - 48) / pageW)));
    };
    fit();
    window.addEventListener('resize', fit);
    return () => window.removeEventListener('resize', fit);
  }, [pageW]);

  const items = layout.blocks.find((b) => b.type === 'items');
  const itemsEnd = items ? items.y + items.h : layout.page.margin + 120;
  const top = (b: BlockData) => (b.anchor === 'after_items' ? itemsEnd + b.y : b.y);

  const drag = (event: PointerEvent, b: BlockData, mode: 'move' | 'resize') => {
    event.stopPropagation();
    event.preventDefault();
    onSelect(b.id);
    const startX = event.clientX;
    const startY = event.clientY;
    const origin = { x: b.x, y: b.y, w: b.w, h: b.h };
    const target = event.currentTarget as HTMLElement;
    target.setPointerCapture(event.pointerId);
    const move = (e: PointerEvent) => {
      const dx = toCss(e.clientX - startX) / scale;
      const dy = toCss(e.clientY - startY) / scale;
      if (mode === 'move') onChange(b.id, { x: round(origin.x + dx), y: round(origin.y + dy) });
      else onChange(b.id, { w: Math.max(2, round(origin.w + dx)), h: Math.max(0, round(origin.h + dy)) });
    };
    const up = () => {
      target.removeEventListener('pointermove', move);
      target.removeEventListener('pointerup', up);
    };
    target.addEventListener('pointermove', move);
    target.addEventListener('pointerup', up);
  };

  const px = (mm: number) => `${mm * scale}px`;
  const margin = layout.page.margin;
  return (
    <div ref={holder} class="design-page" style={{ width: px(pageW), height: px(pageH), fontFamily: fontFor(layout.page.font) }}>
      <div class="design-page__margin" style={{ left: px(margin), top: px(margin), right: px(margin), bottom: px(margin) }} />
      {items && (
        <div class="design-page__items-end" style={{ top: px(itemsEnd) }}>
          <span>End of the items table: blocks below move with it</span>
        </div>
      )}
      {envelope && (
        <div class="design-page__envelope" style={{ left: px(20), top: px(45), width: px(95), height: px(40) }}>
          <span>Typical window envelope (check yours)</span>
        </div>
      )}
      {layout.blocks.map((b) => (
        <div
          key={b.id}
          class={`design-block design-block--${b.type}${b.id === selected ? ' is-selected' : ''}`}
          style={{ left: px(b.x), top: px(top(b)), width: px(b.w), minHeight: px(Math.max(b.h, 2)) }}
          onPointerDown={(e) => drag(e as unknown as PointerEvent, b, 'move')}
          onClick={(e) => e.stopPropagation()}
          title={TYPE_NAMES[b.type]}
        >
          <BlockSample block={b} page={layout.page} scale={scale} />
          {b.id === selected && (
            <span class="design-block__resize" onPointerDown={(e) => drag(e as unknown as PointerEvent, b, 'resize')} aria-hidden="true" />
          )}
        </div>
      ))}
    </div>
  );
}

/** Text with its {fields} filled in from your details and a made-up invoice. */
function fillExamples(text: string, org: ReturnType<typeof useOrg>['org']): string {
  const examples: Record<string, string> = {
    'document.title': org.document_titles.invoice ?? 'Invoice',
    'document.number': 'INV-0042', 'document.date': '16 Nov 2026', 'document.due_date': '30 Nov 2026',
    'document.expiry_date': '16 Dec 2026', 'document.reference': 'PO 1234', 'document.subtotal': '1,800.00',
    'document.tax': '180.00', 'document.total': '1,980.00', 'document.balance': '1,980.00',
    'business.name': org.name, 'business.address': org.address, 'business.number': org.business_number,
    'business.email': org.email, 'business.phone': org.phone, 'customer.name': 'A customer',
    'customer.address': '1 Example Street', 'customer.email': 'customer@example.com',
    currency: org.currency, tax_name: org.labels.tax,
  };
  return text.replace(/\{([a-z_.]+)\}/g, (whole, key: string) => examples[key] ?? whole);
}

function fontFor(font: string): string {
  return font === 'Times' ? 'Times New Roman, serif' : font === 'Courier' ? 'Courier New, monospace' : 'Helvetica, Arial, sans-serif';
}

/** Roughly what a block will look like, with your details and made-up figures. */
function BlockSample({ block, page, scale }: { block: BlockData; page: PageSettings; scale: number }) {
  const { org } = useOrg();
  const style = block.style;
  const size = (points: number) => `${points * PT_TO_MM * scale}px`;
  const css = {
    fontSize: size(style.size),
    fontWeight: style.bold ? 700 : 400,
    fontStyle: style.italic ? 'italic' : 'normal',
    textAlign: ({ L: 'left', C: 'center', R: 'right' } as const)[style.align],
    color: style.colour ?? page.ink,
    lineHeight: 1.35,
  };
  const muted = { color: page.muted };
  switch (block.type) {
    case 'text':
      return <div style={css} class="design-block__text">{fillExamples(block.text ?? '', org)}</div>;
    case 'title':
      return <div style={{ ...css, color: style.colour ?? page.accent }}>{block.text ? fillExamples(block.text, org) : (org.document_titles.invoice ?? 'Invoice')}</div>;
    case 'business':
      return (
        <div style={css}>
          {block.show_name !== false && <div style={{ fontSize: size(block.name_size ?? 15), fontWeight: 700, color: style.colour ?? page.ink }}>{org.name}</div>}
          <div style={muted}>
            {[...org.address.split('\n'), org.business_number && `${org.labels.number} ${org.business_number}`, org.email, org.phone]
              .filter(Boolean)
              .map((line, i) => <div key={i}>{line}</div>)}
          </div>
        </div>
      );
    case 'customer':
      return (
        <div style={css}>
          <div style={{ ...muted, fontWeight: 700, fontSize: size(style.size * 0.85) }}>{(block.heading || 'Bill to').toUpperCase()}</div>
          <div>A customer</div><div>1 Example Street</div><div>Sometown</div>
        </div>
      );
    case 'facts':
      return (
        <div style={css}>
          {(block.rows ?? []).map((row) => (
            <div key={row} class="design-block__fact">
              <span style={muted}>{FACT_WORDS[row]?.replace(' (quotes)', '')}</span>
              <span>{row === 'number' ? 'INV-0042' : row === 'reference' ? 'PO 1234' : '16 Nov 2026'}</span>
            </div>
          ))}
        </div>
      );
    case 'items': {
      const columns = block.columns ?? DEFAULT_COLUMNS;
      const total = columns.reduce((sum, c) => sum + c.width, 0) || 1;
      const grid = columns.map((c) => `${(c.width / total) * 100}%`).join(' ');
      const sample: Record<string, string[]> = {
        description: ['Design and setup', 'Monthly support', 'Travel'],
        quantity: ['1', '3', '1'], unit_price: ['1,200.00', '150.00', '150.00'], tax_code: ['GST', 'GST', 'GST'],
        amount: ['1,200.00', '450.00', '150.00'], account: ['Services income', 'Services income', 'Travel'],
      };
      return (
        <div style={{ ...css, fontSize: size(style.size) }} class="design-items">
          <div class="design-items__row design-items__head" style={{ gridTemplateColumns: grid, background: block.header_fill ?? 'transparent', ...muted, fontSize: size(style.size * 0.85) }}>
            {columns.map((c) => <span key={c.key} class={c.key === 'description' || c.key === 'account' ? '' : 'num'}>{(c.label || c.key).toUpperCase()}</span>)}
          </div>
          {[0, 1, 2].map((row) => (
            <div key={row} class="design-items__row" style={{ gridTemplateColumns: grid, background: block.stripes && row === 1 ? '#f6f8fa' : 'transparent', borderColor: page.rule }}>
              {columns.map((c) => <span key={c.key} class={c.key === 'description' || c.key === 'account' ? '' : 'num'}>{sample[c.key]?.[row]}</span>)}
            </div>
          ))}
        </div>
      );
    }
    case 'totals':
      return (
        <div style={css} class="design-totals">
          {[['Subtotal', '1,800.00'], ['GST', '180.00'], [`Total ${org.currency}`, '1,980.00']].map(([label, value], i) => (
            <div key={label} style={i === 2 ? { fontWeight: 700 } : undefined}>
              <span style={i === 2 ? undefined : muted}>{label}</span><span>{value}</span>
            </div>
          ))}
        </div>
      );
    case 'notes':
    case 'payment':
      return (
        <div style={css}>
          <div style={{ ...muted, fontWeight: 700, fontSize: size(style.size * 0.85) }}>{(block.heading || '').toUpperCase()}</div>
          <div>{block.type === 'payment' ? (org.payment_details || 'Your bank details, from Settings') : 'Notes on the document'}</div>
        </div>
      );
    case 'image':
      return block.attachment_id ? (
        <img src={`${BASE}/api/v1/attachments/${block.attachment_id}/file?inline=true`} alt="" class="design-block__image" style={{ height: `${block.h * scale}px` }} />
      ) : (
        <div class="design-block__placeholder" style={{ height: `${block.h * scale}px` }}>Image: choose a file →</div>
      );
    case 'line':
      return <div style={{ borderTop: `${Math.max(1, (block.thickness ?? 0.3) * scale)}px solid ${block.colour ?? page.rule}`, marginTop: '1px' }} />;
    case 'rect':
      return <div style={{ height: `${block.h * scale}px`, background: block.fill ?? 'transparent', border: block.border ? `1px solid ${block.border}` : undefined }} />;
    default:
      return null;
  }
}

// ---------------------------------------------------------------------------
// Settings on the right

function Num({ label, value, onValue, step = 0.5 }: { label: string; value: number; onValue: (v: number) => void; step?: number }) {
  return (
    <label class="field field--small">
      <span>{label}</span>
      <input type="number" step={step} value={value} onInput={(e) => {
        const next = Number(e.currentTarget.value);
        if (!Number.isNaN(next)) onValue(next);
      }} />
    </label>
  );
}

function Colour({ label, value, fallback, onValue, optional = true }: { label: string; value?: string; fallback: string; onValue: (v: string | undefined) => void; optional?: boolean }) {
  return (
    <label class="field field--small field--colour">
      <span>{label}</span>
      <span class="colour-row">
        <input type="color" value={value ?? fallback} onInput={(e) => onValue(e.currentTarget.value)} />
        {optional && value && <button type="button" class="link-button small" onClick={() => onValue(undefined)}>Default</button>}
      </span>
    </label>
  );
}

function BlockInspector({ block, fields, layoutId, onChange, onRemove, onMove }: {
  block: BlockData;
  fields: string[];
  layoutId: string;
  onChange: (patch: Partial<BlockData>) => void;
  onRemove: () => void;
  onMove: (step: number) => void;
}) {
  const style = block.style;
  const setStyle = (patch: Partial<BlockStyle>) => onChange({ style: { ...style, ...patch } });
  const textual = !['image', 'line', 'rect'].includes(block.type);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const textArea = useRef<HTMLTextAreaElement>(null);

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setUploading(true);
    setError(null);
    const form = new FormData();
    form.append('file', file);
    form.append('object_type', 'layout');
    form.append('object_id', layoutId);
    try {
      const made = await uploadForm<{ id: string }>('/attachments', form);
      onChange({ attachment_id: made.id });
    } catch (e) {
      setError(describe(e));
    } finally {
      setUploading(false);
    }
  };

  const insertField = (field: string) => {
    const area = textArea.current;
    const text = block.text ?? '';
    const at = area ? area.selectionStart : text.length;
    onChange({ text: `${text.slice(0, at)}{${field}}${text.slice(at)}` });
  };

  return (
    <div class="inspector">
      <div class="inspector__head">
        <h2>{TYPE_NAMES[block.type] ?? block.type}</h2>
        <div class="inspector__tools">
          <button type="button" class="btn" title="Bring forward" aria-label="Bring forward" onClick={() => onMove(1)}>↑</button>
          <button type="button" class="btn" title="Send back" aria-label="Send back" onClick={() => onMove(-1)}>↓</button>
          <Button variant="danger" onClick={onRemove}>Remove</Button>
        </div>
      </div>
      {error && <Notice tone="error">{error}</Notice>}

      <label class="field field--small">
        <span>Position</span>
        <select value={block.anchor} onChange={(e) => onChange({ anchor: e.currentTarget.value as BlockData['anchor'] })}>
          <option value="page">Fixed on the first page</option>
          <option value="after_items">Below the items table</option>
        </select>
      </label>
      <div class="inspector__grid">
        <Num label="Left (mm)" value={block.x} onValue={(x) => onChange({ x })} />
        <Num label={block.anchor === 'after_items' ? 'Gap below table' : 'Top (mm)'} value={block.y} onValue={(y) => onChange({ y })} />
        <Num label="Width" value={block.w} onValue={(w) => onChange({ w: Math.max(1, w) })} />
        <Num label="Height" value={block.h} onValue={(h) => onChange({ h: Math.max(0, h) })} />
      </div>

      {block.type === 'text' && (
        <>
          <label class="field field--small">
            <span>Text</span>
            <textarea ref={textArea} rows={4} value={block.text ?? ''} onInput={(e) => onChange({ text: e.currentTarget.value })} />
          </label>
          <label class="field field--small">
            <span>Insert a field</span>
            <select value="" onChange={(e) => { if (e.currentTarget.value) insertField(e.currentTarget.value); e.currentTarget.value = ''; }}>
              <option value="">Choose…</option>
              {fields.map((f) => <option key={f} value={f}>{f}</option>)}
            </select>
          </label>
        </>
      )}
      {block.type === 'title' && <TitleWords block={block} onChange={onChange} />}
      {(block.type === 'customer' || block.type === 'notes' || block.type === 'payment') && (
        <label class="field field--small">
          <span>Heading</span>
          <input value={block.heading ?? ''} onInput={(e) => onChange({ heading: e.currentTarget.value })} />
        </label>
      )}
      {block.type === 'business' && (
        <div class="inspector__grid">
          <label class="check small">
            <input type="checkbox" checked={block.show_name !== false} onChange={(e) => onChange({ show_name: e.currentTarget.checked })} />
            <span>Show the name</span>
          </label>
          <Num label="Name size (pt)" value={block.name_size ?? 15} onValue={(name_size) => onChange({ name_size })} />
        </div>
      )}
      {block.type === 'facts' && (
        <fieldset class="inspector__checks">
          <legend>Show</legend>
          {Object.entries(FACT_WORDS).map(([key, label]) => (
            <label key={key} class="check small">
              <input
                type="checkbox"
                checked={(block.rows ?? []).includes(key)}
                onChange={(e) => {
                  const rows = (block.rows ?? []).filter((r) => r !== key);
                  onChange({ rows: e.currentTarget.checked ? Object.keys(FACT_WORDS).filter((k) => [...rows, key].includes(k)) : rows });
                }}
              />
              <span>{label}</span>
            </label>
          ))}
        </fieldset>
      )}
      {block.type === 'items' && <ColumnsEditor block={block} onChange={onChange} />}
      {block.type === 'image' && (
        <label class="btn upload">
          {uploading ? 'Uploading…' : block.attachment_id ? 'Change the image' : 'Choose an image'}
          <input type="file" accept="image/png,image/jpeg,image/gif" hidden onChange={(e) => void upload(e.currentTarget.files?.[0])} />
        </label>
      )}
      {block.type === 'line' && (
        <div class="inspector__grid">
          <Num label="Thickness (mm)" value={block.thickness ?? 0.3} step={0.1} onValue={(thickness) => onChange({ thickness })} />
          <Colour label="Colour" value={block.colour} fallback="#dce2eb" onValue={(colour) => onChange({ colour })} />
        </div>
      )}
      {block.type === 'rect' && (
        <div class="inspector__grid">
          <Colour label="Fill" value={block.fill} fallback="#ffffff" onValue={(fill) => onChange({ fill })} />
          <Colour label="Border" value={block.border} fallback="#000000" onValue={(border) => onChange({ border })} />
        </div>
      )}

      {textual && (
        <>
          <h3>Text style</h3>
          <div class="inspector__grid">
            <Num label="Size (pt)" value={style.size} onValue={(size) => setStyle({ size: Math.min(48, Math.max(5, size)) })} />
            <label class="field field--small">
              <span>Align</span>
              <select value={style.align} onChange={(e) => setStyle({ align: e.currentTarget.value as BlockStyle['align'] })}>
                <option value="L">Left</option><option value="C">Centre</option><option value="R">Right</option>
              </select>
            </label>
            <label class="check small"><input type="checkbox" checked={style.bold} onChange={(e) => setStyle({ bold: e.currentTarget.checked })} /><span>Bold</span></label>
            <label class="check small"><input type="checkbox" checked={style.italic} onChange={(e) => setStyle({ italic: e.currentTarget.checked })} /><span>Italic</span></label>
            <Colour label="Colour" value={style.colour} fallback="#243044" onValue={(colour) => setStyle({ colour })} />
          </div>
        </>
      )}
      <p class="muted small">Drag the block to move it, and its corner to resize. Arrow keys nudge it (Shift for 5mm).</p>
    </div>
  );
}

function ColumnsEditor({ block, onChange }: { block: BlockData; onChange: (patch: Partial<BlockData>) => void }) {
  const columns = block.columns ?? DEFAULT_COLUMNS;
  const set = (index: number, patch: Partial<ItemColumn>) => onChange({ columns: columns.map((c, i) => (i === index ? { ...c, ...patch } : c)) });
  const unused = Object.keys(COLUMN_WORDS).filter((key) => !columns.some((c) => c.key === key));
  return (
    <div class="columns-editor">
      <h3>Columns</h3>
      {columns.map((column, index) => (
        <div key={column.key} class="columns-editor__row">
          <span class="small">{COLUMN_WORDS[column.key]}</span>
          <input aria-label={`${COLUMN_WORDS[column.key]} heading`} value={column.label} onInput={(e) => set(index, { label: e.currentTarget.value })} />
          <input aria-label={`${COLUMN_WORDS[column.key]} width`} type="number" min={1} value={column.width} onInput={(e) => set(index, { width: Math.max(1, Number(e.currentTarget.value) || 1) })} />
          {column.key !== 'description' && (
            <button type="button" class="link-button small" onClick={() => onChange({ columns: columns.filter((_, i) => i !== index) })}>Remove</button>
          )}
        </div>
      ))}
      {unused.length > 0 && (
        <select value="" aria-label="Add a column" onChange={(e) => {
          const key = e.currentTarget.value;
          if (key) onChange({ columns: [...columns, { key, label: COLUMN_WORDS[key]!, width: 12 }] });
        }}>
          <option value="">Add a column…</option>
          {unused.map((key) => <option key={key} value={key}>{COLUMN_WORDS[key]}</option>)}
        </select>
      )}
      <div class="inspector__grid">
        <Colour label="Heading fill" value={block.header_fill} fallback="#e8f2ef" onValue={(header_fill) => onChange({ header_fill })} />
        <label class="check small"><input type="checkbox" checked={!!block.stripes} onChange={(e) => onChange({ stripes: e.currentTarget.checked })} /><span>Striped rows</span></label>
      </div>
      <p class="muted small">Widths are shares of the table. The tax column is left out when nothing on the document has tax.</p>
    </div>
  );
}

function PageInspector({ page, onChange }: { page: PageSettings; onChange: (patch: Partial<PageSettings>) => void }) {
  return (
    <div class="inspector">
      <h2>Page</h2>
      <p class="muted small">Click a block to change it, or add one from the left.</p>
      <label class="field field--small">
        <span>Paper</span>
        <select value={page.size} onChange={(e) => onChange({ size: e.currentTarget.value as PageSettings['size'] })}>
          <option value="A4">A4</option><option value="Letter">US Letter</option>
        </select>
      </label>
      <label class="field field--small">
        <span>Font</span>
        <select value={page.font} onChange={(e) => onChange({ font: e.currentTarget.value as PageSettings['font'] })}>
          <option value="Helvetica">Helvetica (sans serif)</option>
          <option value="Times">Times (serif)</option>
          <option value="Courier">Courier (typewriter)</option>
        </select>
      </label>
      <div class="inspector__grid">
        <Num label="Margin (mm)" value={page.margin} onValue={(margin) => onChange({ margin: Math.min(40, Math.max(5, margin)) })} />
        <label class="check small">
          <input type="checkbox" checked={page.page_numbers} onChange={(e) => onChange({ page_numbers: e.currentTarget.checked })} />
          <span>Page numbers on long documents</span>
        </label>
      </div>
      <h3>Colours</h3>
      <div class="inspector__grid">
        <Colour label="Text" value={page.ink} fallback="#243044" optional={false} onValue={(ink) => ink && onChange({ ink })} />
        <Colour label="Labels" value={page.muted} fallback="#6f7d93" optional={false} onValue={(muted) => muted && onChange({ muted })} />
        <Colour label="Accent (title)" value={page.accent} fallback="#2f7a68" optional={false} onValue={(accent) => accent && onChange({ accent })} />
        <Colour label="Rules" value={page.rule} fallback="#dce2eb" optional={false} onValue={(rule) => rule && onChange({ rule })} />
      </div>
    </div>
  );
}

/** The title block: the document's usual name (Settings → Designs), or this design's own words. */
function TitleWords({ block, onChange }: { block: BlockData; onChange: (patch: Partial<BlockData>) => void }) {
  const { org } = useOrg();
  const [rules] = useLoad(() => api<DocumentTitles>('/organisation/document-titles'));
  const usual = org.document_titles.invoice ?? 'Invoice';
  const shown = (block.text ?? '').replace('{document.title}', usual);
  const problem = rules.state === 'ready' && block.text ? titleProblem(rules.data, 'invoice', shown) : null;
  return (
    <>
      <label class="field field--small">
        <span>Words</span>
        <input value={block.text ?? ''} placeholder={`The document's name (${usual} …)`} onInput={(e) => onChange({ text: e.currentTarget.value })} />
      </label>
      <p class="muted small">
        Empty: each document's own name ({usual}, {org.document_titles.credit_note ?? 'Credit Note'}, {org.document_titles.quote ?? 'Quote'}), set in
        Settings → Designs → Document names. <code>{'{document.title}'}</code> puts that name in your own words.
      </p>
      {problem && <p class="field-warning small">{problem}</p>}
    </>
  );
}
