import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ApiKeyResponse, createApiKey, deleteApiKey, recheckApiKey } from 'api-client'
import { type SubmitEvent, useState } from 'react'
import { ask, messageOf } from '@/api'
import { settingsRoute } from '@/router'
import { keysQuery, refreshKeys } from '@/settings/queries'
import type { SettingsSearch } from '@/settings/search'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Field, Problem } from '@/ui/Field'

/** Someone's own OpenCode key, or a way to connect one. */
export function KeySection() {
  const queryClient = useQueryClient()
  const keys = useQuery(keysQuery)
  const saved = keys.data?.[0]
  const { connect } = settingsRoute.useSearch()
  const navigate = settingsRoute.useNavigate()
  const [isRemoving, setIsRemoving] = useState(false)
  const show = (search: SettingsSearch) =>
    void navigate({ search, replace: true, resetScroll: false })

  const check = useMutation({
    mutationFn: () => ask(recheckApiKey({ path: { provider: 'opencode' } })),
    onSuccess: () => refreshKeys(queryClient),
  })
  const isTyping = !saved && connect === 'opencode'

  return (
    <div className="flex flex-col gap-3">
      {keys.isError && <Problem>{messageOf(keys.error)}</Problem>}
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <div className="flex min-w-0 flex-[1_1_16rem] flex-col gap-0.5">
          <h3 className="font-semibold">OpenCode</h3>
          {saved ? (
            <p>
              <span className="font-mono text-[0.9375rem]">{saved.key_preview}</span>{' '}
              {whatItReaches(check.data ?? saved)}
            </p>
          ) : (
            <p className="text-soft">One key for the Go plan, a Zen balance, or both.</p>
          )}
          {check.isSuccess && <p role="status">OpenCode accepts this key.</p>}
        </div>
        {saved && (
          <div className="flex gap-2">
            <Button
              aria-label="Check the OpenCode key"
              disabled={check.isPending}
              onClick={() => check.mutate()}
            >
              {check.isPending ? 'Checking' : 'Check'}
            </Button>
            <Button
              look="quiet"
              aria-label="Remove the OpenCode key"
              onClick={() => setIsRemoving(true)}
            >
              Remove
            </Button>
          </div>
        )}
        {keys.isSuccess && !saved && !isTyping && (
          <Button aria-label="Connect OpenCode" onClick={() => show({ connect: 'opencode' })}>
            Connect
          </Button>
        )}
      </div>
      {check.isError && <Problem>{messageOf(check.error)}</Problem>}
      {keys.isSuccess && isTyping && <ConnectForm onDone={() => show({})} />}
      {isRemoving && <RemoveDialog onClose={() => setIsRemoving(false)} />}
    </div>
  )
}

/** What a key can be used for, as far as its last check could tell. */
function whatItReaches({ plans }: ApiKeyResponse): string {
  const names = { go: 'the Go plan', zen: 'your Zen balance' }
  const known = (plans ?? []).filter((plan) => plan === 'go' || plan === 'zen')
  return known.length > 0 ? `for ${known.map((plan) => names[plan]).join(' and ')}` : ''
}

function ConnectForm({ onDone }: { onDone: () => void }) {
  const queryClient = useQueryClient()
  const [typed, setTyped] = useState('')
  const connect = useMutation({
    mutationFn: () =>
      ask(createApiKey({ body: { provider: 'opencode', api_key: typed.trim() } })),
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
        label="OpenCode key"
        type="password"
        autoComplete="off"
        spellCheck={false}
        autoFocus
        required
        maxLength={512}
        className="font-mono"
        note="You find it in the OpenCode console. Go is meant for coding, and OpenCode watches how it is used."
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

function RemoveDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const remove = useMutation({
    mutationFn: () => ask(deleteApiKey({ path: { provider: 'opencode' } })),
    onSuccess: async () => {
      await refreshKeys(queryClient)
      onClose()
    },
  })
  return (
    <Dialog title="Remove your OpenCode key?" onClose={onClose}>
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
