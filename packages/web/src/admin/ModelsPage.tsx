import { useQuery } from '@tanstack/react-query'
import {
  type AdminModelResponse,
  type AdminModelUpdate,
  deleteModel,
  reorderModels,
  updateModel,
} from 'api-client'
import { type ReactNode, useState } from 'react'
import { ask, messageOf } from '@/api'
import { providerName } from '@/admin/format'
import { ModelEditor } from '@/admin/ModelEditor'
import { Loaded, PageHead, TableFrame, Tag } from '@/admin/parts'
import { catalogQuery, useAdminChange } from '@/admin/queries'
import { doubtAbout, type Lists, servedBy, type Served, useLists } from '@/admin/upstream'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Problem } from '@/ui/Field'

type Open = { what: 'add' } | { what: 'edit' | 'remove'; model: AdminModelResponse }

export function ModelsPage() {
  const catalog = useQuery(catalogQuery)
  const lists = useLists()
  const [open, setOpen] = useState<Open | null>(null)
  const close = () => setOpen(null)

  const change = useAdminChange(({ id, ...body }: AdminModelUpdate & { id: string }) =>
    ask(updateModel({ path: { model_uuid: id }, body })),
  )
  const reorder = useAdminChange((ids: string[]) =>
    ask(reorderModels({ body: { ordered_ids: ids } })),
  )
  const problem = change.error ?? reorder.error

  function move(models: AdminModelResponse[], from: number, to: number) {
    const ids = models.map(({ id }) => id)
    ids.splice(to, 0, ...ids.splice(from, 1))
    reorder.mutate(ids)
  }

  return (
    <>
      <PageHead
        title="Models"
        about="The Paperstack models that people choose from, in this order. They run on our keys and cost credits. Changes count from the next request."
      >
        <Button look="solid" onClick={() => setOpen({ what: 'add' })}>
          Add a model
        </Button>
      </PageHead>

      {problem && <Problem>{messageOf(problem)}</Problem>}
      <Loaded query={catalog}>
        {(models) =>
          models.length === 0 ? (
            <p>There are none, so nobody can use Paperstack’s own models. Add one.</p>
          ) : (
            <TableFrame name="Models">
              <thead>
                <tr className="border-b border-ink">
                  <Head>Order</Head>
                  <Head>Model</Head>
                  <Head>Answered by</Head>
                  <Head>Credits</Head>
                  <Head>For</Head>
                  <Head>On</Head>
                  <Head>Default</Head>
                  <Head>Change</Head>
                </tr>
              </thead>
              <tbody>
                {models.map((model, index) => (
                  <tr key={model.id} className="border-b border-rule last:border-0">
                    <td className="px-4 py-1 whitespace-nowrap">
                      <Mover
                        label={`Move ${model.label} up`}
                        disabled={index === 0 || reorder.isPending}
                        onMove={() => move(models, index, index - 1)}
                      >
                        ↑
                      </Mover>
                      <Mover
                        label={`Move ${model.label} down`}
                        disabled={index === models.length - 1 || reorder.isPending}
                        onMove={() => move(models, index, index + 1)}
                      >
                        ↓
                      </Mover>
                    </td>
                    <th scope="row" className="min-w-52 px-4 py-2 font-normal">
                      <span className="block font-medium">{model.label}</span>
                      <span className="block font-mono text-soft">{model.model_id}</span>
                    </th>
                    <td className="min-w-64 px-4 py-2">
                      <Chain model={model} lists={lists} />
                    </td>
                    <td className="px-4 py-2 font-mono whitespace-nowrap">
                      {model.credit_multiplier ?? 1}×
                    </td>
                    <td className="px-4 py-2 whitespace-nowrap">
                      {model.min_tier === 'paid' ? 'Paid only' : 'Everyone'}
                    </td>
                    <td className="px-2">
                      <label className="grid size-11 cursor-pointer place-items-center">
                        <input
                          type="checkbox"
                          aria-label={`${model.label} can be picked`}
                          checked={model.enabled}
                          onChange={({ target }) =>
                            change.mutate({ id: model.id, enabled: target.checked })
                          }
                          className="size-4.5 accent-stamp"
                        />
                      </label>
                    </td>
                    <td className="px-2">
                      <label className="grid size-11 cursor-pointer place-items-center">
                        <input
                          type="radio"
                          name="default"
                          aria-label={`${model.label} is the default`}
                          checked={model.is_provider_default}
                          onChange={() =>
                            change.mutate({ id: model.id, is_provider_default: true })
                          }
                          className="size-4.5 accent-stamp"
                        />
                      </label>
                    </td>
                    <td className="px-4 py-1">
                      <Button
                        look="link"
                        aria-label={`Change ${model.label}`}
                        onClick={() => setOpen({ what: 'edit', model })}
                      >
                        Change
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </TableFrame>
          )
        }
      </Loaded>
      <p className="max-w-prose">
        What people use with their own OpenRouter or OpenCode key isn’t here. They pick it from
        the provider’s own list. The dashboard shows how much they use it.
      </p>

      {open?.what === 'add' && <ModelEditor onClose={close} />}
      {open?.what === 'edit' && (
        <ModelEditor
          model={open.model}
          onClose={close}
          onRemove={() => setOpen({ what: 'remove', model: open.model })}
        />
      )}
      {open?.what === 'remove' && <RemoveDialog model={open.model} onClose={close} />}
    </>
  )
}

const Head = ({ children }: { children: string }) => (
  <th scope="col" className="px-4 py-2.5 font-semibold whitespace-nowrap">
    {children}
  </th>
)

type MoverProps = {
  label: string
  disabled: boolean
  onMove: () => void
  children: ReactNode
}

function Mover({ label, disabled, onMove, children }: MoverProps) {
  return (
    <button
      type="button"
      aria-label={label}
      disabled={disabled}
      onClick={onMove}
      className="size-9 rounded-card hover:bg-stock-raised"
    >
      {children}
    </button>
  )
}

/** The model that answers, and the one that takes over when it can't. */
function Chain({ model, lists }: { model: AdminModelResponse; lists: Lists }) {
  const everyones = lists.opencode?.global_fallback
  const next = model.fallback_model ?? everyones
  return (
    <>
      <Link served={servedBy(model)} lists={lists} />
      <p className="text-soft">
        {next ? (
          <>
            then <Link served={{ provider: 'opencode', id: next }} lists={lists} />
          </>
        ) : (
          'then the one for all models'
        )}
      </p>
    </>
  )
}

function Link({ served, lists }: { served: Served; lists: Lists }) {
  const doubt = doubtAbout(served, lists)
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1.5">
      {providerName(served.provider)}
      <span className="font-mono wrap-anywhere">{served.id}</span>
      {doubt && (
        <span title={doubt.why}>
          <Tag isBad>{doubt.word}</Tag>
        </span>
      )}
    </span>
  )
}

function RemoveDialog({ model, onClose }: { model: AdminModelResponse; onClose: () => void }) {
  const remove = useAdminChange(
    () => ask(deleteModel({ path: { model_uuid: model.id } })),
    onClose,
  )
  return (
    <Dialog title={`Remove ${model.label}?`} onClose={onClose}>
      <p>
        Whoever picked it gets the default model from their next request on. This can’t be
        undone. To only hide it for now, turn it off instead.
      </p>
      {remove.isError && <Problem>{messageOf(remove.error)}</Problem>}
      <DialogButtons>
        <Button look="quiet" onClick={onClose}>
          Cancel
        </Button>
        <Button
          look="solid"
          disabled={remove.isPending}
          onClick={() => remove.mutate(undefined)}
        >
          Remove model
        </Button>
      </DialogButtons>
    </Dialog>
  )
}
