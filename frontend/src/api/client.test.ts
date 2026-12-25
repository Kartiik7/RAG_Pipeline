import { afterEach, describe, expect, it, vi } from 'vitest';
import { getSession, startGuest, logout } from './client';

const anonymous = {
    authenticated: false,
    providers: ['google'],
    guest_enabled: true,
};
function response(
    status: number,
    body: unknown,
    headers: Record<string, string> = {},
) {
    return {
        status,
        ok: status >= 200 && status < 300,
        headers: new Headers(headers),
        json: async () => body,
    };
}

describe('API client', () => {
    afterEach(() => {
        vi.unstubAllGlobals();
        vi.useRealTimers();
    });
    it('parses the API error envelope and Retry-After', async () => {
        vi.stubGlobal(
            'fetch',
            vi.fn().mockResolvedValue(
                response(
                    429,
                    {
                        error: {
                            code: 'rate_limited',
                            message: 'wait',
                            request_id: 'req-1',
                        },
                    },
                    { 'Retry-After': '17' },
                ),
            ),
        );
        await expect(startGuest()).rejects.toMatchObject({
            kind: 'http',
            code: 'rate_limited',
            requestId: 'req-1',
            retryAfterSeconds: 17,
        });
    });
    it('distinguishes network failure', async () => {
        vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('network')));
        await expect(getSession()).rejects.toMatchObject({ kind: 'network' });
    });
    it('distinguishes a non-JSON response', async () => {
        vi.stubGlobal(
            'fetch',
            vi.fn().mockResolvedValue({
                status: 502,
                ok: false,
                headers: new Headers(),
                json: async () => {
                    throw new Error();
                },
            }),
        );
        await expect(getSession()).rejects.toMatchObject({
            kind: 'invalid_response',
        });
    });
    it('rejects unexpected response shapes', async () => {
        vi.stubGlobal(
            'fetch',
            vi
                .fn()
                .mockResolvedValue(
                    response(200, { ...anonymous, providers: ['other'] }),
                ),
        );
        await expect(getSession()).rejects.toMatchObject({
            kind: 'invalid_response',
        });
    });
    it('accepts the backend authenticated guest session shape', async () => {
        const guestSession = {
            authenticated: true,
            user: { kind: 'guest', display_name: null },
            workspace: { kind: 'guest', name: 'Guest workspace' },
            csrf_token: 'csrf-token',
            session_expires_at: new Date(Date.now() + 60_000).toISOString(),
        };
        vi.stubGlobal(
            'fetch',
            vi.fn().mockResolvedValue(response(200, guestSession)),
        );
        await expect(getSession()).resolves.toMatchObject(guestSession);
    });
    it('times out and does not retry an unsafe request', async () => {
        vi.useFakeTimers();
        const fetch = vi.fn(
            (_path: string, init: RequestInit) =>
                new Promise((_resolve, reject) =>
                    init.signal?.addEventListener('abort', () =>
                        reject(new Error('aborted')),
                    ),
                ),
        );
        vi.stubGlobal('fetch', fetch);
        const pending = startGuest();
        const assertion = expect(pending).rejects.toMatchObject({
            kind: 'timeout',
        });
        await vi.advanceTimersByTimeAsync(15_000);
        await assertion;
        expect(fetch).toHaveBeenCalledTimes(1);
    });
    it('sends same-origin credentials and CSRF only on logout', async () => {
        const fetch = vi.fn().mockResolvedValue(response(204, undefined));
        vi.stubGlobal('fetch', fetch);
        await logout('in-memory-token');
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(fetch.mock.calls[0]?.[1]).toMatchObject({
            credentials: 'same-origin',
            method: 'POST',
        });
        expect(fetch.mock.calls[0]?.[1]?.headers).toMatchObject({
            'X-CSRF-Token': 'in-memory-token',
        });
    });
});
