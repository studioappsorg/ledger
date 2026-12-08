/**
 * The app bar across the top of every signed-in screen: the logo, the main sections and
 * your account. Everything is one click away from anywhere.
 */

import { PanelButtons } from '@studioapps/ui';
import { EntitySwitcher } from './entities';
import { useInboxCount } from './inbox';
import { Link, usePath } from './router';
import { useSession } from './session';
import { useTheme } from './theme';
import { HUB } from './studio';

export const SETTINGS_REASON = 'Only owners can change settings. Ask your account owner.';

/** The logo. As a link it goes to the home screen. */
export function Brand({ link = false }: { link?: boolean }) {
  const mark = (
    <>
      ▤ <span class="brand__accent">Ledger</span>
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
  const [theme, setTheme] = useTheme();
  const toggleTheme = () => setTheme(theme === 'dark' ? 'light' : 'dark');
  const under = (href: string) => path === href || path.startsWith(`${href}/`);
  const current = (href: string, also: string[] = []) => (href === '/' ? path === '/' : under(href) || also.some(under));

  const waiting = useInboxCount(path);
  const nav: Link_[] = [
    { href: '/', label: 'Home' },
    { href: '/inbox', label: 'Inbox', count: waiting },
    { href: '/invoices', label: 'Sales', also: ['/quotes', '/credit-notes', '/money-in', '/repeating-invoices', '/overdue'] },
    { href: '/bills', label: 'Purchases', also: ['/supplier-credits', '/money-out', '/repeating-bills'] },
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
          item.href === '/settings' && session.user.role !== 'owner' ? (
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
        <PanelButtons />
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
}
