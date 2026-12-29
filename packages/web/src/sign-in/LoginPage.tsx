import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { loginRoute } from '@/router'
import { Problem } from '@/ui/Field'

/** The server sends people back here with one of these (app/modules/auth). */
const problems: Record<string, string> = {
  expired: 'Signing in took too long, so it was stopped. Try again.',
  cancelled: 'You didn’t finish signing in. Try again when you like.',
  use_github: 'You already have an account with this email address. Continue with GitHub, as you did before.',
  use_google: 'You already have an account with this email address. Continue with Google, as you did before.',
  not_invited: 'The new Paperstack isn’t open to everyone yet, and this account isn’t on the list.',
}

export function LoginPage() {
  const { error, next } = loginRoute.useSearch()
  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <title>Sign in | Paperstack</title>
      <div className="relative w-full max-w-[35rem]">
        <div aria-hidden className="card absolute inset-0 -translate-y-4 scale-x-94 bg-rule" />
        <div aria-hidden className="card absolute inset-0 -translate-y-2 scale-x-97 bg-stock-raised" />
        <section className="card relative flex flex-col gap-4 px-6 pt-6 pb-4 sm:px-10">
          <p aria-hidden className="border-b border-rule pb-2 font-mono text-soft">
            @yourhandle
          </p>
          <h1 className="font-serif text-5xl leading-none tracking-[-0.02em]">Paperstack</h1>
          <p className="text-[0.9375rem]">Read, annotate, and ask questions of your papers.</p>
          {error && (
            <Problem>{problems[error] ?? 'Signing in didn’t work. Try again in a minute.'}</Problem>
          )}
          <div className="mt-4 flex flex-col gap-3 sm:flex-row">
            <ProviderLink provider="google" name="Google" next={next}>
              <path d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" fill="#4285F4" />
              <path d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" fill="#34A853" />
              <path d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" fill="#FBBC05" />
              <path d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" fill="#EA4335" />
            </ProviderLink>
            <ProviderLink provider="github" name="GitHub" next={next}>
              <path fill="currentColor" d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.531 1.032 1.531 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0 1 12 6.844a9.59 9.59 0 0 1 2.504.337c1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.02 10.02 0 0 0 22 12.017C22 6.484 17.522 2 12 2z" />
            </ProviderLink>
          </div>
          <p className="text-[0.8125rem] text-soft">
            By signing in, you agree to the{' '}
            <Link to="/terms" className="underline underline-offset-3 hover:no-underline">
              terms
            </Link>
            . See also{' '}
            <Link to="/privacy" className="underline underline-offset-3 hover:no-underline">
              what we do with your data
            </Link>
            .
          </p>
          {/* The rod that holds the cards in their drawer. */}
          <span aria-hidden className="hole mx-auto mt-2" />
        </section>
      </div>
    </main>
  )
}

type ProviderProps = {
  provider: 'google' | 'github'
  name: string
  next: string | undefined
  children: ReactNode
}

function ProviderLink({ provider, name, next, children }: ProviderProps) {
  const query = next ? `?${new URLSearchParams({ next }).toString()}` : ''
  return (
    <a
      href={`/v2/auth/${provider}/login${query}`}
      className="flex min-h-12 flex-1 items-center justify-center gap-3 rounded-card border border-ink px-4 font-medium hover:bg-stock-raised"
    >
      <svg aria-hidden width="18" height="18" viewBox="0 0 24 24">
        {children}
      </svg>
      Continue with {name}
    </a>
  )
}
