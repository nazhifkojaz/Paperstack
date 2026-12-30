import { Link, useRouter } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { Button, buttonClass } from '@/ui/Button'

type Props = { title?: string; action?: ReactNode; children: ReactNode }

/** A page with nothing but a message: why something can't be shown, or, without a
 *  title, what is still going on. */
export function Message({ title, action, children }: Props) {
  const { history } = useRouter()
  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <title>{title ? `${title} | Paperstack` : 'Paperstack'}</title>
      {title ? (
        <div className="card flex w-full max-w-lg flex-col items-start gap-4 p-8">
          <h1 className="page-title wrap-break-word">{title}</h1>
          <p>{children}</p>
          <div className="flex flex-wrap gap-2">
            {action}
            {/* Back to the library as they left it, or to the collection they were in. */}
            {history.canGoBack() ? (
              <Button look="quiet" onClick={() => history.back()}>
                Go back
              </Button>
            ) : (
              <Link to="/" className={buttonClass('quiet')}>
                Go to your library
              </Link>
            )}
          </div>
        </div>
      ) : (
        <p role="status">{children}</p>
      )}
    </main>
  )
}
