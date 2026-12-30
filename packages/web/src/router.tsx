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
import { readPage, readPeople, readWindow } from '@/admin/search'
import { messageOf } from '@/api'
import { readCollectionSearch, readOldTab } from '@/collection/search'
import { readPaperSearch } from '@/library/search'
import { isSignedOut, meQuery } from '@/queries'
import { readReaderSearch } from '@/reader/search'
import { readSettingsSearch } from '@/settings/search'
import { readLoginSearch } from '@/sign-in/search'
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
  beforeLoad: async ({ context, location }) => {
    const me = await signedInUser(context.queryClient)
    if (!me) {
      throw redirect({ to: '/login', search: readLoginSearch({ next: location.href }) })
    }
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

/** Only for admins. The server checks this as well, for every call. */
const adminRoute = createRoute({
  getParentRoute: () => signedInRoute,
  path: '/admin',
  beforeLoad: async ({ context }) => {
    const me = await signedInUser(context.queryClient)
    if (me?.role !== 'admin') throw redirect({ to: '/' })
  },
  component: lazyRouteComponent(() => import('@/admin/AdminShell'), 'AdminShell'),
})

const adminStartRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/',
  beforeLoad: () => {
    throw redirect({ to: '/admin/dashboard' })
  },
})

export const dashboardRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/dashboard',
  validateSearch: readWindow,
  component: lazyRouteComponent(() => import('@/admin/DashboardPage'), 'DashboardPage'),
})

export const featureRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/dashboard/features/$feature',
  validateSearch: readWindow,
  component: lazyRouteComponent(() => import('@/admin/UsagePages'), 'FeaturePage'),
})

/** The id of a model can have slashes in it, so it is everything that comes last. */
export const oneModelRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/dashboard/models/$provider/$',
  validateSearch: readWindow,
  component: lazyRouteComponent(() => import('@/admin/UsagePages'), 'OneModelPage'),
})

export const oneUserRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/dashboard/people/$userId',
  validateSearch: readWindow,
  component: lazyRouteComponent(() => import('@/admin/UsagePages'), 'OneUserPage'),
})

const modelsRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/models',
  component: lazyRouteComponent(() => import('@/admin/ModelsPage'), 'ModelsPage'),
})

const tiersRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/tiers',
  component: lazyRouteComponent(() => import('@/admin/TiersPage'), 'TiersPage'),
})

export const usersRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/users',
  validateSearch: readPeople,
  component: lazyRouteComponent(() => import('@/admin/UsersPage'), 'UsersPage'),
})

const valuesRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/settings',
  component: lazyRouteComponent(() => import('@/admin/ValuesPage'), 'ValuesPage'),
})

export const auditRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/audit',
  validateSearch: readPage,
  component: lazyRouteComponent(() => import('@/admin/AuditPage'), 'AuditPage'),
})

const jobsRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/jobs',
  component: lazyRouteComponent(() => import('@/admin/JobsPage'), 'JobsPage'),
})

const filesRoute = createRoute({
  getParentRoute: () => adminRoute,
  path: '/files',
  component: lazyRouteComponent(() => import('@/admin/FilesPage'), 'FilesPage'),
})

export const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/login',
  validateSearch: readLoginSearch,
  beforeLoad: async ({ context, search }) => {
    if (search.error) return
    const me = await signedInUser(context.queryClient).catch(() => null)
    if (me) throw redirect({ to: '/' })
  },
  component: lazyRouteComponent(() => import('@/sign-in/LoginPage'), 'LoginPage'),
})

const privacyRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/privacy',
  component: lazyRouteComponent(() => import('@/about/PrivacyPage'), 'PrivacyPage'),
})

const termsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/terms',
  component: lazyRouteComponent(() => import('@/about/TermsPage'), 'TermsPage'),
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

// Where the pages of the first version are now. People have links to them, in notes and
// bookmarks, so these stay for good.
const moved = [
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/library',
    beforeLoad: () => {
      throw redirect({ to: '/' })
    },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/library/collection/$collectionId',
    beforeLoad: ({ params, location }) => {
      const search = readOldTab(location.search)
      throw redirect({ to: '/collections/$collectionId', params, search })
    },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/library/collection/$collectionId/overview',
    beforeLoad: ({ params }) => {
      throw redirect({ to: '/collections/$collectionId', params })
    },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/chat/collection/$collectionId',
    beforeLoad: ({ params }) => {
      throw redirect({ to: '/collections/$collectionId', params, search: { chat: true } })
    },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/viewer/$paperId',
    beforeLoad: ({ params }) => {
      throw redirect({ to: '/papers/$paperId', params })
    },
  }),
  createRoute({
    // The end of the old way to sign in. Its address holds a login, which goes too.
    getParentRoute: () => rootRoute,
    path: '/auth/callback',
    beforeLoad: () => {
      throw redirect({ to: '/' })
    },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/admin/dashboard/feature/$feature',
    validateSearch: readWindow,
    beforeLoad: ({ params, search }) => {
      throw redirect({ to: '/admin/dashboard/features/$feature', params, search })
    },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/admin/dashboard/model/$provider/$',
    validateSearch: readWindow,
    beforeLoad: ({ params, search }) => {
      throw redirect({ to: '/admin/dashboard/models/$provider/$', params, search })
    },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/admin/dashboard/user/$userId',
    validateSearch: readWindow,
    beforeLoad: ({ params, search }) => {
      throw redirect({ to: '/admin/dashboard/people/$userId', params, search })
    },
  }),
]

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
    <Message title="This page didn’t load">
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
        adminRoute.addChildren([
          adminStartRoute,
          dashboardRoute,
          featureRoute,
          oneModelRoute,
          oneUserRoute,
          modelsRoute,
          tiersRoute,
          usersRoute,
          valuesRoute,
          auditRoute,
          jobsRoute,
          filesRoute,
        ]),
      ]),
      loginRoute,
      welcomeRoute,
      privacyRoute,
      termsRoute,
      ...moved,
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
