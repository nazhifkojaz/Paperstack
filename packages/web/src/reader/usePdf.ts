import { useEffect, useState } from 'react'
import { openingProblem, openPdf, type Pdf } from '@/reader/pdf/openPdf'

type Opened = {
  pdf: Pdf | null
  /** How much of it has arrived, from 0 to 1. Null if there is no telling. */
  share: number | null
  problem: string | null
}

export function usePdf(address: string): Opened {
  const [opened, setOpened] = useState<Opened>({ pdf: null, share: null, problem: null })
  useEffect(() => {
    let isClosed = false
    const set = (change: Partial<Opened>) => {
      if (!isClosed) setOpened((before) => ({ ...before, ...change }))
    }
    const opening = openPdf(address, (share) => set({ share }))
    opening.pdf.then(
      (pdf) => set({ pdf }),
      (error: unknown) => set({ problem: openingProblem(error) }),
    )
    return () => {
      isClosed = true
      opening.close()
    }
  }, [address])
  return opened
}
