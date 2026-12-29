import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type FailedJobRead, forgetFailedJob, retryFailedJob } from 'api-client'
import { ask, messageOf } from '@/api'
import { localTime } from '@/admin/format'
import { Figure, Figures, Loaded, PageHead, Section } from '@/admin/parts'
import { jobsQuery } from '@/admin/queries'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'

const KINDS: Record<string, string> = {
  index_pdf: 'Read and index a paper',
  summarize_pdf: 'Write a summary',
  auto_highlight: 'Highlight a paper',
  build_insight: 'Write part of a briefing',
  build_graph: 'Find the connections in a collection',
  copy_file: 'Copy a file to our storage',
  delete_file: 'Delete a file',
  delete_account: 'Delete an account',
}

export function JobsPage() {
  const jobs = useQuery(jobsQuery)
  return (
    <>
      <PageHead
        title="Jobs"
        about="Slow work, like reading a paper or writing a summary, happens in the background. What fails three times in a row ends up here."
      />
      <Loaded query={jobs}>
        {({ waiting, waiting_since, running, failed, failed_jobs }) => (
          <>
            <Figures>
              <Figure
                name="Waiting"
                value={String(waiting)}
                note={waiting_since ? `since ${localTime(waiting_since)}` : undefined}
              />
              <Figure name="Running" value={String(running)} />
              <Figure name="Failed" value={String(failed)} />
            </Figures>
            {failed === 0 ? (
              <p>Nothing has failed.</p>
            ) : (
              <Section
                title="What failed"
                about="Trying again starts from the beginning. Work that uses credits can use them again."
              >
                <ol className="card max-w-3xl divide-y divide-rule px-5">
                  {failed_jobs.map((job) => (
                    <Failed key={job.id} job={job} />
                  ))}
                </ol>
                {failed > failed_jobs.length && (
                  <p>These are the latest {failed_jobs.length}.</p>
                )}
              </Section>
            )}
          </>
        )}
      </Loaded>
    </>
  )
}

function Failed({ job }: { job: FailedJobRead }) {
  const queryClient = useQueryClient()
  const path = { job_id: job.id }
  const change = useMutation({
    mutationFn: (what: 'retry' | 'remove') =>
      ask(what === 'retry' ? retryFailedJob({ path }) : forgetFailedJob({ path })),
    onSuccess: (status) => queryClient.setQueryData(jobsQuery.queryKey, status),
    // Another admin may have been faster.
    onError: () => queryClient.invalidateQueries({ queryKey: jobsQuery.queryKey }),
  })
  const name = KINDS[job.kind] ?? job.kind

  return (
    <li className="flex flex-col gap-2 py-3">
      <div className="flex flex-wrap justify-between gap-x-4">
        <h3 className="font-medium">{name}</h3>
        <time dateTime={job.failed_at} className="text-soft">
          {localTime(job.failed_at)}
        </time>
      </div>
      <p className="text-soft">
        {job.username ? `For @${job.username}` : 'For an account that was deleted'}
      </p>
      <p className="font-mono wrap-anywhere">{job.error ?? 'It isn’t known why.'}</p>
      {job.traceback && (
        <details>
          <summary className="min-h-11 content-center underline underline-offset-3">
            Where it went wrong
          </summary>
          <pre
            tabIndex={0}
            aria-label="Where it went wrong"
            className="max-h-96 overflow-auto border-l border-soft pl-3 font-mono text-[0.8125rem]"
          >
            {job.traceback}
          </pre>
        </details>
      )}
      {change.isError && <Problem>{messageOf(change.error)}</Problem>}
      <div className="flex flex-wrap gap-2">
        <Button
          aria-label={`Try again: ${name}`}
          disabled={change.isPending}
          onClick={() => change.mutate('retry')}
        >
          Try again
        </Button>
        {job.can_be_removed && (
          <Button
            look="quiet"
            aria-label={`Remove from the list: ${name}`}
            disabled={change.isPending}
            onClick={() => change.mutate('remove')}
          >
            Remove from the list
          </Button>
        )}
      </div>
    </li>
  )
}
