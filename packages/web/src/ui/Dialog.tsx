import { type ReactNode, type RefObject, useId, useLayoutEffect, useRef } from 'react'
import { CloseIcon } from '@/ui/icons'

/** Opens a <dialog> for as long as it is rendered. The browser keeps the focus
 *  inside, and gives it back to the button that opened it. */
export function useModal(ref: RefObject<HTMLDialogElement | null>) {
  // A layout effect, because closing has to happen while it is still on the page.
  useLayoutEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [ref])
}

type Props = {
  title: string
  onClose: () => void
  children: ReactNode
}

/** A window over the page. Shown for as long as it is rendered. */
export function Dialog({ title, onClose, children }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()

  useModal(ref)

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      onCancel={onClose}
      className="card m-auto max-h-[calc(100dvh-2rem)] w-[min(32rem,calc(100vw-2rem))] text-ink backdrop:bg-black/45"
    >
      <div className="flex flex-col gap-5 p-6">
        <div className="flex items-start justify-between gap-4">
          <h2 id={titleId} className="font-serif text-2xl leading-tight font-medium">
            {title}
          </h2>
          <button
            type="button"
            aria-label="Close"
            onClick={onClose}
            className="-mt-2 -mr-3 grid size-11 shrink-0 place-items-center rounded-card hover:bg-stock-raised"
          >
            <CloseIcon />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}

export function DialogButtons({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap justify-end gap-2 pt-1">{children}</div>
}
