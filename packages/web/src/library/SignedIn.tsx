import { Outlet } from '@tanstack/react-router'
import { AddingContext, useAddingQueue } from '@/library/adding'

/** Around every page after signing in, so that adding papers goes on while someone
 *  opens another page. */
export function SignedIn() {
  const adding = useAddingQueue()
  return (
    <AddingContext value={adding}>
      <Outlet />
    </AddingContext>
  )
}
