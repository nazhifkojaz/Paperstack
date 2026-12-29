import { useQueryClient } from '@tanstack/react-query'
import { type AddedPaper, addPaper, addPaperFromAddress } from 'api-client'
import { createContext, use, useEffect, useRef, useState } from 'react'
import { ApiError, ask, messageOf } from '@/api'
import { refreshPapers } from '@/library/papers'

/** The server has the last word; this saves sending a file it would refuse. */
const MAX_MB = 50

export type AddedItem = {
  id: number
  name: string
  state: 'waiting' | 'sending' | 'added' | 'known' | 'failed'
  problem?: string
}

type Job = { name: string; send: () => Promise<AddedPaper> }

type Queue = {
  items: AddedItem[]
  isBusy: boolean
  addFiles: (files: Iterable<File>, collection?: string) => void
  addAddress: (address: string, collection?: string) => void
  forget: () => void
}

export type Adding = Omit<Queue, 'addFiles' | 'addAddress'> & {
  addFiles: (files: Iterable<File>) => void
  addAddress: (address: string) => void
}

/** The Shell provides it, so that adding goes on while someone opens a paper. */
export const AddingContext = createContext<Queue | null>(null)

/** For adding papers, to a collection if one is open. */
export function useAdding(collection: string | undefined): Adding {
  const queue = use(AddingContext)
  if (!queue) throw new Error('useAdding only works inside the Shell')
  return {
    ...queue,
    addFiles: (files) => queue.addFiles(files, collection),
    addAddress: (address) => queue.addAddress(address, collection),
  }
}

/** Adds papers one after the other. */
export function useAddingQueue(): Queue {
  const queryClient = useQueryClient()
  const [items, setItems] = useState<AddedItem[]>([])
  const nextId = useRef(0)
  const queue = useRef(Promise.resolve())
  const isBusy = items.some(({ state }) => state === 'waiting' || state === 'sending')

  // Leaving the page would stop what is still being sent.
  useEffect(() => {
    if (!isBusy) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [isBusy])

  function add(job: Job) {
    const id = nextId.current++
    const update = (change: Partial<AddedItem>) =>
      setItems((all) => all.map((item) => (item.id === id ? { ...item, ...change } : item)))

    setItems((all) => [...all, { id, name: job.name, state: 'waiting' }])
    queue.current = queue.current.then(async () => {
      update({ state: 'sending' })
      try {
        const { paper, is_new } = await job.send()
        update({ state: is_new ? 'added' : 'known', name: paper.title })
      } catch (error) {
        update({ state: 'failed', problem: messageOf(error) })
      }
      void refreshPapers(queryClient)
    })
  }

  return {
    items,
    isBusy,
    addFiles: (files, collection) => {
      for (const file of files) {
        add({
          name: file.name,
          send: async () => {
            checkFile(file)
            return ask(addPaper({ body: { file, collection_id: collection } }))
          },
        })
      }
    },
    addAddress: (address, collection) => {
      add({
        name: address,
        send: () => ask(addPaperFromAddress({ body: { address, collection_id: collection } })),
      })
    },
    forget: () =>
      setItems((all) => all.filter(({ state }) => state === 'waiting' || state === 'sending')),
  }
}

function checkFile({ name, size, type }: File) {
  if (type !== 'application/pdf' && !name.toLowerCase().endsWith('.pdf')) {
    throw new ApiError(null, 'This file isn’t a PDF.')
  }
  if (size > MAX_MB * 1024 ** 2) {
    throw new ApiError(null, `PDFs can be up to ${MAX_MB} MB.`)
  }
}
