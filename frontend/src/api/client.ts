export type Provider = 'google' | 'github';

export interface SessionResponse {
    authenticated: boolean;
    providers?: Provider[];
    guest_enabled?: boolean;
    user?: { kind: 'registered' | 'guest'; display_name: string | null };
    workspace?: { kind: string; name: string };
    csrf_token?: string;
    session_expires_at?: string;
}

export type ApiFailureKind =
    'http' | 'network' | 'invalid_response' | 'timeout';

export class ApiError extends Error {
    constructor(
        readonly kind: ApiFailureKind,
        message: string,
        readonly status?: number,
        readonly code?: string,
        readonly requestId?: string,
        readonly retryAfterSeconds?: number,
    ) {
        super(message);
        this.name = 'ApiError';
    }
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isProvider(value: unknown): value is Provider {
    return value === 'google' || value === 'github';
}

function isSession(value: unknown): value is SessionResponse {
    if (!isRecord(value) || typeof value.authenticated !== 'boolean')
        return false;
    if (!value.authenticated) {
        return (
            Array.isArray(value.providers) &&
            value.providers.every(isProvider) &&
            typeof value.guest_enabled === 'boolean' &&
            value.user === undefined &&
            value.workspace === undefined
        );
    }
    return (
        isRecord(value.user) &&
        (value.user.kind === 'registered' || value.user.kind === 'guest') &&
        (typeof value.user.display_name === 'string' ||
            value.user.display_name === null) &&
        isRecord(value.workspace) &&
        typeof value.workspace.kind === 'string' &&
        typeof value.workspace.name === 'string' &&
        typeof value.csrf_token === 'string' &&
        typeof value.session_expires_at === 'string' &&
        !Number.isNaN(Date.parse(value.session_expires_at))
    );
}

async function request(
    path: string,
    init: RequestInit = {},
): Promise<Response> {
    const controller = new AbortController();
    let timedOut = false;
    const timer = window.setTimeout(() => {
        timedOut = true;
        controller.abort();
    }, 15_000);
    try {
        return await fetch(path, {
            ...init,
            credentials: 'same-origin',
            headers: {
                Accept: 'application/json',
                ...(init.body ? { 'Content-Type': 'application/json' } : {}),
                ...init.headers,
            },
            signal: controller.signal,
        });
    } catch {
        if (timedOut) throw new ApiError('timeout', 'The request timed out.');
        throw new ApiError('network', 'The service could not be reached.');
    } finally {
        window.clearTimeout(timer);
    }
}

async function parse(response: Response): Promise<unknown> {
    if (response.status === 204) return undefined;
    try {
        return (await response.json()) as unknown;
    } catch {
        throw new ApiError(
            'invalid_response',
            'The service returned an unexpected response.',
            response.status,
        );
    }
}

async function checked(path: string, init: RequestInit = {}): Promise<unknown> {
    const response = await request(path, init);
    const data = await parse(response);
    if (!response.ok) {
        const error =
            isRecord(data) && isRecord(data.error) ? data.error : undefined;
        const code = typeof error?.code === 'string' ? error.code : undefined;
        const message =
            typeof error?.message === 'string'
                ? error.message
                : 'The request could not be completed.';
        const requestId =
            typeof error?.request_id === 'string'
                ? error.request_id
                : undefined;
        const retryHeader = response.headers.get('Retry-After');
        const retryAfter =
            retryHeader && /^\d+$/.test(retryHeader)
                ? Number(retryHeader)
                : undefined;
        throw new ApiError(
            'http',
            message,
            response.status,
            code,
            requestId,
            retryAfter,
        );
    }
    return data;
}

function checkedSession(value: unknown): SessionResponse {
    if (!isSession(value))
        throw new ApiError(
            'invalid_response',
            'The service returned an unexpected response.',
        );
    return value;
}

export async function getSession(): Promise<SessionResponse> {
    return checkedSession(await checked('/api/auth/session'));
}

export async function startGuest(): Promise<SessionResponse> {
    return checkedSession(await checked('/api/auth/guest', { method: 'POST' }));
}

export async function logout(csrfToken: string): Promise<void> {
    await checked('/api/auth/logout', {
        method: 'POST',
        headers: { 'X-CSRF-Token': csrfToken },
    });
}
