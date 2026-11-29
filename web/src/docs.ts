/** What differs between quotes, invoices and credits (and, from 0.6, bills): names, paths and words. */

import type { DocumentKind } from './api';

export interface KindInfo {
  kind: DocumentKind;
  /** API path, also the app's path: /invoices, /credit-notes ... */
  path: string;
  one: string;
  many: string;
  side: 'sale' | 'purchase';
  credit: boolean;
  posts: boolean;
}

export const KINDS: Record<DocumentKind, KindInfo> = {
  quote: { kind: 'quote', path: 'quotes', one: 'quote', many: 'Quotes', side: 'sale', credit: false, posts: false },
  invoice: { kind: 'invoice', path: 'invoices', one: 'invoice', many: 'Invoices', side: 'sale', credit: false, posts: true },
  credit_note: { kind: 'credit_note', path: 'credit-notes', one: 'credit note', many: 'Credit notes', side: 'sale', credit: true, posts: true },
  bill: { kind: 'bill', path: 'bills', one: 'bill', many: 'Bills', side: 'purchase', credit: false, posts: true },
  supplier_credit: { kind: 'supplier_credit', path: 'supplier-credits', one: 'supplier credit', many: 'Supplier credits', side: 'purchase', credit: true, posts: true },
};

export function kindByPath(path: string): KindInfo | null {
  return Object.values(KINDS).find((k) => k.path === path) ?? null;
}

/** A badge class for a status word. */
export function statusTone(status: string): string {
  if (['paid', 'accepted', 'invoiced', 'used'].includes(status)) return 'badge--sent';
  if (['overdue', 'declined', 'expired'].includes(status)) return 'badge--paused';
  if (status === 'void') return 'badge--cancelled';
  return '';
}

export function capitalise(text: string): string {
  return text ? text[0]!.toUpperCase() + text.slice(1) : text;
}
