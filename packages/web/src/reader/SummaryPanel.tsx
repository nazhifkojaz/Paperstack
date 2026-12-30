import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  generateSummary,
  getSummary,
  type PdfSummaryResponse,
  type PdfSummaryUpdate,
  updateSummary,
} from 'api-client'
import { type SubmitEvent, useEffect, useState } from 'react'
import { ApiError, ask, messageOf } from '@/api'
import { useModel } from '@/credits'
import { PanelBody } from '@/ui/SidePanel'
import { creditsQuery } from '@/queries'
import { ModelLine } from '@/settings/ModelLine'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'

const PARTS = [
  ['problem', 'Problem'],
  ['method', 'Method'],
  ['dataset', 'Data'],
  ['result', 'Result'],
  ['contribution', 'Contribution'],
] as const

const POLL_MS = 2000

const key = (paperId: string) => ['summary', paperId]

function useSummary(paperId: string) {
  return useQuery({
    queryKey: key(paperId),
    queryFn: async ({ signal }) => {
      try {
        return await ask(getSummary({ signal, path: { pdf_id: paperId } }))
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null
        throw error
      }
    },
    refetchInterval: ({ state }) => (isWriting(state.data) ? POLL_MS : false),
    // It may be finished by the time someone comes back to it.
    refetchOnMount: ({ state }) => (isWriting(state.data) ? 'always' : true),
  })
}

const isWriting = (summary: PdfSummaryResponse | null | undefined) =>
  summary?.status === 'generating'

const hasText = (summary: PdfSummaryResponse) =>
  Boolean(summary.tldr ?? PARTS.find(([part]) => summary[part]))

export function SummaryPanel({ paperId }: { paperId: string }) {
  const queryClient = useQueryClient()
  const { data: summary, error, refetch } = useSummary(paperId)
  const [isEditing, setIsEditing] = useState(false)
  const write = useMutation({
    mutationFn: () => ask(generateSummary({ path: { pdf_id: paperId } })),
    onSuccess: (summary) => queryClient.setQueryData(key(paperId), summary),
  })
  const isBusy = isWriting(summary)
  useEffect(() => {
    // It has cost credits by the time it is done.
    if (!isBusy) void queryClient.invalidateQueries({ queryKey: creditsQuery.queryKey })
  }, [isBusy, queryClient])

  if (summary === undefined) {
    return (
      <PanelBody>
        {error ? (
          <>
            <Problem>{messageOf(error)}</Problem>
            <Button onClick={() => void refetch()}>Try again</Button>
          </>
        ) : (
          <p role="status">Getting the summary</p>
        )}
      </PanelBody>
    )
  }
  if (summary && isEditing) {
    return (
      <PanelBody>
        <EditSummary summary={summary} onClose={() => setIsEditing(false)} />
      </PanelBody>
    )
  }
  const written = summary && hasText(summary) ? summary : null
  return (
    <PanelBody>
      {written && <Summary summary={written} />}
      {!written && !isBusy && (
        <div className="flex flex-col gap-1">
          <h2 className="font-serif text-2xl leading-tight font-medium">No summary yet</h2>
          <p>
            It takes about a minute, and tells you the problem, the method, the data and the
            results.
          </p>
        </div>
      )}
      {summary?.status === 'failed' && !write.isPending && (
        <Problem>{summary.error_message ?? 'Writing the summary didn’t work.'}</Problem>
      )}
      {write.isError && <Problem>{messageOf(write.error)}</Problem>}
      {isBusy || write.isPending ? (
        <div role="status" className="flex flex-col gap-2">
          <span>Writing the summary. You can keep reading.</span>
          <span className="working-bar" />
        </div>
      ) : (
        <WriteButton
          isFirst={!written}
          hasEdits={Boolean(written?.edited_fields?.length)}
          onWrite={() => write.mutate()}
          onEdit={() => setIsEditing(true)}
        />
      )}
    </PanelBody>
  )
}

function Summary({ summary }: { summary: PdfSummaryResponse }) {
  return (
    <>
      {summary.tldr && (
        <p className="font-serif text-xl leading-snug wrap-break-word">{summary.tldr}</p>
      )}
      {PARTS.map(
        ([part, name]) =>
          summary[part] && (
            <section key={part} className="border-t border-rule pt-3">
              <h2 className="font-semibold">{name}</h2>
              <p className="text-[0.9375rem] wrap-break-word whitespace-pre-line">
                {summary[part]}
              </p>
            </section>
          ),
      )}
      {summary.key_claims && summary.key_claims.length > 0 && (
        <section className="border-t border-rule pt-3">
          <h2 className="font-semibold">Key claims</h2>
          <ul className="flex list-disc flex-col gap-1 pl-5 text-[0.9375rem] wrap-break-word">
            {summary.key_claims.map((claim) => (
              <li key={claim}>{claim}</li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}

type WriteProps = {
  isFirst: boolean
  hasEdits: boolean
  onWrite: () => void
  onEdit: () => void
}

function WriteButton({ isFirst, hasEdits, onWrite, onEdit }: WriteProps) {
  const model = useModel('analysis')
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-2">
        <Button look={isFirst ? 'solid' : 'outline'} disabled={model.isOut} onClick={onWrite}>
          {isFirst ? 'Write a summary' : 'Write it again'}
        </Button>
        {!isFirst && (
          <Button look="quiet" onClick={onEdit}>
            Edit
          </Button>
        )}
      </div>
      {hasEdits && <p>What you wrote yourself stays as it is.</p>}
      <ModelLine kind="analysis" />
    </div>
  )
}

type Typed = Record<'tldr' | (typeof PARTS)[number][0] | 'key_claims', string>

function asTyped(summary: PdfSummaryResponse): Typed {
  return {
    tldr: summary.tldr ?? '',
    problem: summary.problem ?? '',
    method: summary.method ?? '',
    dataset: summary.dataset ?? '',
    result: summary.result ?? '',
    contribution: summary.contribution ?? '',
    key_claims: (summary.key_claims ?? []).join('\n'),
  }
}

type EditProps = { summary: PdfSummaryResponse; onClose: () => void }

function EditSummary({ summary, onClose }: EditProps) {
  const queryClient = useQueryClient()
  const [before] = useState(() => asTyped(summary))
  const [typed, setTyped] = useState(before)
  const save = useMutation({
    mutationFn: () => {
      // Only what was changed: the rest can still be written again.
      const change: PdfSummaryUpdate = {}
      for (const [part, text] of Object.entries(typed) as [keyof Typed, string][]) {
        if (text === before[part]) continue
        if (part !== 'key_claims') change[part] = text.trim() || null
        else change.key_claims = text.split('\n').flatMap((line) => line.trim() || [])
      }
      return ask(updateSummary({ path: { pdf_id: summary.pdf_id }, body: change }))
    },
    onSuccess: (summary) => {
      queryClient.setQueryData(key(summary.pdf_id), summary)
      onClose()
    },
  })
  const area = (part: keyof Typed, name: string) => (
    <label key={part} className="flex flex-col gap-1 font-medium">
      {name}
      <textarea
        value={typed[part]}
        maxLength={10_000}
        onChange={(event) => setTyped({ ...typed, [part]: event.target.value })}
        className="field-sizing-content min-h-16 w-full resize-y border border-soft bg-transparent p-2 text-[0.9375rem] font-normal"
      />
    </label>
  )
  return (
    <form
      onSubmit={(event: SubmitEvent) => {
        event.preventDefault()
        save.mutate()
      }}
      className="flex flex-col gap-4"
    >
      {area('tldr', 'In short')}
      {PARTS.map(([part, name]) => area(part, name))}
      {area('key_claims', 'Key claims, one on each line')}
      {save.isError && <Problem>{messageOf(save.error)}</Problem>}
      <div className="flex gap-2">
        <Button look="solid" type="submit" disabled={save.isPending}>
          Save
        </Button>
        <Button look="quiet" onClick={onClose}>
          Cancel
        </Button>
      </div>
    </form>
  )
}
