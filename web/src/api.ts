/**
 * Talking to the LedgerStudio API from the browser.
 *
 * The session cookie travels automatically. Every change also carries the
 * session's CSRF token, which the server checks so other websites can't act
 * on the user's behalf. Errors arrive as RFC 9457 problem details and are
 * thrown as ApiError.
 */

import { BASE, HUB } from './studio';

export interface FieldError {
  location: string;
  message: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly type: string;
  readonly detail: string | undefined;
  readonly errors: FieldError[];

  constructor(status: number, body: Record<string, unknown> | null) {
    super(String(body?.title ?? `Request failed (${status})`));
    this.status = status;
    this.type = String(body?.type ?? '');
    this.detail = typeof body?.detail === 'string' ? body.detail : undefined;
    this.errors = Array.isArray(body?.errors) ? (body.errors as FieldError[]) : [];
  }

  /** One line suitable for showing to a person. */
  get summary(): string {
    if (this.errors.length) return this.errors.map((e) => e.message).join(' ');
    return this.detail ? `${this.message}. ${this.detail}` : this.message;
  }
}

let csrfToken: string | null = null;
let onSignedOut: (() => void) | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

/** Called when the server says the session has ended (expired, or logged out elsewhere). */
export function onSessionEnded(handler: () => void): void {
  onSignedOut = handler;
}

type Method = 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';

export async function api<T>(path: string, method: Method = 'GET', body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && csrfToken) headers['X-CSRF-Token'] = csrfToken;

  const response = await fetch(`${BASE}/api/v1${path}`, {
    method,
    headers,
    credentials: 'same-origin',
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 204) return undefined as T;

  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const problem = (data && typeof data === 'object' ? data : null) as Record<string, unknown> | null;
    // Behind StudioHub, reloading takes the browser through the hub's sign-in.
    if (response.status === 401 && HUB) location.reload();
    else if (response.status === 401 && !path.startsWith('/auth/')) onSignedOut?.();
    throw new ApiError(response.status, problem);
  }
  return data as T;
}

// ---------------------------------------------------------------------------
// Shapes returned by the API (the parts the app uses)

export type Role = 'owner' | 'bookkeeper' | 'accountant';

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
  created_at: string;
  last_login_at: string | null;
  /** Only on the logged-in person (from /auth/me). */
  two_factor?: TwoFactor;
}

export interface TwoFactor {
  on: boolean;
  /** Ids of the person's books that require it. */
  required_by: string[];
  trusted_devices: number;
  can_send?: boolean;
}

/** What /auth/login returns when a code has been emailed instead of logging straight in. */
export interface CodeNeeded {
  two_factor: { challenge: string; sent_to: string };
}

export interface EntitySummary {
  id: string;
  name: string;
  country: string | null;
  entity_type: 'business' | 'club' | null;
  setup_complete: boolean;
  entries: number;
  role: Role | null;
  created_at: string;
  owners: string[];
  /** A sample company, to explore. */
  sample?: boolean;
  /** The account the books belong to. */
  account: { id: string; name: string } | null;
}

export interface Session {
  user: User;
  csrf_token: string;
  /** The entity (set of books) open in this session, or null when none is. */
  entity_id: string | null;
  entities: EntitySummary[];
  can_create_entities: boolean;
  /** The accounts this person belongs to: their own (owner) and clients' (member). */
  accounts: AccountSummary[];
  /** Runs the server: can see every account. */
  is_admin: boolean;
}

export interface AccountSummary {
  id: string;
  name: string;
  role: 'owner' | 'member';
  status: 'active' | 'suspended';
}

export interface AuthStatus {
  /** Behind StudioHub: it signs people in and looks after people and their access. */
  hub?: boolean;
  setup_required: boolean;
  user: Session | null;
  /** Who can sign up: nobody, people with an invitation, or anyone. */
  signup: 'closed' | 'invite' | 'open';
  /** Install email is set up, so forgotten passwords and invitations can be emailed. */
  can_reset_password: boolean;
}

export interface Page<T> {
  data: T[];
  next_cursor: string | null;
}

export interface Organisation {
  name: string;
  /** What printed documents are called: "Tax Invoice", "Adjustment Note", "Estimate" ... */
  document_titles: Partial<Record<'invoice' | 'credit_note' | 'quote' | 'statement', string>>;
  entity_type: 'business' | 'club';
  country: string;
  currency: string;
  year_end: { month: number; day: number };
  locked_through: string | null;
  pack: { country: string; version: number } | null;
  tax: { registered: boolean; basis: string; period: string };
  business_number: string;
  address: string;
  email: string;
  phone: string;
  payment_terms_days: number;
  payment_details: string;
  quote_valid_days: number;
  region: string | null;
  /** Words that depend on the country pack. */
  labels: { tax: string; registered: string; return: string; lodge: string; number: string; country: string; region: string | null };
  features: { tax_rates: boolean; form_1099: boolean; schedule_c: boolean };
  updated_at: string;
}

export interface PackSummary {
  country: string;
  name: string;
  version: number;
  currency: string;
  year_end: { month: number; day: number };
  custom: boolean;
  region_label: string | null;
  regions: Array<{ code: string; name: string }>;
  tax: {
    name: string;
    registered_label?: string;
    registered_hint?: string;
    bases: string[];
    periods: string[];
    default_period: string;
    registration_threshold?: string;
    not_for_profit_threshold?: string;
    user_rates?: boolean;
  };
}

export interface SetupStatus {
  steps: Array<{ key: 'organisation' | 'country' | 'bank_account'; done: boolean }>;
  complete: boolean;
}

export type AccountType = 'asset' | 'liability' | 'equity' | 'income' | 'expense';

export interface Account {
  id: string;
  code: string;
  name: string;
  type: AccountType;
  description: string;
  tax_code: string | null;
  report_line: string;
  bank: boolean;
  /** What the app posts to it on its own: receivable, payable, stock, opening_balance ... */
  role: string | null;
  archived: boolean;
}

export interface TaxCode {
  code: string;
  name: string;
  description: string;
  components: string[];
  archived: boolean;
}

export interface TaxComponent {
  code: string;
  name: string;
  base: 'net' | 'compound';
  account: { id: string; code: string; name: string };
  claimable: boolean;
  user_rates: boolean;
  rates: Array<{ from: string; rate: string }>;
}

export interface Contact {
  id: string;
  name: string;
  kind: 'customer' | 'supplier' | 'both';
  email: string;
  phone: string;
  address: string;
  business_number: string;
  tax_id: string;
  is_1099: boolean;
  notes: string;
  archived: boolean;
  created_at: string;
}

export interface Ref {
  id: string;
  code: string;
  name: string;
}

export interface Item {
  id: string;
  code: string;
  name: string;
  description: string;
  kind: 'product' | 'service';
  sale: { price: string | null; account: Ref | null; tax_code: string | null };
  purchase: { price: string | null; account: Ref | null; tax_code: string | null };
  archived: boolean;
}

export interface Transaction {
  id: string;
  direction: 'in' | 'out';
  date: string;
  bank_account: Ref;
  contact: { id: string; name: string } | null;
  reference: string;
  description: string;
  amounts: 'inclusive' | 'exclusive';
  total: string;
  lines: Array<{
    line_no: number;
    account: Ref;
    item_id: string | null;
    description: string;
    amount: string;
    tax_code: string | null;
  }>;
  entry_id: string;
  voided: boolean;
  void_entry_id: string | null;
  created_at: string;
}

export interface JournalLine {
  line_no: number;
  account: Ref;
  debit: string | null;
  credit: string | null;
  description: string;
  tax_code: string | null;
  tax: { component: string; base: string; net_line_no: number } | null;
}

export interface JournalEntry {
  id: string;
  number: number;
  date: string;
  memo: string;
  source: { type: string; id: string | null };
  reverses_id: string | null;
  reversed_by_id: string | null;
  total: string;
  lines: JournalLine[];
}

export interface TrialBalance {
  as_at: string;
  accounts: Array<{ account: Ref & { type: AccountType }; debit: string | null; credit: string | null }>;
  total_debit: string;
  total_credit: string;
  balanced: boolean;
}

export type DocumentKind = 'quote' | 'invoice' | 'credit_note' | 'bill' | 'supplier_credit';

export interface DocumentLine {
  line_no: number;
  item_id: string | null;
  description: string;
  quantity: string;
  unit_price: string;
  account: Ref;
  tax_code: string | null;
  amount: string;
  net: string;
  tax: string;
}

export interface Doc {
  /** Brought in with the opening balances. */
  opening?: boolean;
  id: string;
  kind: DocumentKind;
  number: string | null;
  status: string;
  contact: { id: string; name: string; email: string };
  date: string;
  due_date?: string | null;
  expiry_date?: string | null;
  reference: string;
  amounts: 'inclusive' | 'exclusive';
  subtotal: string;
  tax: string;
  total: string;
  notes: string;
  related_id: string | null;
  entry_id: string | null;
  sent_at: string | null;
  voided_at: string | null;
  lines: DocumentLine[];
  paid?: string;
  credited?: string;
  balance?: string;
  used?: string;
  remaining?: string;
  payments?: Array<{ type: string; id: string; number?: string | null; date: string; amount: string; void: boolean }>;
  applied_to?: Array<{ id: string; amount: string; date: string }>;
}

export interface Aged {
  as_at: string;
  contacts: Array<{ contact: { id: string; name: string }; current: string; '1-30': string; '31-60': string; '61-90': string; '90+': string; total: string }>;
  totals: { current: string; '1-30': string; '31-60': string; '61-90': string; '90+': string; total: string };
}

export interface EmailSettings {
  host: string;
  port: number;
  username: string;
  security: 'starttls' | 'tls' | 'none';
  from_email: string;
  from_name: string;
  bcc_self: boolean;
  password_set: boolean;
  configured: boolean;
}

export interface BankAccountStatus {
  account: Ref;
  balance: string;
  unmatched: number;
  matched: number;
  ignored: number;
  statement_total: string;
  statement_to: string | null;
  last_import: { at: string; filename: string } | null;
}

export type Suggestion =
  | { action: 'match'; type: 'transaction' | 'payment'; id: string; date: string; label: string }
  | { action: 'pay'; document_id: string; label: string }
  | { action: 'create'; rule_id: string; account: string; tax_code: string | null; contact_id: string | null; label: string };

export interface BankLine {
  id: string;
  bank_account_id: string;
  date: string;
  description: string;
  amount: string;
  status: 'unmatched' | 'matched' | 'ignored';
  matched: { type: string; id: string } | null;
  suggestions?: Suggestion[];
}

export interface BankRule {
  id: string;
  contains: string;
  direction: 'any' | 'in' | 'out';
  account: Ref;
  tax_code: string | null;
  contact_id: string | null;
  description: string;
}

export interface ReportRow {
  account: Ref | null;
  label?: string;
  amount: string;
}

export interface ProfitLoss {
  from: string;
  to: string;
  income: ReportRow[];
  expenses: ReportRow[];
  total_income: string;
  total_expenses: string;
  net_profit: string;
}

export interface BalanceSheet {
  as_at: string;
  year_start: string;
  assets: ReportRow[];
  liabilities: ReportRow[];
  equity: ReportRow[];
  total_assets: string;
  total_liabilities: string;
  total_equity: string;
  net_assets: string;
  balanced: boolean;
}

export interface TaxWorksheet {
  from: string;
  to: string;
  basis: string;
  boxes: Array<{ box: string; label: string; amount: string }>;
  components: Array<{ component: string; sales: string; purchases: string }>;
  by_code: Array<{ side: string; tax_code: string; net: string; tax: string }>;
  tax_collected: string;
  tax_paid: string;
  net_payable: string;
}

export interface Form1099 {
  year: number;
  threshold: string;
  contractors: Array<{ contact: { id: string; name: string; tax_id: string; address: string }; paid: string; needs_1099: boolean; missing_tax_id: boolean }>;
}

export interface ScheduleC {
  year: number;
  lines: Array<{ line: string; amount: string; accounts: ReportRow[] }>;
  gross_income: string;
  total_expenses: string;
  net_profit: string;
}

export interface Attachment {
  id: string;
  object: { type: string; id: string };
  filename: string;
  content_type: string;
  size: number;
  created_at: string;
}

/** Upload a CSV with extra form fields (used for contact import). */
export async function uploadForm<T>(path: string, form: FormData): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
  const response = await fetch(`${BASE}/api/v1${path}`, { method: 'POST', body: form, headers, credentials: 'same-origin' });
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, (data ?? null) as Record<string, unknown> | null);
  return data as T;
}

/** Every page of a list endpoint, for small collections like lists. */
export async function all<T>(path: string): Promise<T[]> {
  const items: T[] = [];
  let cursor: string | null = null;
  do {
    const sep = path.includes('?') ? '&' : '?';
    const page: Page<T> = await api<Page<T>>(`${path}${sep}limit=200${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`);
    items.push(...page.data);
    cursor = page.next_cursor;
  } while (cursor);
  return items;
}

export interface YearEndStatus {
  year_start: string;
  year_end: string;
  year_ends: string[];
  locked_through: string | null;
  locked: boolean;
  stock: {
    account: { id: string; code: string; name: string };
    cost_of_sales_account: { id: string; code: string; name: string };
    opening: string;
    closing: string;
    entries: Array<{ id: string; number: number; date: string; memo: string; created_at: string }>;
  } | null;
  help: { stock_rule?: string; source?: string; source_label?: string; lock?: string };
}

export interface BackupStatus {
  last_backup: { at: string; file: string; size: number } | null;
  last_check: { at: string; ok: boolean; problems: string[] } | null;
}

/** POST JSON and get a file back (a PDF preview). */
export async function postForBlob(path: string, body: unknown): Promise<Blob> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
  const response = await fetch(`${BASE}/api/v1${path}`, { method: 'POST', body: JSON.stringify(body), headers, credentials: 'same-origin' });
  if (!response.ok) {
    const data: unknown = await response.json().catch(() => null);
    throw new ApiError(response.status, (data ?? null) as Record<string, unknown> | null);
  }
  return response.blob();
}

export interface DocumentTitles {
  titles: Record<'invoice' | 'credit_note' | 'quote' | 'statement', string>;
  defaults: Record<'invoice' | 'credit_note' | 'quote' | 'statement', string>;
  custom: Partial<Record<'invoice' | 'credit_note' | 'quote' | 'statement', string>>;
  /** Words the law expects, any one of which will do (when registered for tax). */
  required: Partial<Record<'invoice' | 'credit_note' | 'quote' | 'statement', string[]>>;
  required_note: string | null;
  warnings: Partial<Record<'invoice' | 'credit_note' | 'quote' | 'statement', string>>;
}

/** The warning for a name that leaves out the words the law expects, or null. */
export function titleProblem(rules: DocumentTitles | null, kind: keyof DocumentTitles['titles'], title: string): string | null {
  const words = rules?.required[kind];
  if (!words || !title.trim() || words.some((w) => title.toLowerCase().includes(w.toLowerCase()))) return null;
  const wanted = words.map((w) => `"${w}"`).join(' or ');
  return `Expected to say ${wanted}. Unless the document says so elsewhere, it may not count.`;
}
