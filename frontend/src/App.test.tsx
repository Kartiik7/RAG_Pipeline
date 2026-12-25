import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { AuthProvider } from './auth/AuthContext';

const anon = {
    authenticated: false,
    providers: ['google'],
    guest_enabled: true,
};
const signed = {
    authenticated: true,
    user: { kind: 'guest', display_name: null },
    workspace: { kind: 'guest', name: 'Guest workspace' },
    csrf_token: 'csrf-private',
    session_expires_at: new Date(Date.now() + 60_000).toISOString(),
};
const signedRegistered = {
    ...signed,
    user: { kind: 'registered', display_name: '<img src=x onerror=alert(1)>' },
    workspace: { kind: 'personal', name: 'Private workspace' },
};
function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
    vi.stubGlobal(
        'fetch',
        vi.fn(async (url: string, init?: RequestInit) => {
            const result = (await handler(url, init)) as {
                status: number;
                body?: unknown;
                headers?: Record<string, string>;
            };
            return {
                status: result.status,
                ok: result.status >= 200 && result.status < 300,
                headers: new Headers(result.headers),
                json: async () => result.body,
            };
        }),
    );
}
function renderApp() {
    return render(
        <AuthProvider>
            <App />
        </AuthProvider>,
    );
}

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    window.history.replaceState(null, '', '/');
});

describe('authentication shell', () => {
    it('shows loading before session resolves, then anonymous landing with exact provider link', async () => {
        let finish!: (value: unknown) => void;
        mockFetch(
            () =>
                new Promise((resolve) => {
                    finish = resolve;
                }) as unknown,
        );
        renderApp();
        expect(screen.getByText(/loading your session/i)).toBeInTheDocument();
        await waitFor(() => expect(finish).toBeTypeOf('function'));
        finish({ status: 200, body: anon });
        expect(
            await screen.findByRole('link', { name: 'Continue with Google' }),
        ).toHaveAttribute('href', '/api/auth/google/login');
        expect(
            screen.getByRole('button', { name: /continue as guest/i }),
        ).toBeInTheDocument();
    });
    it('hides disabled methods and shows the no-method message', async () => {
        mockFetch(() => ({
            status: 200,
            body: { authenticated: false, providers: [], guest_enabled: false },
        }));
        renderApp();
        expect(
            await screen.findByText(/no sign-in methods/i),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: /guest/i }),
        ).not.toBeInTheDocument();
    });
    it('starts guest once and displays the guest workspace', async () => {
        const calls: string[] = [];
        mockFetch((url, init) => {
            calls.push(`${url}:${init?.method ?? 'GET'}`);
            return url.endsWith('/guest')
                ? { status: 201, body: signed }
                : { status: 200, body: anon };
        });
        const user = userEvent.setup();
        renderApp();
        await user.click(
            await screen.findByRole('button', { name: /continue as guest/i }),
        );
        expect(
            await screen.findByRole('heading', { name: /welcome/i }),
        ).toBeInTheDocument();
        expect(screen.getByText('Guest workspace')).toBeInTheDocument();
        expect(
            calls.filter((call) => call === '/api/auth/guest:POST'),
        ).toHaveLength(1);
        expect(screen.getByText(/temporary data/i)).toBeInTheDocument();
    });
    it('renders a registered display name literally as text', async () => {
        mockFetch(() => ({ status: 200, body: signedRegistered }));
        renderApp();
        expect(
            await screen.findByText('<img src=x onerror=alert(1)>'),
        ).toBeInTheDocument();
        expect(screen.getByText('Private workspace')).toBeInTheDocument();
        expect(document.querySelector('img')).toBeNull();
    });
    it('blocks duplicate guest posts while one is pending', async () => {
        let complete!: (value: unknown) => void;
        let guestCalls = 0;
        mockFetch((url, init) => {
            if (url.endsWith('/guest') && init?.method === 'POST') {
                guestCalls += 1;
                return new Promise((resolve) => {
                    complete = resolve;
                });
            }
            return { status: 200, body: anon };
        });
        const user = userEvent.setup();
        renderApp();
        const guest = await screen.findByRole('button', {
            name: /continue as guest/i,
        });
        await user.dblClick(guest);
        expect(guestCalls).toBe(1);
        expect(guest).toBeDisabled();
        complete({ status: 201, body: signed });
        expect(
            await screen.findByRole('heading', { name: /welcome/i }),
        ).toBeInTheDocument();
    });
    it('shows rate-limit retry time and leaves another browser storage untouched', async () => {
        mockFetch((url, init) =>
            url.endsWith('/guest') && init?.method === 'POST'
                ? {
                      status: 429,
                      body: {
                          error: {
                              code: 'rate_limited',
                              message: 'secret server text',
                              request_id: 'r',
                          },
                      },
                  }
                : { status: 200, body: anon },
        );
        const user = userEvent.setup();
        renderApp();
        await user.click(
            await screen.findByRole('button', { name: /continue as guest/i }),
        );
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Too many attempts. Please wait 0 seconds',
        );
        expect(screen.getByRole('alert')).not.toHaveTextContent(
            'secret server text',
        );
    });
    it('maps auth_error to fixed text and removes the query value', async () => {
        window.history.replaceState(null, '', '/?auth_error=secret_raw_value');
        mockFetch(() => ({ status: 200, body: anon }));
        renderApp();
        expect(
            await screen.findByText(/sign-in could not be completed/i),
        ).toBeInTheDocument();
        await waitFor(() => expect(window.location.search).toBe(''));
        expect(document.body).not.toHaveTextContent('secret_raw_value');
    });
    it('signs out with in-memory CSRF and clears authenticated content', async () => {
        let sessionCalls = 0;
        const posts: RequestInit[] = [];
        mockFetch((url, init) => {
            if (url.endsWith('/session'))
                return {
                    status: 200,
                    body: ++sessionCalls === 1 ? signed : anon,
                };
            if (url.endsWith('/logout')) {
                posts.push(init ?? {});
                return { status: 204 };
            }
            return { status: 200, body: anon };
        });
        const user = userEvent.setup();
        renderApp();
        await user.click(
            await screen.findByRole('button', { name: 'Sign out' }),
        );
        expect(
            await screen.findByRole('link', { name: 'Continue with Google' }),
        ).toBeInTheDocument();
        expect(posts[0]?.headers).toMatchObject({
            'X-CSRF-Token': 'csrf-private',
        });
    });
    it('shows the catch-all 404 route', async () => {
        window.history.replaceState(null, '', '/unknown/deep/path');
        mockFetch(() => ({ status: 200, body: anon }));
        renderApp();
        expect(
            await screen.findByRole('heading', { name: 'Page not found' }),
        ).toBeInTheDocument();
    });
    it('loads directly at root with keyboard accessible controls', async () => {
        mockFetch(() => ({ status: 200, body: anon }));
        renderApp();
        const user = userEvent.setup();
        const link = await screen.findByRole('link', {
            name: 'Continue with Google',
        });
        const activated = vi.fn();
        link.addEventListener('click', (event) => {
            event.preventDefault();
            activated();
        });
        await user.tab();
        expect(document.activeElement).toBe(link);
        await user.keyboard('{Enter}');
        expect(activated).toHaveBeenCalledOnce();
        expect(link).toHaveAttribute('href', '/api/auth/google/login');
        expect(localStorage.length).toBe(0);
        expect(sessionStorage.length).toBe(0);
        expect(document.cookie).toBe('');
    });
    it('has no axe violations on the landing page', async () => {
        mockFetch(() => ({ status: 200, body: anon }));
        renderApp();
        await screen.findByRole('link', { name: 'Continue with Google' });
        expect((await axe.run(document.body)).violations).toEqual([]);
    });
    it('has no axe violations in the authenticated guest shell', async () => {
        mockFetch(() => ({ status: 200, body: signed }));
        renderApp();
        await screen.findByRole('heading', { name: /welcome/i });
        expect((await axe.run(document.body)).violations).toEqual([]);
    });
    it('has no axe violations while loading or when the API is unavailable', async () => {
        mockFetch(() => new Promise(() => undefined));
        renderApp();
        await screen.findByText(/loading your session/i);
        expect((await axe.run(document.body)).violations).toEqual([]);
        cleanup();
        mockFetch(() => Promise.reject(new Error('offline')));
        renderApp();
        await screen.findByRole('heading', {
            name: /could not load your session/i,
        });
        expect((await axe.run(document.body)).violations).toEqual([]);
    });
    it('refetches at session expiry and announces that the session expired', async () => {
        let sessions = 0;
        const expiring = {
            ...signed,
            session_expires_at: new Date(Date.now() + 75).toISOString(),
        };
        mockFetch((url) =>
            url.endsWith('/session')
                ? {
                      status: 200,
                      body: ++sessions === 1 ? expiring : anon,
                  }
                : { status: 204 },
        );
        renderApp();
        expect(
            await screen.findByRole('heading', { name: /welcome/i }),
        ).toBeInTheDocument();
        expect(
            await screen.findByText('Your session has expired.'),
        ).toHaveAttribute('role', 'status');
        expect(sessions).toBe(2);
    });
    it('treats a 401 from guest creation as signed out', async () => {
        mockFetch((url, init) =>
            url.endsWith('/guest') && init?.method === 'POST'
                ? { status: 401, body: { error: { code: 'unauthorized' } } }
                : { status: 200, body: anon },
        );
        const user = userEvent.setup();
        renderApp();
        const guest = await screen.findByRole('button', {
            name: /continue as guest/i,
        });
        await user.click(guest);
        expect(
            await screen.findByRole('link', { name: 'Continue with Google' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Sign out' })).toBeNull();
    });
    it('treats a 401 from logout as signed out', async () => {
        let sessions = 0;
        mockFetch((url) => {
            if (url.endsWith('/session')) {
                sessions += 1;
                return {
                    status: 200,
                    body: sessions === 1 ? signed : anon,
                };
            }
            return { status: 401, body: { error: { code: 'unauthorized' } } };
        });
        const user = userEvent.setup();
        renderApp();
        await user.click(
            await screen.findByRole('button', { name: 'Sign out' }),
        );
        expect(
            await screen.findByRole('link', { name: 'Continue with Google' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Sign out' })).toBeNull();
    });
    it('refetches after csrf_failed, shows a fixed error, and does not retry logout', async () => {
        let sessions = 0;
        let logouts = 0;
        mockFetch((url) => {
            if (url.endsWith('/session')) {
                sessions += 1;
                return { status: 200, body: signed };
            }
            logouts += 1;
            return {
                status: 403,
                body: {
                    error: {
                        code: 'csrf_failed',
                        message: 'raw backend text',
                        request_id: 'csrf-request',
                    },
                },
            };
        });
        const user = userEvent.setup();
        renderApp();
        await user.click(
            await screen.findByRole('button', { name: 'Sign out' }),
        );
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Your security check expired.',
        );
        expect(screen.getByRole('alert')).not.toHaveTextContent(
            'raw backend text',
        );
        expect(sessions).toBe(2);
        expect(logouts).toBe(1);
    });
    it.each([
        [
            'authentication_failed',
            'Sign-in could not be completed. Please try again.',
        ],
        [
            'access_denied',
            'Sign-in was cancelled. You can try again whenever you are ready.',
        ],
        [
            'service_unavailable',
            'Sign-in is temporarily unavailable. Please try again.',
        ],
    ])(
        'maps known auth error %s and removes it from the URL',
        async (code, message) => {
            window.history.replaceState(null, '', `/?auth_error=${code}`);
            mockFetch(() => ({ status: 200, body: anon }));
            renderApp();
            expect(await screen.findByRole('status')).toHaveTextContent(
                message,
            );
            await waitFor(() => expect(window.location.search).toBe(''));
            expect(document.body).not.toHaveTextContent(code);
        },
    );
    it('shows the Retry-After value in the rate-limit message', async () => {
        mockFetch((url, init) =>
            url.endsWith('/guest') && init?.method === 'POST'
                ? {
                      status: 429,
                      headers: { 'Retry-After': '23' },
                      body: {
                          error: {
                              code: 'rate_limited',
                              message: 'raw rate limit text',
                          },
                      },
                  }
                : { status: 200, body: anon },
        );
        const user = userEvent.setup();
        renderApp();
        await user.click(
            await screen.findByRole('button', { name: /continue as guest/i }),
        );
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Please wait 23 seconds',
        );
    });
    it('does not write browser storage or cookies during guest, logout, or error flows', async () => {
        const storageWrite = vi.spyOn(Storage.prototype, 'setItem');
        const cookieWrite = vi.spyOn(Document.prototype, 'cookie', 'set');
        let guestCalls = 0;
        mockFetch((url, init) => {
            if (url.endsWith('/guest') && init?.method === 'POST') {
                guestCalls += 1;
                return guestCalls === 1
                    ? { status: 201, body: signed }
                    : {
                          status: 503,
                          body: { error: { code: 'service_unavailable' } },
                      };
            }
            if (url.endsWith('/logout')) return { status: 204 };
            return { status: 200, body: anon };
        });
        const user = userEvent.setup();
        renderApp();
        await user.click(
            await screen.findByRole('button', { name: /continue as guest/i }),
        );
        await user.click(
            await screen.findByRole('button', { name: 'Sign out' }),
        );
        await user.click(
            await screen.findByRole('button', { name: /continue as guest/i }),
        );
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'The service is temporarily unavailable.',
        );
        expect(storageWrite).not.toHaveBeenCalled();
        expect(cookieWrite).not.toHaveBeenCalled();
    });
    it('operates the guest and sign-out actions with keyboard only', async () => {
        mockFetch((url, init) =>
            url.endsWith('/guest') && init?.method === 'POST'
                ? { status: 201, body: signed }
                : url.endsWith('/logout')
                  ? { status: 204 }
                  : { status: 200, body: anon },
        );
        const user = userEvent.setup();
        renderApp();
        const login = await screen.findByRole('link', {
            name: 'Continue with Google',
        });
        await user.tab();
        expect(document.activeElement).toBe(login);
        await user.tab();
        expect(document.activeElement).toHaveAccessibleName(
            'Continue as guest',
        );
        await user.keyboard('{Enter}');
        expect(
            await screen.findByRole('heading', { name: /welcome/i }),
        ).toBeInTheDocument();
        await user.tab();
        await user.tab();
        expect(document.activeElement).toHaveAccessibleName('Sign out');
        await user.keyboard('{Enter}');
        expect(
            await screen.findByRole('link', { name: 'Continue with Google' }),
        ).toBeInTheDocument();
    });
    it('retries session loading by keyboard', async () => {
        let calls = 0;
        mockFetch(() =>
            ++calls === 1
                ? Promise.reject(new Error('offline'))
                : { status: 200, body: anon },
        );
        const user = userEvent.setup();
        renderApp();
        const retry = await screen.findByRole('button', { name: 'Retry' });
        await user.tab();
        expect(document.activeElement).toBe(retry);
        await user.keyboard('{Enter}');
        expect(
            await screen.findByRole('link', { name: 'Continue with Google' }),
        ).toBeInTheDocument();
        expect(calls).toBe(2);
    });
});
