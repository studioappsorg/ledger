/**
 * The app bar across the top of every signed-in screen: the logo, the main sections and
 * your account. Everything is one click away from anywhere.
 */

import { useEffect, useRef, useState } from 'preact/hooks';
import { EntitySwitcher } from './entities';
import { useInboxCount } from './inbox';
import { Link, usePath } from './router';
import { useLabels } from './org';
import { useSession } from './session';
import { useTheme } from './theme';
import { HUB } from './studio';

export const SETTINGS_REASON = 'Only owners can change settings. Ask your account owner.';

/** The logo. As a link it goes to the home screen. */
export function Brand({ link = false }: { link?: boolean }) {
  const mark = (
    <>
      ▤ <span class="brand__accent">Ledger</span>Studio
    </>
  );
  return link ? (
    <Link href="/" class="brand brand--link">
      {mark}
    </Link>
  ) : (
    <div class="brand">{mark}</div>
  );
}

export function AppBar() {
  const path = usePath();
  const { session, signOut } = useSession();
  const words = useLabels();
  const [theme, setTheme] = useTheme();
  const toggleTheme = () => setTheme(theme === 'dark' ? 'light' : 'dark');
  const under = (href: string) => path === href || path.startsWith(`${href}/`);
  const current = (href: string, also: string[] = []) => (href === '/' ? path === '/' : under(href) || also.some(under));

  const waiting = useInboxCount(path);
  const nav: NavItem[] = [
    { href: '/', label: 'Home' },
    { href: '/inbox', label: 'Inbox', count: waiting },
    {
      label: words.moneyIn,
      menu: [
        { href: '/invoices', label: 'Sales', also: ['/quotes', '/credit-notes'], hint: 'Quotes, invoices and credit notes' },
        { href: '/money-in', label: words.receive, hint: 'Paid on the spot, with no invoice' },
        { href: '/overdue', label: 'Overdue', hint: 'Remind customers, send statements' },
      ],
    },
    {
      label: words.moneyOut,
      menu: [
        { href: '/bills', label: 'Purchases', also: ['/supplier-credits'], hint: 'Bills and supplier credits' },
        { href: '/money-out', label: words.spend, hint: 'Paid on the spot, with no bill' },
      ],
    },
    { href: '/bank', label: 'Bank' },
    { href: '/contacts', label: 'Contacts' },
    { href: '/items', label: 'Items' },
    { href: '/reports', label: 'Reports' },
    { href: '/settings', label: 'Settings' },
  ];
  const isCurrent = (item: Link_): boolean => current(item.href, item.also);

  return (
    <header class="app-bar">
      <Brand link />
      <EntitySwitcher />
      <nav aria-label="Main" class="app-bar__nav">
        {nav.map((item) =>
          'menu' in item ? (
            <Menu key={item.label} label={item.label} items={item.menu} isCurrent={isCurrent} path={path} />
          ) : item.href === '/settings' && session.user.role !== 'owner' ? (
            // Everyone sees Settings; only owners can open it (StudioHub design §3.5).
            <span key={item.href} class="app-bar__link app-bar__link--disabled" aria-disabled="true" tabIndex={0}
                  title={SETTINGS_REASON} aria-label={`Settings: ${SETTINGS_REASON}`}>
              {item.label}
            </span>
          ) : (
            <Link
              key={item.href}
              href={item.href}
              class={`app-bar__link${isCurrent(item) ? ' is-active' : ''}`}
              aria-current={isCurrent(item) ? 'page' : undefined}
            >
              {item.label}
              {item.count ? <span class="app-bar__count" aria-label={`${item.count} waiting`}>{item.count}</span> : null}
            </Link>
          ),
        )}
      </nav>
      <div class="app-bar__user">
        <Link
          href="/help"
          class={`app-bar__link${path === '/help' ? ' is-active' : ''}`}
          aria-current={path === '/help' ? 'page' : undefined}
        >
          Help
        </Link>
        {/* Behind StudioHub, its bar has who's signed in, their account and Sign out. */}
        {!HUB && (
          <Link
            href="/account"
            class={`app-bar__link${path === '/account' ? ' is-active' : ''}`}
            aria-current={path === '/account' ? 'page' : undefined}
          >
            {session.user.name || session.user.email}
          </Link>
        )}
        <button
          type="button"
          class="app-bar__link app-bar__button"
          onClick={toggleTheme}
          aria-label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
          title={theme === 'dark' ? 'Light mode' : 'Dark mode'}
        >
          {theme === 'dark' ? '☀' : '☾'}
        </button>
        {!HUB && (
          <button type="button" class="app-bar__link app-bar__button" onClick={() => void signOut()}>
            Log out
          </button>
        )}
      </div>
    </header>
  );
}

interface Link_ {
  href: string;
  label: string;
  also?: string[];
  count?: number;
  hint?: string;
}
type NavItem = Link_ | { label: string; menu: Link_[] };

/** A section with a drop-down of its pages: opens on hover, click or tap, closes on leaving,
 * Escape, or a click elsewhere. Shows as current when you're on any of its pages. */
function Menu({ label, items, isCurrent, path }: {
  label: string;
  items: Link_[];
  isCurrent: (item: Link_) => boolean;
  path: string;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  // Hovering opens it; the click that follows shouldn't then close it again.
  const hovered = useRef(false);
  const active = items.some(isCurrent);
  useEffect(() => setOpen(false), [path]);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('pointerdown', away);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', away);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);
  return (
    <div
      class={`app-menu${open ? ' is-open' : ''}`}
      ref={box}
      onMouseEnter={() => {
        hovered.current = !open;
        setOpen(true);
      }}
      onMouseLeave={() => {
        hovered.current = false;
        setOpen(false);
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') setOpen(false);
      }}
    >
      <button
        type="button"
        class={`app-bar__link app-bar__button app-menu__button${active ? ' is-active' : ''}`}
        aria-expanded={open}
        onClick={() => {
          if (hovered.current) hovered.current = false;
          else setOpen(!open);
        }}
      >
        {label} <span class="app-menu__caret" aria-hidden="true">▾</span>
      </button>
      {open && (
        <div class="app-menu__list" aria-label={label}>
          {items.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              class={`app-menu__item${isCurrent(item) ? ' is-active' : ''}`}
              aria-current={isCurrent(item) ? 'page' : undefined}
            >
              <span class="app-menu__label">{item.label}</span>
              {item.hint && <span class="app-menu__hint">{item.hint}</span>}
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
