import '@/features/auth/authFonts'
import { API_URL } from '@/lib/config'

/**
 * The stack you are about to join. Ambient and aria-hidden — it carries the
 * idea, the two buttons carry the job, and it must never compete with them.
 */
function CardStack() {
    return (
        <div aria-hidden className="relative h-28 w-56 mx-auto mb-2">
            {[
                { i: 0, rotate: -7, x: -14, y: 10, opacity: 0.28 },
                { i: 1, rotate: -3, x: -6, y: 5, opacity: 0.5 },
                { i: 2, rotate: 0, x: 0, y: 0, opacity: 1 },
            ].map(({ i, rotate, x, y, opacity }) => (
                <div
                    key={i}
                    className="auth-card absolute inset-0"
                    style={{
                        transform: `translate(${x}px, ${y}px) rotate(${rotate}deg)`,
                        opacity,
                    }}
                >
                    {i === 2 && (
                        <div className="p-3 flex flex-col gap-2">
                            <div className="auth-callno text-[11px] auth-stamp">
                                @yourhandle
                            </div>
                            <div className="auth-rule" />
                            <div className="auth-rule" />
                            <div className="auth-rule" />
                        </div>
                    )}
                </div>
            ))}
        </div>
    )
}

export function LoginPage() {
    const handleGoogleLogin = () => {
        window.location.href = `${API_URL}/auth/google/login`
    }

    const handleGithubLogin = () => {
        window.location.href = `${API_URL}/auth/github/login`
    }

    return (
        <div className="auth-surface min-h-screen flex items-center justify-center px-6 py-12">
            <div className="w-full max-w-sm flex flex-col gap-10">
                <div className="flex flex-col items-center gap-5">
                    <CardStack />
                    <div className="flex flex-col items-center gap-2">
                        <h1
                            className="text-4xl tracking-tight"
                            style={{ fontWeight: 500 }}
                        >
                            Paperstack
                        </h1>
                        {/* .auth-label colours itself with --ink-soft, which is a
                            colour for text *on the card*. On the dark field it
                            measured 2.29:1 — below AA, and this is 10px uppercase
                            which needs more contrast than body text, not less.
                            Same treatment as the explainer below. */}
                        <p
                            className="auth-label"
                            style={{ color: 'rgba(242, 240, 233, 0.72)' }}
                        >
                            A catalogue for your papers
                        </p>
                    </div>
                </div>

                <div className="flex flex-col gap-3">
                    <button
                        onClick={handleGoogleLogin}
                        className="flex items-center justify-center gap-3 w-full rounded-sm py-3 px-4 text-sm font-medium transition-opacity hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2"
                        style={{
                            background: 'var(--stock)',
                            color: 'var(--ink)',
                            outlineColor: 'var(--stamp)',
                        }}
                    >
                        <svg viewBox="0 0 24 24" className="w-4 h-4" fill="none">
                            <path d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" fill="#4285F4" />
                            <path d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" fill="#34A853" />
                            <path d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" fill="#FBBC05" />
                            <path d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" fill="#EA4335" />
                        </svg>
                        Continue with Google
                    </button>

                    <button
                        onClick={handleGithubLogin}
                        className="flex items-center justify-center gap-3 w-full rounded-sm py-3 px-4 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2"
                        style={{
                            background: 'transparent',
                            color: 'var(--stock)',
                            border: '1px solid rgba(242, 240, 233, 0.28)',
                            outlineColor: 'var(--stamp)',
                        }}
                    >
                        <svg viewBox="0 0 24 24" className="w-4 h-4 fill-current">
                            <path d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.531 1.032 1.531 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0 1 12 6.844a9.59 9.59 0 0 1 2.504.337c1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.02 10.02 0 0 0 22 12.017C22 6.484 17.522 2 12 2z" />
                        </svg>
                        Continue with GitHub
                    </button>
                </div>

                <p
                    className="text-xs text-center leading-relaxed"
                    style={{ color: 'rgba(242, 240, 233, 0.55)' }}
                >
                    Google keeps your PDFs in Drive. GitHub keeps them in a private repo.
                </p>
            </div>
        </div>
    )
}
