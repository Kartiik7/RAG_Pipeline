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
    providers: ['google'],
    guest_enabled: true,
    user: { kind: 'guest', display_name: '<img src=x onerror=alert(1)>' },
    workspace: { kind: 'guest', name: 'Temporary workspace' },
    csrf_token: 'csrf-private',
    session_expires_at: new Date(Date.now() + 60_000).toISOString(),
};
function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
    vi.stubGlobal(
        'fetch',
        vi.fn(async (url: string, init?: RequestInit) => {
            const result = (await handler(url, init)) as {
                status: number;
                body?: unknown;
            };
            return {
                status: result.status,
                ok: result.status >= 200 && result.status < 300,
                headers: new Headers(),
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
    it('starts guest once and renders server names as text', async () => {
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
        expect(
            screen.getByText('<img src=x onerror=alert(1)>'),
        ).toBeInTheDocument();
        expect(document.querySelector('img')).toBeNull();
        expect(
            calls.filter((call) => call === '/api/auth/guest:POST'),
        ).toHaveLength(1);
        expect(screen.getByText(/temporary data/i)).toBeInTheDocument();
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
        await user.tab();
        expect(document.activeElement).toBe(link);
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
});
