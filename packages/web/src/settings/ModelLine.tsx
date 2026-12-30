import { lazy, Suspense, useState } from 'react'
import { createPortal } from 'react-dom'
import { modelLine, useModel } from '@/credits'
import type { PickKind } from '@/settings/models'

const ModelDialog = lazy(() =>
  import('@/settings/ModelDialog').then((module) => ({ default: module.ModelDialog })),
)

/** Next to anything that costs credits: who answers, what is left for it, and a way to
 *  pick another model without leaving the page. */
export function ModelLine({ kind }: { kind: PickKind }) {
  const model = useModel(kind)
  return (
    <div className="min-h-5 text-[0.8125rem] text-soft">
      {modelLine(model)} {model.model && <ChangeModel kind={kind} />}
    </div>
  )
}

export function ChangeModel({ kind }: { kind: PickKind }) {
  const [isPicking, setIsPicking] = useState(false)
  return (
    <>
      <button
        type="button"
        onClick={() => setIsPicking(true)}
        className="-my-3 py-3 whitespace-nowrap underline underline-offset-3 hover:no-underline"
      >
        Change model
      </button>
      {isPicking &&
        // Outside of the form that this line may be in, or Enter would send that.
        createPortal(
          <Suspense>
            <ModelDialog kind={kind} onClose={() => setIsPicking(false)} />
          </Suspense>,
          document.body,
        )}
    </>
  )
}
