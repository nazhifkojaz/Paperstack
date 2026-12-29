import { useQuery } from '@tanstack/react-query'
import {
  type AdminModelResponse,
  type AdminModelUpdate,
  createModel,
  forgetModelFormat,
  updateModel,
} from 'api-client'
import { type ReactNode, type SubmitEvent, useId, useState } from 'react'
import { ask, messageOf } from '@/api'
import { catalogQuery, useAdminChange } from '@/admin/queries'
import {
  doubtAbout,
  formatOf,
  type Lists,
  type Served,
  servedBy,
  useLists,
} from '@/admin/upstream'
import { UpstreamField } from '@/admin/UpstreamField'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Field, Problem } from '@/ui/Field'

/** What fits in the database. */
const RATE = { min: 0.01, max: 9999.99 }

type Props = {
  /** The one to change, or nothing for a new one. */
  model?: AdminModelResponse
  onClose: () => void
  onRemove?: () => void
}

export function ModelEditor({ model, onClose, onRemove }: Props) {
  const lists = useLists()
  const last = useQuery(catalogQuery).data?.at(-1)?.sort_order ?? -1
  const everyones = lists.opencode?.global_fallback

  const [modelId, setModelId] = useState('')
  const [label, setLabel] = useState(model?.label ?? '')
  const [description, setDescription] = useState(model?.description ?? '')
  const [first, setFirst] = useState<Served | null>(model ? servedBy(model) : null)
  const [next, setNext] = useState<string | null>(model?.fallback_model ?? null)
  const [rate, setRate] = useState(String(model?.credit_multiplier ?? 1))
  const [isPaidOnly, setIsPaidOnly] = useState(model?.min_tier === 'paid')
  const [hasTools, setHasTools] = useState(model?.supports_tools ?? false)

  const wanted = {
    label: label.trim(),
    description: description.trim(),
    provider: first?.provider,
    upstream_model: first?.id.trim(),
    fallback_model: next?.trim() ?? null,
    credit_multiplier: Number(rate),
    min_tier: isPaidOnly ? ('paid' as const) : ('free' as const),
    supports_tools: hasTools,
  }
  const isRate = rate.trim() !== '' && Number(rate) >= RATE.min && Number(rate) <= RATE.max
  const isComplete =
    (model ?? modelId.trim()) &&
    wanted.label &&
    wanted.upstream_model &&
    wanted.fallback_model !== '' &&
    isRate

  const save = useAdminChange(async () => {
    const { provider, upstream_model } = wanted
    if (!provider || !upstream_model) return
    if (model) {
      const body = whatChanged(model, { ...wanted, provider, upstream_model })
      if (Object.keys(body).length > 0) {
        await ask(updateModel({ path: { model_uuid: model.id }, body }))
      }
    } else {
      const body = {
        ...wanted,
        model_id: modelId.trim(),
        provider,
        upstream_model,
        sort_order: last + 1,
      }
      await ask(createModel({ body }))
    }
  }, onClose)

  function chooseFirst(served: Served | null) {
    if (served?.provider === 'anthropic' && first?.provider === 'opencode' && next === null) {
      // When Claude can't answer, people get the model that they had before.
      setNext(first.id)
    } else if (served?.provider === 'opencode' && served.id === next) {
      setNext(null)
    }
    setFirst(served)
  }

  function submit(event: SubmitEvent) {
    event.preventDefault()
    if (isComplete) save.mutate(undefined)
  }

  return (
    <Dialog title={model ? `Change ${model.label}` : 'Add a model'} onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        {!model && (
          <Field
            label="Id"
            note="What we store when someone picks it. It can’t be changed later."
            placeholder="paper-ultra"
            value={modelId}
            required
            autoFocus
            autoComplete="off"
            spellCheck={false}
            maxLength={128}
            onChange={(event) => setModelId(event.target.value)}
          />
        )}
        <Field
          label="Name"
          value={label}
          required
          autoFocus={model !== undefined}
          maxLength={128}
          onChange={(event) => setLabel(event.target.value)}
        />
        <Field
          label="Description"
          note="Shown below the name when people pick a model."
          value={description}
          onChange={(event) => setDescription(event.target.value)}
        />
        <UpstreamField
          label="Answered by"
          providers={['anthropic', 'opencode']}
          lists={lists}
          value={first}
          onChange={chooseFirst}
        >
          <Remarks served={first} lists={lists} />
        </UpstreamField>
        <UpstreamField
          label="If it can’t answer"
          none={`Use the one for all models${everyones ? ` (${everyones})` : ''}`}
          providers={['opencode']}
          lists={lists}
          value={next === null ? null : { provider: 'opencode', id: next }}
          onChange={(served) => setNext(served?.id ?? null)}
        >
          <p>
            People don’t notice that another one took over.
            {first?.provider === 'anthropic' &&
              ' It also does when Claude’s monthly credits run out.'}
          </p>
          {next !== null && first?.provider === 'opencode' && first.id === next && (
            <p className="text-stamp">This is the same model, so it doesn’t help.</p>
          )}
          <Remarks
            served={next === null ? null : { provider: 'opencode', id: next }}
            lists={lists}
          />
        </UpstreamField>
        <Field
          label="Credits for 1,000 tokens"
          type="number"
          inputMode="decimal"
          step="any"
          {...RATE}
          value={rate}
          required
          aria-invalid={!isRate}
          note={
            isRate
              ? '1 is usual. A model that costs us three times as much is a 3.'
              : `From ${RATE.min} to ${RATE.max}.`
          }
          onChange={(event) => setRate(event.target.value)}
        />
        <Switch
          label="Paid accounts only"
          note="Free accounts that picked it get the default model."
          isOn={isPaidOnly}
          onChange={setIsPaidOnly}
        />
        <Switch
          label="Can use tools"
          note="Lets the chat search with it by itself. Only for models that scripts/smoke_tool_calling.py has passed."
          isOn={hasTools}
          onChange={setHasTools}
        />
        {save.isError && <Problem>{messageOf(save.error)}</Problem>}
        <DialogButtons>
          {onRemove && (
            <Button look="link" className="mr-auto" onClick={onRemove}>
              Remove model
            </Button>
          )}
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button look="solid" type="submit" disabled={!isComplete || save.isPending}>
            {model ? 'Save' : 'Add'}
          </Button>
        </DialogButtons>
      </form>
    </Dialog>
  )
}

type Wanted = Required<
  Pick<
    AdminModelUpdate,
    | 'label'
    | 'description'
    | 'provider'
    | 'upstream_model'
    | 'fallback_model'
    | 'credit_multiplier'
    | 'min_tier'
    | 'supports_tools'
  >
>

/** Only what is different, so that the audit log says what someone did, and nothing
 *  that another admin changed meanwhile is put back. */
export function whatChanged(model: AdminModelResponse, wanted: Wanted): AdminModelUpdate {
  const now: Wanted = {
    label: model.label,
    description: model.description,
    provider: servedBy(model).provider,
    upstream_model: servedBy(model).id,
    fallback_model: model.fallback_model ?? null,
    credit_multiplier: model.credit_multiplier ?? 1,
    min_tier: model.min_tier === 'paid' ? 'paid' : 'free',
    supports_tools: model.supports_tools,
  }
  const isOther = ([name, value]: [string, unknown]) => now[name as keyof Wanted] !== value
  const changed: AdminModelUpdate = Object.fromEntries(Object.entries(wanted).filter(isOther))
  // An id means nothing without its provider.
  return changed.provider ? { ...changed, upstream_model: wanted.upstream_model } : changed
}

/** What an admin should know about a model before relying on it. */
function Remarks({ served, lists }: { served: Served | null; lists: Lists }) {
  const forget = useAdminChange((id: string) =>
    ask(forgetModelFormat({ path: { source: 'opencode-go', model_id: id } })),
  )
  if (!served?.id) return null
  const doubt = doubtAbout(served, lists)
  const format = formatOf(served, lists)
  return (
    <>
      {format && <p>Paperstack talks to it in {format}.</p>}
      {doubt && <p className="text-stamp">{doubt.why}</p>}
      {doubt?.isRefused && (
        <Button
          look="link"
          className="self-start"
          disabled={forget.isPending}
          onClick={() => forget.mutate(served.id)}
        >
          Try again at its next call
        </Button>
      )}
      {forget.isError && <Problem>{messageOf(forget.error)}</Problem>}
    </>
  )
}

type SwitchProps = {
  label: string
  note: ReactNode
  isOn: boolean
  onChange: (isOn: boolean) => void
}

function Switch({ label, note, isOn, onChange }: SwitchProps) {
  const id = useId()
  return (
    <div className="flex flex-col">
      <label className="flex min-h-11 items-center gap-2 font-medium">
        <input
          type="checkbox"
          aria-describedby={id}
          checked={isOn}
          onChange={({ target }) => onChange(target.checked)}
          className="size-4.5 accent-stamp"
        />
        {label}
      </label>
      <p id={id} className="text-[0.8125rem] text-soft">
        {note}
      </p>
    </div>
  )
}
