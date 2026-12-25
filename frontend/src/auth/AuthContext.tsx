import {
    createContext,
    useCallback,
    useContext,
    useEffect,
    useMemo,
    useRef,
    useState,
} from 'react';
import {
    ApiError,
    getSession,
    logout as apiLogout,
    startGuest,
} from '../api/client';
import type { SessionResponse } from '../api/client';

type Status = 'loading' | 'anonymous' | 'authenticated' | 'error';
interface AuthState {
    status: Status;
    session: SessionResponse | null;
    notice: string | null;
    error: ApiError | null;
}
interface AuthContextValue extends AuthState {
    refresh: () => Promise<void>;
    startGuest: () => Promise<void>;
    logout: () => Promise<void>;
    csrfToken: string | null;
    guestStarting: boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
    const [state, setState] = useState<AuthState>({
        status: 'loading',
        session: null,
        notice: null,
        error: null,
    });
    const [guestStarting, setGuestStarting] = useState(false);
    const loadGeneration = useRef(0);

    const accept = useCallback(
        (session: SessionResponse, notice: string | null = null) => {
            setState({
                status: session.authenticated ? 'authenticated' : 'anonymous',
                session,
                notice,
                error: null,
            });
        },
        [],
    );

    const refresh = useCallback(async () => {
        const generation = ++loadGeneration.current;
        try {
            const session = await getSession();
            if (generation === loadGeneration.current) accept(session);
        } catch (error) {
            if (generation === loadGeneration.current) {
                if (error instanceof ApiError && error.status === 401) {
                    accept({
                        authenticated: false,
                        providers: [],
                        guest_enabled: false,
                    });
                } else
                    setState({
                        status: 'error',
                        session: null,
                        notice: null,
                        error:
                            error instanceof ApiError
                                ? error
                                : new ApiError(
                                      'network',
                                      'The service could not be reached.',
                                  ),
                    });
            }
        }
    }, [accept]);

    useEffect(() => {
        void Promise.resolve().then(refresh);
    }, [refresh]);

    useEffect(() => {
        const expiry = state.session?.authenticated
            ? Date.parse(state.session.session_expires_at ?? '')
            : NaN;
        if (!Number.isFinite(expiry)) return;
        const refreshAtExpiry = () => {
            void getSession()
                .then((session) =>
                    accept(
                        session,
                        session.authenticated
                            ? null
                            : 'Your session has expired.',
                    ),
                )
                .catch((error) =>
                    setState({
                        status: 'error',
                        session: null,
                        notice: null,
                        error:
                            error instanceof ApiError
                                ? error
                                : new ApiError(
                                      'network',
                                      'The service could not be reached.',
                                  ),
                    }),
                );
        };
        const timeout = window.setTimeout(
            refreshAtExpiry,
            Math.max(0, Math.min(expiry - Date.now(), 2_147_000_000)),
        );
        return () => window.clearTimeout(timeout);
    }, [accept, state.session]);

    const guest = useCallback(async () => {
        if (guestStarting) return;
        setGuestStarting(true);
        try {
            accept(await startGuest());
        } catch (error) {
            const failure =
                error instanceof ApiError
                    ? error
                    : new ApiError(
                          'network',
                          'The service could not be reached.',
                      );
            if (failure.status === 401) {
                accept({
                    authenticated: false,
                    providers: state.session?.providers ?? [],
                    guest_enabled: false,
                });
                return;
            }
            if (failure.code === 'csrf_failed') await refresh();
            setState((previous) => ({
                ...previous,
                notice: null,
                error: failure,
            }));
        } finally {
            setGuestStarting(false);
        }
    }, [accept, guestStarting, refresh, state.session?.providers]);

    const signOut = useCallback(async () => {
        const token = state.session?.authenticated
            ? state.session.csrf_token
            : undefined;
        if (!token) return;
        try {
            await apiLogout(token);
            accept(
                {
                    authenticated: false,
                    providers: state.session?.providers ?? [],
                    guest_enabled: state.session?.guest_enabled ?? false,
                },
                'You have signed out.',
            );
        } catch (error) {
            const failure =
                error instanceof ApiError
                    ? error
                    : new ApiError(
                          'network',
                          'The service could not be reached.',
                      );
            if (failure.status === 401)
                accept({
                    authenticated: false,
                    providers: state.session?.providers ?? [],
                    guest_enabled: false,
                });
            else {
                if (failure.code === 'csrf_failed') await refresh();
                setState((previous) => ({ ...previous, error: failure }));
            }
        }
    }, [accept, refresh, state.session]);

    const value = useMemo(
        () => ({
            ...state,
            refresh,
            startGuest: guest,
            logout: signOut,
            guestStarting,
            csrfToken: state.session?.authenticated
                ? (state.session.csrf_token ?? null)
                : null,
        }),
        [state, refresh, guest, signOut, guestStarting],
    );
    return (
        <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
    );
}

export function useAuth() {
    const context = useContext(AuthContext);
    if (!context) throw new Error('useAuth must be used inside AuthProvider.');
    return context;
}
