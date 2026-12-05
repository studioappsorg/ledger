/**
 * Top level: asks the server whether this install needs setting up and who is
 * logged in, then shows the setup screen, the login screen, or the app.
 */

import { useCallback, useEffect, useState } from 'preact/hooks';
import { api, onSessionEnded, setCsrfToken, type AuthStatus, type Session } from './api';
import { Login } from './pages/Login';
import { publicPage, PublicPage } from './pages/Public';
import { Setup } from './pages/Setup';
import { Shell } from './pages/Shell';
import { navigate, usePath } from './router';
import { SessionContext } from './session';
import { describe, Notice } from './ui';
import { HUB } from './studio';

type State =
  | { kind: 'loading' }
  | { kind: 'error'; message: string }
  | { kind: 'setup' }
  | { kind: 'login'; status: AuthStatus | null }
  | { kind: 'app'; session: Session };

/** A link from StudioHub's Home says which books it's about (?books=…): open those first. */
async function openLinkedBooks(session: Session): Promise<Session> {
  const params = new URLSearchParams(location.search);
  const wanted = params.get('books');
  if (!wanted) return session;
  params.delete('books');
  const rest = params.toString();
  history.replaceState(history.state, '', location.pathname + (rest ? `?${rest}` : '') + location.hash);
  if (wanted === session.entity_id || !session.entities.some((e) => e.id === wanted)) return session;
  setCsrfToken(session.csrf_token);
  try {
    return await api<Session>(`/entities/${encodeURIComponent(wanted)}/open`, 'POST');
  } catch {
    return session;
  }
}

export function App() {
  const [state, setState] = useState<State>({ kind: 'loading' });
  const path = usePath();

  const signedIn = useCallback((session: Session) => {
    setCsrfToken(session.csrf_token);
    setState({ kind: 'app', session });
  }, []);

  const signedOut = useCallback(() => {
    setCsrfToken(null);
    setState({ kind: 'login', status: null });
  }, []);

  useEffect(() => {
    onSessionEnded(signedOut);
    api<AuthStatus>('/auth/status')
      .then((status) => {
        if (status.hub && !status.user) setState({ kind: 'error', message: 'Open Ledger from StudioHub.' });
        else if (status.setup_required) setState({ kind: 'setup' });
        else if (status.user) void openLinkedBooks(status.user).then(signedIn);
        else setState({ kind: 'login', status });
      })
      .catch((error: unknown) => setState({ kind: 'error', message: describe(error) }));
  }, [signedIn, signedOut]);

  switch (state.kind) {
    case 'loading':
      return null;
    case 'error':
      return (
        <main class="auth">
          <Notice tone="error">{state.message}</Notice>
        </main>
      );
    case 'setup':
      return <Setup onDone={(session) => { navigate('/', { replace: true }); signedIn(session); }} />;
    case 'login': {
      const page = publicPage(path);
      if (page) return <PublicPage path={page} onDone={signedIn} />;
      return <Login onDone={signedIn} status={state.status} />;
    }
    case 'app': {
      const signOut = async () => {
        // Behind StudioHub, signing out is the hub's: back to its dashboard.
        if (HUB) {
          location.href = '/';
          return;
        }
        await api('/auth/logout', 'POST').catch(() => undefined);
        signedOut();
      };
      return (
        <SessionContext.Provider value={{ session: state.session, signOut, updateUser: signedIn }}>
          <Shell />
        </SessionContext.Provider>
      );
    }
  }
}
