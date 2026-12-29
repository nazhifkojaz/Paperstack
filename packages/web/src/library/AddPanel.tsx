import { type ReactNode, type SubmitEvent, useEffect, useId, useRef, useState } from 'react'
import type { AddedItem, Adding } from '@/library/adding'
import { Button, type ButtonLook } from '@/ui/Button'

type FilesProps = { adding: Adding; look?: ButtonLook; children: ReactNode }

export function ChooseFiles({ adding, look, children }: FilesProps) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <Button look={look} onClick={() => input.current?.click()}>
        {children}
      </Button>
      <input
        ref={input}
        type="file"
        accept="application/pdf,.pdf"
        multiple
        hidden
        data-testid="files"
        onChange={(event) => {
          adding.addFiles([...(event.target.files ?? [])])
          event.target.value = '' // or the same file can't be chosen again
        }}
      />
    </>
  )
}

export function AddPanel({ adding }: { adding: Adding }) {
  const [address, setAddress] = useState('')
  const id = useId()

  function submit(event: SubmitEvent) {
    event.preventDefault()
    if (address.trim().length < 3) return
    adding.addAddress(address.trim())
    setAddress('')
  }

  return (
    <section aria-label="Add a paper" className="card flex flex-wrap gap-5 p-5">
      <div className="grid min-h-28 flex-[1_1_16rem] place-content-center justify-items-center gap-2 rounded-card border border-dashed border-soft p-4 text-center">
        <span>Drop PDFs here, or anywhere on this page</span>
        <ChooseFiles adding={adding}>Choose files</ChooseFiles>
      </div>
      <form
        onSubmit={submit}
        className="flex flex-[1_1_16rem] flex-col justify-center gap-2"
      >
        <label htmlFor={id} className="font-medium">
          Or paste a link, DOI or arXiv number
        </label>
        <div className="flex gap-2">
          <input
            id={id}
            value={address}
            onChange={(event) => setAddress(event.target.value)}
            placeholder="10.48550/arXiv.2005.11401"
            autoComplete="off"
            spellCheck={false}
            maxLength={2000}
            className="h-11 min-w-0 flex-1 border-b border-soft bg-transparent px-1 font-mono text-[0.9375rem] placeholder:text-soft"
          />
          <Button type="submit">Add</Button>
        </div>
      </form>
    </section>
  )
}

const states: Record<AddedItem['state'], string> = {
  waiting: 'waiting',
  sending: 'adding',
  added: 'added',
  known: 'was in your library already',
  failed: 'not added',
}

/** What came of the papers that were just added. */
export function AddedItems({ adding }: { adding: Adding }) {
  if (adding.items.length === 0) return null
  const finished = adding.items.filter(({ state }) => state !== 'waiting' && state !== 'sending')
  return (
    <section aria-label="Papers being added" className="card flex flex-col gap-2 px-5 py-3">
      <div className="flex min-h-11 items-center justify-between gap-4">
        <p role="status" className="font-medium">
          {adding.isBusy
            ? `Adding ${finished.length + 1} of ${adding.items.length}`
            : 'Finished adding'}
        </p>
        {!adding.isBusy && (
          <Button look="quiet" onClick={adding.forget}>
            Hide
          </Button>
        )}
      </div>
      <ul className="max-h-60 overflow-y-auto">
        {adding.items.map(({ id, name, state, problem }) => (
          <li
            key={id}
            className="flex flex-wrap justify-between gap-x-4 border-t border-rule py-2"
          >
            <span className="min-w-0 wrap-anywhere">{name}</span>
            <span className={state === 'failed' ? 'font-medium' : 'text-soft'}>
              {problem ?? states[state]}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Lets people drop files anywhere on the page. */
export function DropAnywhere({ onDrop, target }: { onDrop: (files: File[]) => void; target: string }) {
  const [isOver, setIsOver] = useState(false)
  const drop = useRef(onDrop)
  useEffect(() => {
    drop.current = onDrop
  })

  useEffect(() => {
    // Every element on the way reports entering and leaving, so count them.
    let depth = 0
    const hasFiles = (event: DragEvent) => event.dataTransfer?.types.includes('Files') ?? false
    const enter = (event: DragEvent) => {
      if (hasFiles(event)) setIsOver(++depth > 0)
    }
    const leave = (event: DragEvent) => {
      if (hasFiles(event)) setIsOver(--depth > 0)
    }
    const over = (event: DragEvent) => {
      if (hasFiles(event)) event.preventDefault()
    }
    const release = (event: DragEvent) => {
      if (!hasFiles(event)) return
      event.preventDefault() // or the browser opens the file
      depth = 0
      setIsOver(false)
      drop.current([...(event.dataTransfer?.files ?? [])])
    }
    const listening = new AbortController()
    const options = { signal: listening.signal }
    window.addEventListener('dragenter', enter, options)
    window.addEventListener('dragleave', leave, options)
    window.addEventListener('dragover', over, options)
    window.addEventListener('drop', release, options)
    return () => listening.abort()
  }, [])

  if (!isOver) return null
  return (
    <div className="pointer-events-none fixed inset-3 z-10 grid place-items-center rounded-card border-2 border-dashed border-stamp bg-stock/90">
      <p className="page-title px-6 text-center">Drop to add to {target}</p>
    </div>
  )
}
