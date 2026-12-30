import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { setupProfile, usernameAvailable } from 'api-client'
import { type SubmitEvent, useEffect, useState } from 'react'
import { ApiError, ask, messageOf } from '@/api'
import { meQuery } from '@/queries'
import { Button } from '@/ui/Button'
import { Field, Problem } from '@/ui/Field'

/** The same rules as app/core/username.py, which has the last word. */
function handleProblem(handle: string): string | null {
  if (handle.length < 3) return 'Handles are at least 3 characters.'
  if (handle.length > 30) return 'Handles are at most 30 characters.'
  if (!/^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$/.test(handle)) {
    return 'Use letters, numbers, hyphens and underscores. Start and end with a letter or number.'
  }
  return null
}

/** What an account gets when nothing better could be derived. Not a suggestion. */
const ASSIGNED = /^user-[0-9a-f]{12}$/

export function WelcomePage() {
  const me = useQuery(meQuery).data
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [handle, setHandle] = useState(() =>
    me?.username && !ASSIGNED.test(me.username) ? me.username : '',
  )
  const [name, setName] = useState(me?.display_name ?? '')
  const [affiliation, setAffiliation] = useState(me?.affiliation ?? '')
  const [interests, setInterests] = useState((me?.research_interests ?? []).join(', '))

  const problem = handleProblem(handle)
  const checked = useSettled(handle)
  const availability = useQuery({
    queryKey: ['handle', checked],
    queryFn: ({ signal }) => ask(usernameAvailable({ signal, query: { username: checked } })),
    enabled: checked === handle && !problem,
  })

  const isTaken = checked === handle && availability.data?.available === false

  const save = useMutation({
    mutationFn: async () => {
      const body = {
        username: handle,
        display_name: name.trim() || null,
        affiliation: affiliation.trim() || null,
        research_interests: interests
          .split(',')
          .map((interest) => interest.trim())
          .filter(Boolean),
      }
      try {
        return await ask(setupProfile({ body }))
      } catch (error) {
        // Either someone just took the handle, or it was finished in another tab.
        if (error instanceof ApiError && error.status === 409) {
          const now = await queryClient.query({ ...meQuery, staleTime: 0 })
          if (now.profile_completed) return now
        }
        throw error
      }
    },
    onSuccess: (profile) => {
      queryClient.setQueryData(meQuery.queryKey, profile)
      void navigate({ to: '/', replace: true })
    },
  })

  function note() {
    if (!handle) return 'Your name on Paperstack.'
    if (problem) return problem
    if (checked !== handle || availability.isFetching) return 'Checking'
    if (availability.data)
      return availability.data.available ? 'Available' : availability.data.reason
    return null
  }

  function submit(event: SubmitEvent) {
    event.preventDefault()
    if (!problem && !isTaken) save.mutate()
  }

  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <title>Your card | Paperstack</title>
      <div className="flex w-full max-w-md flex-col gap-5">
        <div className="flex flex-col gap-1.5">
          <h1 className="page-title">Your catalogue card</h1>
          <p>Only the handle is required.</p>
        </div>
        <form onSubmit={submit} className="card flex flex-col gap-2 p-6">
          <Field
            label="Handle"
            value={handle}
            note={note()}
            required
            autoFocus
            autoComplete="off"
            spellCheck={false}
            className="font-mono"
            onChange={(event) => {
              setHandle(event.target.value.trim().toLowerCase())
              save.reset()
            }}
          />
          <Field
            label="Name"
            value={name}
            maxLength={255}
            autoComplete="name"
            onChange={(event) => setName(event.target.value)}
          />
          <Field
            label="Affiliation"
            value={affiliation}
            maxLength={200}
            placeholder="University, lab or company"
            autoComplete="organization"
            onChange={(event) => setAffiliation(event.target.value)}
          />
          <Field
            label="Research interests"
            value={interests}
            note="With commas between them"
            onChange={(event) => setInterests(event.target.value)}
          />
          {save.isError && <Problem>{messageOf(save.error)}</Problem>}
          <Button
            look="solid"
            type="submit"
            className="mt-2"
            disabled={save.isPending || problem !== null || isTaken}
          >
            Start using Paperstack
          </Button>
        </form>
      </div>
    </main>
  )
}

/** The value once it has stopped changing for a moment. */
function useSettled(value: string): string {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), 400)
    return () => clearTimeout(timer)
  }, [value])
  return settled
}
