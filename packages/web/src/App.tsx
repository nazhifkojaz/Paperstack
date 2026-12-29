import { QueryClientProvider } from '@tanstack/react-query'
import { type RouterHistory, RouterProvider } from '@tanstack/react-router'
import { useState } from 'react'
import { createQueryClient, isSignedOut, meQuery } from '@/queries'
import { createAppRouter } from '@/router'
import { readLoginSearch } from '@/sign-in/search'

/** The whole app. Tests pass their own history to start on another page. */
export function App({ history }: { history?: RouterHistory }) {
  const [{ queryClient, router }] = useState(() => {
    const queryClient = createQueryClient(() => void leaveIfSignedOut())
    const router = createAppRouter(queryClient, history)
    return { queryClient, router }

    async function leaveIfSignedOut() {
      try {
        await queryClient.query({ ...meQuery, staleTime: 0 })
      } catch (error) {
        if (!isSignedOut(error)) return
        queryClient.clear()
        const { href, pathname } = router.state.location
        if (pathname === '/login') return
        await router.navigate({ to: '/login', search: readLoginSearch({ next: href }) })
      }
    }
  })
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  )
}
