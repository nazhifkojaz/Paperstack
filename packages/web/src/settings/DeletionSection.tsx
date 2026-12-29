import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { keepAccount, requestAccountDeletion } from 'api-client'
import { useState } from 'react'
import { ask, messageOf } from '@/api'
import { meQuery } from '@/queries'
import { fullDay } from '@/settings/devices'
import { EXPORT_ADDRESS } from '@/settings/ExportSection'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Field, Problem } from '@/ui/Field'

export function DeletionSection() {
  const [isAsking, setIsAsking] = useState(false)
  const me = useQuery(meQuery).data
  if (!me) return null
  if (me.delete_after) return <Waiting until={me.delete_after} />
  return (
    <>
      <Button onClick={() => setIsAsking(true)}>Delete account</Button>
      {isAsking && (
        <DeletionDialog username={me.username ?? ''} onClose={() => setIsAsking(false)} />
      )}
    </>
  )
}

function Waiting({ until }: { until: string }) {
  const keep = useKeepAccount()
  return (
    <div className="flex flex-col items-start gap-4">
      <p>
        Your account will be deleted on {fullDay(until)}. Until then everything works as before,
        and you can change your mind.
      </p>
      {keep.isError && <Problem>{messageOf(keep.error)}</Problem>}
      <Button look="solid" disabled={keep.isPending} onClick={() => keep.mutate()}>
        Keep my account
      </Button>
    </div>
  )
}

type DialogProps = { username: string; onClose: () => void }

function DeletionDialog({ username, onClose }: DialogProps) {
  const [typed, setTyped] = useState('')
  const queryClient = useQueryClient()
  const remove = useMutation({
    mutationFn: () => ask(requestAccountDeletion({ body: { username: typed } })),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: meQuery.queryKey })
      onClose()
    },
  })
  const isRight = typed.trim().toLowerCase() === username.toLowerCase()
  return (
    <Dialog title="Delete your account?" onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (isRight) remove.mutate()
        }}
        className="flex flex-col gap-5"
      >
        <p>
          In 7 days, everything you have here is deleted: papers, highlights, notes,
          collections, chats and the keys you added. After that, nobody can bring it back.
        </p>
        <p>
          Papers in your own GitHub repository or Google Drive stay there. For the rest, you can{' '}
          <a
            href={EXPORT_ADDRESS}
            download
            className="underline underline-offset-3 hover:no-underline"
          >
            download everything
          </a>{' '}
          first.
        </p>
        <Field
          label={`Type your username, ${username}, to confirm`}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
        />
        {remove.isError && <Problem>{messageOf(remove.error)}</Problem>}
        <DialogButtons>
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button look="solid" type="submit" disabled={!isRight || remove.isPending}>
            Delete account
          </Button>
        </DialogButtons>
      </form>
    </Dialog>
  )
}

/** On the pages of the library, in case someone else asked for it, or it was forgotten. */
export function DeletionNotice() {
  const until = useQuery(meQuery).data?.delete_after
  const keep = useKeepAccount()
  if (!until) return null
  return (
    <aside
      aria-label="Your account"
      className="mx-4 mt-4 flex flex-wrap items-center gap-x-5 border-l-2 border-stamp pl-4 sm:mx-8"
    >
      <p>Your account will be deleted on {fullDay(until)}.</p>
      <Button look="link" disabled={keep.isPending} onClick={() => keep.mutate()}>
        Keep my account
      </Button>
      {keep.isError && <Problem>{messageOf(keep.error)}</Problem>}
    </aside>
  )
}

function useKeepAccount() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => ask(keepAccount()),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: meQuery.queryKey }),
  })
}
