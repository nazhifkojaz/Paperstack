import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { messageOf } from '@/api'
import { modelsQuery } from '@/queries'
import { ModelDialog } from '@/settings/ModelDialog'
import { type PickKind, PICKS, SOURCES } from '@/settings/models'
import { sourcesQuery } from '@/settings/queries'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'

export function ModelSection() {
  return (
    <ul className="flex flex-col divide-y divide-rule">
      <Pick kind="conversation" />
      <Pick kind="analysis" />
    </ul>
  )
}

function Pick({ kind }: { kind: PickKind }) {
  const models = useQuery(modelsQuery)
  const sources = useQuery(sourcesQuery).data
  const [isPicking, setIsPicking] = useState(false)
  const picked = models.data?.[kind]
  const { name, use } = PICKS[kind]

  const source = sources?.find((group) => group.source === picked?.source)
  const model = source?.models.find(({ id }) => id === picked?.model)
  const problem =
    source?.connected === false
      ? `Your key doesn’t include ${SOURCES[source.source].name} any more. Check it below, or pick another model.`
      : model?.unsupported
        ? 'This model doesn’t work here yet. Pick another one.'
        : null

  return (
    <li className="flex flex-col gap-2 py-4 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <div className="flex min-w-0 flex-[1_1_16rem] flex-col gap-0.5">
          <h3 className="font-semibold">{name}</h3>
          <p className="text-soft">{use}</p>
          {picked && (
            <p className="wrap-anywhere">
              <span className="font-medium">{picked.label}</span>.{' '}
              {SOURCES[picked.source ?? 'paperstack'].payment}.
            </p>
          )}
        </div>
        <Button
          aria-label={`Change the model for ${name.toLowerCase()}`}
          onClick={() => setIsPicking(true)}
        >
          Change
        </Button>
      </div>
      {models.isError && <Problem>{messageOf(models.error)}</Problem>}
      {problem && <Problem>{problem}</Problem>}
      {isPicking && <ModelDialog kind={kind} onClose={() => setIsPicking(false)} />}
    </li>
  )
}
