import '@/features/auth/authFonts'
import { API_URL } from '@/lib/config'

/**
 * Sign-in is a blank catalogue card, and /welcome is the same card filled in,
 * so signing up reads as completing one card rather than crossing two screens.
 * The card is the only bold thing on the page: the field around it stays empty.
 */
export function LoginPage() {
    const signIn = (provider: 'google' | 'github') => () => {
        window.location.href = `${API_URL}/auth/${provider}/login`
    }

    return (
        <main className="auth-surface min-h-screen flex items-center justify-center px-4 py-12 sm:px-6">
            <div className="relative w-full max-w-[35rem]">
                {/* The rest of the stack. Solid, darker stock rather than
                    translucent ivory, so they read as paper further back. */}
                <div aria-hidden className="auth-pile-card auth-pile-card--back" />
                <div aria-hidden className="auth-pile-card auth-pile-card--middle" />

                {/* The drop-shadow lives on a wrapper because the rod hole is a
                    mask on the card, and a mask clips the card's own shadow. */}
                <div className="auth-login-lift auth-rise">
                    <section className="auth-card auth-login-card">
                        {/* Call number position. The handle is chosen on the
                            next screen; this is where it will be typed. */}
                        <p aria-hidden className="auth-callno text-[13px]">
                            <span className="auth-stamp">@</span>
                            <span style={{ color: 'var(--ink-soft)' }}>yourhandle</span>
                        </p>

                        <h1 className="auth-wordmark">Paperstack</h1>
                        <p className="auth-typed">
                            Read, annotate, and ask questions of your papers.
                        </p>

                        <div className="mt-auto pt-6 flex flex-col gap-2.5 sm:flex-row sm:gap-3">
                            <button
                                type="button"
                                onClick={signIn('google')}
                                className="auth-signin auth-signin--primary"
                            >
                                <svg aria-hidden viewBox="0 0 24 24" className="w-4 h-4" fill="none">
                                    <path d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" fill="#4285F4" />
                                    <path d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" fill="#34A853" />
                                    <path d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" fill="#FBBC05" />
                                    <path d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" fill="#EA4335" />
                                </svg>
                                Continue with Google
                            </button>

                            <button
                                type="button"
                                onClick={signIn('github')}
                                className="auth-signin auth-signin--secondary"
                            >
                                <svg aria-hidden viewBox="0 0 24 24" className="w-4 h-4 fill-current">
                                    <path d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.531 1.032 1.531 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0 1 12 6.844a9.59 9.59 0 0 1 2.504.337c1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.02 10.02 0 0 0 22 12.017C22 6.484 17.522 2 12 2z" />
                                </svg>
                                Continue with GitHub
                            </button>
                        </div>
                    </section>
                </div>
            </div>
        </main>
    )
}
