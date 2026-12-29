import type { QueryClient } from '@tanstack/react-query'
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  type ErrorComponentProps,
  lazyRouteComponent,
  Link,
  redirect,
  type RouterHistory,
} from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { messageOf } from '@/api'
import { readCollectionSearch } from '@/collection/search'
import { readPaperSearch } from '@/library/search'
import { isSignedOut, meQuery } from '@/queries'
import { readReaderSearch } from '@/reader/search'
import { readSettingsSearch } from '@/settings/search'
import { Button, buttonClass } from '@/ui/Button'

const rootRoute = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  errorComponent: ErrorPage,
  notFoundComponent: () => (
    <Message title="There is nothing here">
      <p>The address may be wrong, or the page has moved.</p>
      <Link to="/" className={buttonClass('solid')}>
        Go to your library
      </Link>
    </Message>
  ),
})

/** Pages for people who are signed in and have filled in their card. */
const signedInRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: 'signed-in',
  beforeLoad: async ({ context }) => {
    const me = await signedInUser(context.queryClient)
    if (!me) throw redirect({ to: '/login' })
    if (!me.profile_completed) throw redirect({ to: '/welcome' })
  },
  component: lazyRouteComponent(() => import('@/library/SignedIn'), 'SignedIn'),
})

const shellRoute = createRoute({
  getParentRoute: () => signedInRoute,
  id: 'shell',
  component: lazyRouteComponent(() => import('@/library/Shell'), 'Shell'),
})

export const libraryRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/',
  validateSearch: readPaperSearch,
  component: lazyRouteComponent(() => import('@/library/LibraryPage'), 'LibraryPage'),
})

export const settingsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/settings',
  validateSearch: readSettingsSearch,
  component: lazyRouteComponent(() => import('@/settings/SettingsPage'), 'SettingsPage'),
})

export const collectionRoute = createRoute({
  getParentRoute: () => signedInRoute,
  path: '/collections/$collectionId',
  validateSearch: readCollectionSearch,
  component: lazyRouteComponent(() => import('@/collection/CollectionPage'), 'CollectionPage'),
})

export const paperRoute = createRoute({
  getParentRoute: () => signedInRoute,
  path: '/papers/$paperId',
  validateSearch: readReaderSearch,
  component: lazyRouteComponent(() => import('@/reader/ReaderPage'), 'ReaderPage'),
})

export const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/login',
  validateSearch: (search: Record<string, unknown>): { error?: string } =>
    typeof search.error === 'string' ? { error: search.error } : {},
  beforeLoad: async ({ context, search }) => {
    if (search.error) return
    const me = await signedInUser(context.queryClient).catch(() => null)
    if (me) throw redirect({ to: '/' })
  },
  component: lazyRouteComponent(() => import('@/sign-in/LoginPage'), 'LoginPage'),
})

const welcomeRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/welcome',
  beforeLoad: async ({ context }) => {
    const me = await signedInUser(context.queryClient)
    if (!me) throw redirect({ to: '/login' })
    if (me.profile_completed) throw redirect({ to: '/' })
  },
  component: lazyRouteComponent(() => import('@/sign-in/WelcomePage'), 'WelcomePage'),
})

async function signedInUser(queryClient: QueryClient) {
  try {
    return await queryClient.query({ ...meQuery, staleTime: 'static' })
  } catch (error) {
    if (isSignedOut(error)) return null
    throw error
  }
}

function ErrorPage({ error, reset }: ErrorComponentProps) {
  return (
    <Message title="This page didn't load">
      <p>{messageOf(error)}</p>
      <Button look="solid" onClick={reset}>
        Try again
      </Button>
    </Message>
  )
}

function Message({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <title>Paperstack</title>
      <div className="card flex w-full max-w-lg flex-col items-start gap-4 p-8">
        <h1 className="page-title">{title}</h1>
        {children}
      </div>
    </main>
  )
}

export function createAppRouter(queryClient: QueryClient, history?: RouterHistory) {
  return createRouter({
    routeTree: rootRoute.addChildren([
      signedInRoute.addChildren([
        shellRoute.addChildren([libraryRoute, settingsRoute]),
        collectionRoute,
        paperRoute,
      ]),
      loginRoute,
      welcomeRoute,
    ]),
    context: { queryClient },
    scrollRestoration: true,
    ...(history && { history }),
  })
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof createAppRouter>
  }
  interface HistoryState {
    /** What an answer said about the page that someone goes to. */
    claim?: string
  }
}
