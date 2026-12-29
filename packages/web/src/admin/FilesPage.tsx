import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type CopyProblem, startFileCopy, stopFileCopy } from 'api-client'
import { ask, messageOf } from '@/api'
import { Figure, Figures, Loaded, PageHead, Section, TableFrame } from '@/admin/parts'
import { filesQuery } from '@/admin/queries'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'

const REASONS: Record<CopyProblem['reason'], string> = {
  login: 'The login at GitHub or Google doesn’t work any more. Its owner has to sign in again.',
  missing: 'The file isn’t in the repo or in Drive any more.',
  changed: 'The file isn’t the one that was added. Someone changed it since.',
  other: 'Something else went wrong. The worker’s log says what.',
}

export function FilesPage() {
  const queryClient = useQueryClient()
  const files = useQuery(filesQuery)
  const change = useMutation({
    mutationFn: (what: 'all' | 'mine' | 'stop') =>
      ask(what === 'stop' ? stopFileCopy() : startFileCopy({ body: { scope: what } })),
    onSuccess: (status) => queryClient.setQueryData(filesQuery.queryKey, status),
  })
  const now = files.data
  const canStart = now?.configured && now.remaining > 0 && !change.isPending

  return (
    <>
      <PageHead
        title="Files"
        about="Copies older papers from their owners’ GitHub repos and Google Drives to our own storage. The originals are only read. You can stop, and go on later."
      >
        {now?.active ? (
          <Button disabled={change.isPending} onClick={() => change.mutate('stop')}>
            Stop
          </Button>
        ) : (
          <>
            <Button disabled={!canStart} onClick={() => change.mutate('mine')}>
              Copy only mine
            </Button>
            <Button look="solid" disabled={!canStart} onClick={() => change.mutate('all')}>
              Copy everyone’s
            </Button>
          </>
        )}
      </PageHead>
      {change.isError && <Problem>{messageOf(change.error)}</Problem>}
      <Loaded query={files}>
        {({ configured, stored, remaining, active, problems }) => (
          <>
            {!configured && (
              <p>
                Our storage isn’t set up on this server yet. “Paper storage” in DEPLOYMENT.md
                says how.
              </p>
            )}
            <Figures>
              <Figure name="In our storage" value={String(stored)} />
              <Figure name="Only at GitHub or Google" value={String(remaining)} />
              <Figure name="Being copied" value={String(active)} />
            </Figures>
            {problems.length > 0 && (
              <Section title="What couldn’t be copied">
                <TableFrame name="What couldn’t be copied">
                  <thead>
                    <tr className="border-b border-ink">
                      {['Why', 'Papers', 'Users'].map((name) => (
                        <th key={name} scope="col" className="px-4 py-2.5 font-semibold">
                          {name}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {problems.map(({ reason, papers, users }) => (
                      <tr key={reason} className="border-b border-rule last:border-0">
                        <th scope="row" className="px-4 py-2.5 font-normal">
                          {REASONS[reason]}
                        </th>
                        <td className="px-4 py-2.5 font-mono">{papers}</td>
                        <td className="px-4 py-2.5 font-mono">{users}</td>
                      </tr>
                    ))}
                  </tbody>
                </TableFrame>
              </Section>
            )}
          </>
        )}
      </Loaded>
    </>
  )
}
