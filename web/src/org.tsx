/**
 * The organisation these books belong to, available to every screen, plus the words
 * and number formats that depend on it: a club sees "Income" and "Expenditure" where
 * a business sees "Money in" and "Money out", and amounts show in its currency.
 */

import { createContext } from 'preact';
import { useContext } from 'preact/hooks';
import type { Organisation } from './api';

export interface OrgContextValue {
  org: Organisation;
  refresh: () => Promise<void>;
}

export const OrgContext = createContext<OrgContextValue | null>(null);

export function useOrg(): OrgContextValue {
  const value = useContext(OrgContext);
  if (!value) throw new Error('useOrg() used before the organisation loaded');
  return value;
}

export interface Labels {
  moneyIn: string;
  moneyOut: string;
  moneyInOne: string;
  moneyOutOne: string;
  /** Money in or out with no invoice or bill behind it (Xero and MYOB call it this too). */
  receive: string;
  spend: string;
  tax: string;
  profitAndLoss: string;
}

export function labels(org: Organisation): Labels {
  const club = org.entity_type === 'club';
  const tax = org.labels?.tax ?? 'Tax';
  return {
    moneyIn: club ? 'Income' : 'Money in',
    moneyOut: club ? 'Expenditure' : 'Money out',
    moneyInOne: club ? 'income' : 'money in',
    moneyOutOne: club ? 'expenditure' : 'money out',
    receive: 'Receive money',
    spend: 'Spend money',
    tax,
    profitAndLoss: club ? 'Income and expenditure' : 'Profit and loss',
  };
}

export function useLabels(): Labels {
  return labels(useOrg().org);
}

const formats = new Map<string, Intl.NumberFormat>();

/** "1234.50" -> "$1,234.50" in the organisation's currency. */
export function formatMoney(amount: string | null | undefined, currency: string): string {
  if (amount === null || amount === undefined || amount === '') return '—';
  let format = formats.get(currency);
  if (!format) {
    format = new Intl.NumberFormat(undefined, { style: 'currency', currency, currencyDisplay: 'narrowSymbol' });
    formats.set(currency, format);
  }
  return format.format(Number(amount));
}

export function useMoney(): (amount: string | null | undefined) => string {
  const { org } = useOrg();
  return (amount) => formatMoney(amount, org.currency);
}

/** Adds decimal strings exactly, in cents. */
export function sum(amounts: Array<string | null | undefined>): string {
  let cents = 0;
  for (const amount of amounts) {
    if (!amount) continue;
    const value = Math.round(Number(amount) * 100);
    if (Number.isFinite(value)) cents += value;
  }
  const sign = cents < 0 ? '-' : '';
  const abs = Math.abs(cents);
  return `${sign}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, '0')}`;
}

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' });

/** "2026-07-03" -> "3 Jul 2026" in the person's own format. */
export function formatDay(day: string | null | undefined): string {
  return day ? dateFormat.format(new Date(`${day}T00:00:00Z`)) : '—';
}

export function today(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}
