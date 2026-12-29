import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ApiKeyResponse, createApiKey, deleteApiKey, recheckApiKey } from 'api-client'
import { type ReactNode, type SubmitEvent, useState } from 'react'
import { ask, messageOf } from '@/api'
import { settingsRoute } from '@/router'
import { type KeyProvider, keysQuery, refreshKeys } from '@/settings/queries'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Field, Problem } from '@/ui/Field'

const PROVIDERS: { id: KeyProvider; name: string; about: string; help: ReactNode }[] = [
  {
    id: 'openrouter',
    name: 'OpenRouter',
    about: 'Hundreds of models from many companies, on one account.',
    help: (
      <>
        You can make one at{' '}
        <a
          href="https://openrouter.ai/settings/keys"
          target="_blank"
          rel="noopener noreferrer"
          className="underline underline-offset-3 hover:no-underline"
        >
          openrouter.ai/settings/keys
        </a>
        .
      </>
    ),
  },
  {
    id: 'opencode',
    name: 'OpenCode',
    about: 'One key for the Go plan, a Zen balance, or both.',
    help: 'You find it in the OpenCode console. Go is meant for coding, and OpenCode watches how it is used.',
  },
]

export function KeySection() {
  const keys = useQuery(keysQuery)
  return (
    <>
      {keys.isError && <Problem>{messageOf(keys.error)}</Problem>}
      <ul className="flex flex-col divide-y divide-rule">
        {PROVIDERS.map((provider) => (
          <Provider
            key={provider.id}
            {...provider}
            saved={keys.data?.find((key) => key.provider === provider.id)}
            canConnect={keys.isSuccess}
          />
        ))}
      </ul>
    </>
  )
}

type ProviderProps = (typeof PROVIDERS)[number] & {
  saved: ApiKeyResponse | undefined
  canConnect: boolean
}

function Provider({ id, name, about, help, saved, canConnect }: ProviderProps) {
  const queryClient = useQueryClient()
  const { connect } = settingsRoute.useSearch()
  const navigate = settingsRoute.useNavigate()
  const [isRemoving, setIsRemoving] = useState(false)
  const show = (connect?: KeyProvider) =>
    void navigate({ search: connect ? { connect } : {}, replace: true, resetScroll: false })

  const check = useMutation({
    mutationFn: () => ask(recheckApiKey({ path: { provider: id } })),
    onSuccess: () => refreshKeys(queryClient),
  })
  const isTyping = !saved && connect === id

  return (
    <li className="flex flex-col gap-3 py-4 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <div className="flex min-w-0 flex-[1_1_16rem] flex-col gap-0.5">
          <h3 className="font-semibold">{name}</h3>
          {saved ? (
            <p>
              <span className="font-mono text-[0.9375rem]">{saved.key_preview}</span>{' '}
              {whatItReaches(check.data ?? saved)}
            </p>
          ) : (
            <p className="text-soft">{about}</p>
          )}
          {check.isSuccess && <p role="status">{name} accepts this key.</p>}
        </div>
        {saved && (
          <div className="flex gap-2">
            <Button
              aria-label={`Check the ${name} key`}
              disabled={check.isPending}
              onClick={() => check.mutate()}
            >
              {check.isPending ? 'Checking' : 'Check'}
            </Button>
            <Button
              look="quiet"
              aria-label={`Remove the ${name} key`}
              onClick={() => setIsRemoving(true)}
            >
              Remove
            </Button>
          </div>
        )}
        {!saved && !isTyping && canConnect && (
          <Button aria-label={`Connect ${name}`} onClick={() => show(id)}>
            Connect
          </Button>
        )}
      </div>
      {check.isError && <Problem>{messageOf(check.error)}</Problem>}
      {isTyping && canConnect && (
        <ConnectForm id={id} name={name} help={help} onDone={() => show()} />
      )}
      {isRemoving && <RemoveDialog id={id} name={name} onClose={() => setIsRemoving(false)} />}
    </li>
  )
}

/** What a key can be used for, as far as its last check could tell. */
function whatItReaches(key: ApiKeyResponse): string {
  if (key.provider === 'opencode') {
    const names = { go: 'the Go plan', zen: 'your Zen balance' }
    const plans = (key.plans ?? []).filter((plan) => plan === 'go' || plan === 'zen')
    return plans.length > 0 ? `for ${plans.map((plan) => names[plan]).join(' and ')}` : ''
  }
  if (key.limit_remaining != null) return `with $${key.limit_remaining.toFixed(2)} left`
  return key.is_free_tier ? 'on the free tier' : ''
}

type ConnectProps = { id: KeyProvider; name: string; help: ReactNode; onDone: () => void }

function ConnectForm({ id, name, help, onDone }: ConnectProps) {
  const queryClient = useQueryClient()
  const [typed, setTyped] = useState('')
  const connect = useMutation({
    mutationFn: () => ask(createApiKey({ body: { provider: id, api_key: typed.trim() } })),
    onSuccess: async () => {
      await refreshKeys(queryClient)
      onDone()
    },
  })
  return (
    <form
      onSubmit={(event: SubmitEvent) => {
        event.preventDefault()
        if (typed.trim()) connect.mutate()
      }}
      className="flex flex-col gap-2"
    >
      <Field
        label={`${name} key`}
        type="password"
        autoComplete="off"
        spellCheck={false}
        autoFocus
        required
        maxLength={512}
        className="font-mono"
        note={help}
        value={typed}
        onChange={(event) => {
          setTyped(event.target.value)
          connect.reset()
        }}
      />
      {connect.isError && <Problem>{messageOf(connect.error)}</Problem>}
      <div className="flex gap-2">
        <Button look="solid" type="submit" disabled={!typed.trim() || connect.isPending}>
          {connect.isPending ? 'Checking' : 'Check and save'}
        </Button>
        <Button look="quiet" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  )
}

function RemoveDialog({
  id,
  name,
  onClose,
}: Omit<ConnectProps, 'help' | 'onDone'> & { onClose: () => void }) {
  const queryClient = useQueryClient()
  const remove = useMutation({
    mutationFn: () => ask(deleteApiKey({ path: { provider: id } })),
    onSuccess: async () => {
      await refreshKeys(queryClient)
      onClose()
    },
  })
  return (
    <Dialog title={`Remove your ${name} key?`} onClose={onClose}>
      <p>If you picked a model that needs it, Paperstack’s own model takes over there.</p>
      {remove.isError && <Problem>{messageOf(remove.error)}</Problem>}
      <DialogButtons>
        <Button look="quiet" onClick={onClose}>
          Cancel
        </Button>
        <Button look="solid" disabled={remove.isPending} onClick={() => remove.mutate()}>
          Remove
        </Button>
      </DialogButtons>
    </Dialog>
  )
}
