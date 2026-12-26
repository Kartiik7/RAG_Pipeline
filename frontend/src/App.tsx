import { useEffect, useRef, useState } from 'react';
import { BrowserRouter, Link, Route, Routes } from 'react-router-dom';
import { ApiError } from './api/client';
import type { Provider } from './api/client';
import { useAuth } from './auth/AuthContext';
import { APP_NAME, AUTH_ERROR_MESSAGES, PRODUCT_NOTICE } from './content';

function errorText(error: ApiError | null): string {
    if (!error) return 'Something went wrong. Please try again.';
    if (error.code === 'rate_limited')
        return `Too many attempts. Please wait ${error.retryAfterSeconds ?? 0} seconds and try again.`;
    if (error.code === 'quota_exceeded')
        return 'The guest service has reached its daily limit. Please try again later.';
    if (error.code === 'csrf_failed')
        return 'Your security check expired. Your session was refreshed; please try again.';
    if (error.status === 401)
        return 'Your session has ended. Please sign in again.';
    if (error.status === 503 || error.code === 'service_unavailable')
        return 'The service is temporarily unavailable. Please try again.';
    if (error.kind === 'timeout')
        return 'The request took too long. Please try again.';
    if (error.kind === 'network')
        return 'Could not reach the service. Check your connection and try again.';
    if (error.kind === 'invalid_response')
        return 'The service returned an unexpected response. Please try again.';
    return 'The request could not be completed. Please try again.';
}

function AuthErrorMessage() {
    const [message] = useState<string | null>(() => {
        const value = new URLSearchParams(window.location.search).get(
            'auth_error',
        );
        return value === null
            ? null
            : (AUTH_ERROR_MESSAGES[value] ??
                  'Sign-in could not be completed. Please try again.');
    });
    useEffect(() => {
        const params = new URLSearchParams(window.location.search);
        if (params.has('auth_error')) {
            params.delete('auth_error');
            const query = params.toString();
            window.history.replaceState(
                null,
                '',
                `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash}`,
            );
        }
    }, []);
    return message ? (
        <p className="notice error" role="status">
            {message}
        </p>
    ) : null;
}

function Notice() {
    return (
        <aside className="notice" aria-labelledby="notice-title">
            <h2 id="notice-title">Before you begin</h2>
            <ul>
                {PRODUCT_NOTICE.map((line) => (
                    <li key={line}>{line}</li>
                ))}
            </ul>
        </aside>
    );
}

function ProviderLink({ provider }: { provider: Provider }) {
    const name = provider === 'google' ? 'Google' : 'GitHub';
    return (
        <a className="button secondary" href={`/api/auth/${provider}/login`}>
            Continue with {name}
        </a>
    );
}

function Landing() {
    const auth = useAuth();
    const heading = useRef<HTMLHeadingElement>(null);
    useEffect(() => {
        if (auth.notice) heading.current?.focus();
    }, [auth.notice]);
    return (
        <main className="page">
            <h1 ref={heading} tabIndex={-1}>
                {APP_NAME}
            </h1>
            <p className="lead">
                Ask questions about your own PDFs and get answers with page
                citations.
            </p>
            <AuthErrorMessage />
            {auth.notice && (
                <p className="notice" role="status">
                    {auth.notice}
                </p>
            )}
            {auth.error && (
                <div className="notice error" role="alert">
                    <p>
                        {errorText(auth.error)}
                        {auth.error.requestId && (
                            <>
                                {' '}
                                Request ID: <code>{auth.error.requestId}</code>
                            </>
                        )}
                    </p>
                    <button
                        className="button secondary"
                        onClick={() => void auth.refresh()}
                    >
                        Retry
                    </button>
                </div>
            )}
            <div className="actions" aria-label="Sign in options">
                {auth.session?.providers?.map((provider) => (
                    <ProviderLink key={provider} provider={provider} />
                ))}
                {auth.session?.guest_enabled && (
                    <button
                        className="button primary"
                        disabled={auth.guestStarting}
                        aria-busy={auth.guestStarting}
                        onClick={() => void auth.startGuest()}
                    >
                        Continue as guest
                    </button>
                )}
            </div>
            {auth.session &&
                auth.session.providers?.length === 0 &&
                !auth.session.guest_enabled && (
                    <p>
                        No sign-in methods are currently available. Please try
                        again later.
                    </p>
                )}
            {auth.error && auth.error.code === 'rate_limited' && (
                <p role="status">
                    You can try again in {auth.error.retryAfterSeconds ?? 0}{' '}
                    seconds.
                </p>
            )}
            <Notice />
        </main>
    );
}

function GuestBanner() {
    const { session } = useAuth();
    if (session?.user?.kind !== 'guest') return null;
    return (
        <div className="guest-banner" role="status">
            Guest workspace: your temporary data will be deleted when this
            session ends.
        </div>
    );
}

function SignedIn() {
    const auth = useAuth();
    const user = auth.session?.user;
    const workspace = auth.session?.workspace;
    return (
        <main className="page">
            <header className="topbar">
                <a className="brand" href="/">
                    {APP_NAME}
                </a>
                <div className="identity">
                    <span>{user?.display_name}</span>
                    <span className="badge">
                        {user?.kind === 'guest' ? 'Guest' : 'Account'}
                    </span>
                    <button
                        className="button secondary"
                        onClick={() => void auth.logout()}
                    >
                        Sign out
                    </button>
                </div>
            </header>
            <GuestBanner />
            {auth.error && (
                <p className="notice error" role="alert">
                    {errorText(auth.error)}
                    {auth.error.requestId && (
                        <>
                            {' '}
                            Request ID: <code>{auth.error.requestId}</code>
                        </>
                    )}
                </p>
            )}
            {auth.notice && (
                <p className="notice" role="status">
                    {auth.notice}
                </p>
            )}
            <h1>
                {user?.display_name
                    ? `Welcome, ${user.display_name}`
                    : 'Welcome'}
            </h1>
            <p>
                You are signed in to the <strong>{workspace?.name}</strong>{' '}
                workspace.
            </p>
            {user?.kind === 'guest' && auth.session?.session_expires_at && (
                <p>
                    Guest session ends at{' '}
                    <time dateTime={auth.session.session_expires_at}>
                        {new Date(
                            auth.session.session_expires_at,
                        ).toLocaleString()}
                    </time>
                    .
                </p>
            )}
        </main>
    );
}

function NotFound() {
    return (
        <main className="page">
            <h1>Page not found</h1>
            <p>The page you requested does not exist.</p>
            <Link to="/">Return to the home page</Link>
        </main>
    );
}

export function App() {
    const auth = useAuth();
    if (auth.status === 'loading')
        return (
            <main className="page" aria-live="polite">
                <h1>{APP_NAME}</h1>
                <p>Loading your session…</p>
            </main>
        );
    if (auth.status === 'error')
        return (
            <main className="page" aria-live="polite">
                <h1>{APP_NAME}</h1>
                <h2>We could not load your session</h2>
                <p>
                    {errorText(auth.error)}
                    {auth.error?.requestId && (
                        <>
                            {' '}
                            Request ID: <code>{auth.error.requestId}</code>
                        </>
                    )}
                </p>
                <button
                    className="button primary"
                    onClick={() => void auth.refresh()}
                >
                    Retry
                </button>
            </main>
        );
    return (
        <BrowserRouter>
            <Routes>
                <Route
                    path="/"
                    element={
                        auth.status === 'authenticated' ? (
                            <SignedIn />
                        ) : (
                            <Landing />
                        )
                    }
                />
                <Route path="*" element={<NotFound />} />
            </Routes>
        </BrowserRouter>
    );
}
