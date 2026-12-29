import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { type SourceGroup, type SourceModel, updateLlmPreferences } from 'api-client'
import { useId, useState } from 'react'
import { ask, messageOf } from '@/api'
import { creditsQuery, meQuery, modelsQuery } from '@/queries'
import {
  creditRate,
  matching,
  modelName,
  type PickKind,
  PICKS,
  SOURCES,
  whyNot,
} from '@/settings/models'
import { keysQuery, sourcesQuery } from '@/settings/queries'
import { Dialog } from '@/ui/Dialog'
import { Field, Problem } from '@/ui/Field'

/** Of the hundreds that some providers have. Searching finds the others. */
const MOST_SHOWN = 30

/** Picks the model for one kind of work, from every source that this user can use. */
export function ModelDialog({ kind, onClose }: { kind: PickKind; onClose: () => void }) {
  const queryClient = useQueryClient()
  const sources = useQuery(sourcesQuery)
  const picked = useQuery(modelsQuery).data?.[kind]
  const [typed, setTyped] = useState('')
  const pick = useMutation({
    mutationFn: (choice: { source: SourceGroup['source']; model: string }) =>
      ask(updateLlmPreferences({ body: { [kind]: choice } })),
    onSuccess: (picks) => {
      queryClient.setQueryData(modelsQuery.queryKey, picks)
      void queryClient.invalidateQueries({ queryKey: creditsQuery.queryKey })
      onClose()
    },
  })

  return (
    <Dialog title={`Model for ${PICKS[kind].name.toLowerCase()}`} onClose={onClose}>
      <Field
        label="Find a model"
        type="search"
        autoFocus
        autoComplete="off"
        spellCheck={false}
        value={typed}
        maxLength={100}
        onChange={(event) => setTyped(event.target.value)}
      />
      {pick.isError && <Problem>{messageOf(pick.error)}</Problem>}
      {sources.isPending && <p role="status">Getting the models</p>}
      {sources.isError && <Problem>{messageOf(sources.error)}</Problem>}
      {sources.data?.map((group) => (
        <Group
          key={group.source}
          group={group}
          typed={typed.trim()}
          picked={picked?.source === group.source ? picked.model : null}
          isSaving={pick.isPending}
          onPick={(model) => pick.mutate({ source: group.source, model })}
          onLeave={onClose}
        />
      ))}
    </Dialog>
  )
}

type GroupProps = {
  group: SourceGroup
  typed: string
  picked: string | null | undefined
  isSaving: boolean
  onPick: (model: string) => void
  onLeave: () => void
}

function Group({ group, typed, picked, isSaving, onPick, onLeave }: GroupProps) {
  const titleId = useId()
  const tier = useQuery(meQuery).data?.tier
  const { name, payment } = SOURCES[group.source]
  const isOurs = group.source === 'paperstack'
  const found = matching(group.models, typed)
  const shown = found.slice(0, MOST_SHOWN)
  // Lists can be behind, or fail to load. Whoever knows the id can still use it.
  // An ordinary word isn't an id: those have a number, a hyphen or a slash.
  const isId =
    !isOurs && /^\S*[-/\d]\S*$/.test(typed) && !group.models.some(({ id }) => id === typed)

  return (
    <section aria-labelledby={titleId} className="flex flex-col gap-1">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <h3 id={titleId} className="font-semibold">
          {name}
        </h3>
        {group.connected && <p className="text-[0.8125rem] text-soft">{payment}</p>}
      </div>
      {!group.connected ? (
        <Invitation group={group} onLeave={onLeave} />
      ) : (
        <>
          {group.error && <Problem>{group.error}</Problem>}
          <ul className="border-t border-rule">
            {shown.map((model) => (
              <li key={model.id} className="border-b border-rule">
                <Model
                  model={model}
                  name={modelName(group.source, model)}
                  isOurs={isOurs}
                  problem={whyNot(model, tier)}
                  isPicked={model.id === picked}
                  isSaving={isSaving}
                  onPick={() => onPick(model.id)}
                />
              </li>
            ))}
          </ul>
          {found.length > shown.length && (
            <p className="py-1 text-[0.8125rem] text-soft">
              {found.length - shown.length} more. Type a part of the name to find them.
            </p>
          )}
          {found.length === 0 && !group.error && !isId && <p>Nothing like that here.</p>}
          {isId && (
            <button
              type="button"
              disabled={isSaving}
              onClick={() => onPick(typed)}
              className="min-h-11 px-2 text-left wrap-anywhere underline underline-offset-3 hover:no-underline"
            >
              Use “{typed}” although it isn’t on the list
            </button>
          )}
        </>
      )}
    </section>
  )
}

type ModelProps = {
  model: SourceModel
  name: string
  isOurs: boolean
  problem: string | null
  isPicked: boolean
  isSaving: boolean
  onPick: () => void
}

function Model({ model, name, isOurs, problem, isPicked, isSaving, onPick }: ModelProps) {
  const about = isOurs ? model.description : model.label !== model.id && model.label
  const remark = problem ?? (model.deprecated ? 'Retiring' : creditRate(model))
  return (
    <button
      type="button"
      aria-pressed={isPicked}
      disabled={problem !== null || isSaving}
      onClick={onPick}
      className="flex min-h-11 w-full flex-col gap-0.5 px-2 py-2 text-left hover:not-disabled:bg-stock-raised aria-pressed:border-l-4 aria-pressed:border-stamp aria-pressed:bg-stock-raised"
    >
      <span className="flex w-full items-baseline justify-between gap-3">
        <span className={isOurs ? 'font-medium' : 'font-mono text-[0.9375rem] wrap-anywhere'}>
          {name}
        </span>{' '}
        {remark && <span className="shrink-0 text-[0.8125rem]">{remark}</span>}
      </span>{' '}
      {about && <span className="text-[0.8125rem] text-soft">{about}</span>}
    </button>
  )
}

/** For a source that this user can't use yet. */
function Invitation({ group, onLeave }: Pick<GroupProps, 'group' | 'onLeave'>) {
  const { name, key } = SOURCES[group.source]
  const hasKey = useQuery(keysQuery).data?.some(({ provider }) => provider === key)
  if (!key) return null
  return (
    <p>
      {hasKey ? `Your OpenCode key doesn’t include ${name}. ` : ''}
      <Link
        to="/settings"
        search={hasKey ? {} : { connect: key }}
        hash="keys"
        onClick={onLeave}
        className="underline underline-offset-3 hover:no-underline"
      >
        {hasKey
          ? 'Check it again in Settings'
          : `Connect your own key to use ${group.model_count > 0 ? `its ${group.model_count} models` : 'its models'}`}
      </Link>
    </p>
  )
}
