import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { endOtherSessions, endSession, type SessionInfo } from 'api-client'
import { ask, messageOf } from '@/api'
import { deviceName, lastUsed } from '@/settings/devices'
import { accountQuery, sessionsQuery } from '@/settings/queries'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'

const PROVIDERS = { github: 'GitHub', google: 'Google' }

export function SessionSection() {
  const queryClient = useQueryClient()
  const logins = useQuery(accountQuery).data?.logins
  const sessions = useQuery(sessionsQuery)
  const refresh = () => queryClient.invalidateQueries({ queryKey: sessionsQuery.queryKey })
  const end = useMutation({
    mutationFn: (id: string) => ask(endSession({ path: { session_id: id } })),
    onSettled: refresh,
  })
  const endOthers = useMutation({
    mutationFn: () => ask(endOtherSessions()),
    onSettled: refresh,
  })
  const problem = sessions.error ?? end.error ?? endOthers.error
  const hasOthers = sessions.data?.some(({ current }) => !current)

  return (
    <div className="flex flex-col gap-4">
      {logins && logins.length > 0 && (
        <ul className="flex flex-col gap-1">
          {logins.map(({ provider, email }) => (
            <li key={`${provider} ${email ?? ''}`} className="wrap-anywhere">
              You sign in with {PROVIDERS[provider]}
              {email && ` as ${email}`}.
            </li>
          ))}
        </ul>
      )}
      <h3 className="font-semibold">Browsers that are signed in</h3>
      {problem && <Problem>{messageOf(problem)}</Problem>}
      <ul className="divide-y divide-rule border-y border-rule">
        {sessions.data?.map((session) => (
          <Browser
            key={session.id}
            session={session}
            isEnding={end.isPending && end.variables === session.id}
            onEnd={() => end.mutate(session.id)}
          />
        ))}
      </ul>
      {hasOthers && (
        <Button
          className="self-start"
          disabled={endOthers.isPending}
          onClick={() => endOthers.mutate()}
        >
          Sign out everywhere else
        </Button>
      )}
    </div>
  )
}

type BrowserProps = { session: SessionInfo; isEnding: boolean; onEnd: () => void }

function Browser({ session, isEnding, onEnd }: BrowserProps) {
  const name = deviceName(session.device)
  return (
    <li className="flex min-h-14 items-center justify-between gap-4 py-1.5">
      <div>
        <p className="font-medium">{name}</p>
        <p className="text-[0.8125rem] text-soft">
          {session.current ? 'This browser' : lastUsed(session.last_seen_at)}
        </p>
      </div>
      {!session.current && (
        <Button
          look="quiet"
          aria-label={`Sign out ${name}`}
          disabled={isEnding}
          onClick={onEnd}
        >
          Sign out
        </Button>
      )}
    </li>
  )
}
