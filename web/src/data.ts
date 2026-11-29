/** Small lookups many screens need: accounts, tax codes, contacts and items. */

import { all, api, type Account, type Contact, type Item, type TaxCode } from './api';
import { useLoad, type Loaded } from './ui';

export function useAccounts(): [Loaded<Account[]>, () => void] {
  return useLoad(() => api<{ data: Account[] }>('/accounts').then((r) => r.data));
}

export function useTaxCodes(): Loaded<TaxCode[]> {
  return useLoad(() => api<{ data: TaxCode[] }>('/tax/codes').then((r) => r.data.filter((c) => !c.archived)))[0];
}

export interface Lookups {
  accounts: Account[];
  taxCodes: TaxCode[];
  contacts: Contact[];
  items: Item[];
}

export function useLookups(): Loaded<Lookups> {
  return useLookupsReloadable()[0];
}

export function useLookupsReloadable(): [Loaded<Lookups>, () => void] {
  return useLoad(async () => {
    const [accounts, taxCodes, contacts, items] = await Promise.all([
      api<{ data: Account[] }>('/accounts').then((r) => r.data),
      api<{ data: TaxCode[] }>('/tax/codes').then((r) => r.data.filter((c) => !c.archived)),
      all<Contact>('/contacts'),
      api<{ data: Item[] }>('/items').then((r) => r.data),
    ]);
    return { accounts, taxCodes, contacts, items };
  });
}

export const TYPE_WORDS: Record<Account['type'], string> = {
  asset: 'Asset',
  liability: 'Liability',
  equity: 'Equity',
  income: 'Income',
  expense: 'Expense',
};

export function accountLabel(account: Pick<Account, 'code' | 'name'>): string {
  return `${account.code} · ${account.name}`;
}
