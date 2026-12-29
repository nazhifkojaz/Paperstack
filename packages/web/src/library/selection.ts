import type { Paper } from 'api-client'
import { useMemo, useState } from 'react'

export type Selection = {
  papers: Paper[]
  has: (id: string) => boolean
  toggle: (paper: Paper) => void
  add: (papers: Paper[]) => void
  clear: () => void
}

/** The papers someone picked. They stay picked while searching for more. */
export function useSelection(): Selection {
  const [chosen, setChosen] = useState<ReadonlyMap<string, Paper>>(new Map())
  return useMemo(
    () => ({
      papers: [...chosen.values()],
      has: (id) => chosen.has(id),
      toggle: (paper) => {
        const next = new Map(chosen)
        if (!next.delete(paper.id)) next.set(paper.id, paper)
        setChosen(next)
      },
      add: (papers) =>
        setChosen(new Map([...chosen, ...papers.map((paper) => [paper.id, paper] as const)])),
      clear: () => setChosen(new Map()),
    }),
    [chosen],
  )
}
