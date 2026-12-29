import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { fetchPaperFile, getPaper, type Paper, uploadPaperFile } from 'api-client'
import { type ReactNode, useEffect } from 'react'
import { ask, messageOf } from '@/api'
import { Desk } from '@/reader/Desk'
import { paperRoute } from '@/router'
import { buttonClass } from '@/ui/Button'
import { ChooseFiles } from '@/ui/ChooseFiles'

export function ReaderPage() {
  const { paperId } = paperRoute.useParams()
  // The key makes that nothing of one paper is still there in the next.
  return <Reader key={paperId} paperId={paperId} />
}

const paperKey = (paperId: string) => ['paper', paperId]

function Reader({ paperId }: { paperId: string }) {
  const queryClient = useQueryClient()
  const paper = useQuery({
    queryKey: paperKey(paperId),
    queryFn: ({ signal }) => ask(getPaper({ signal, path: { paper_id: paperId } })),
  })

  // The page and the highlights show in the library too.
  useEffect(
    () => () => void queryClient.invalidateQueries({ queryKey: ['papers'] }),
    [queryClient],
  )

  if (paper.data?.has_file) return <Desk paper={paper.data} />
  if (paper.data) return <LinkedPaper paper={paper.data} />
  if (paper.isError) {
    return <Message title="This paper can’t be opened">{messageOf(paper.error)}</Message>
  }
  return <Message>Opening the paper</Message>
}

/** Papers from before we kept files ourselves may only have a link. */
function LinkedPaper({ paper }: { paper: Paper }) {
  const queryClient = useQueryClient()
  const { id, title, source_url: address } = paper
  const site = address && URL.canParse(address) ? new URL(address) : null
  const path = { paper_id: id }
  const open = (complete: Paper) => queryClient.setQueryData(paperKey(id), complete)

  const download = useQuery({
    queryKey: ['file', id],
    queryFn: async () => {
      open(await ask(fetchPaperFile({ path })))
      return true
    },
    retry: false,
    staleTime: Infinity,
  })
  const upload = useMutation({
    mutationFn: (file: File) => ask(uploadPaperFile({ path, body: { file } })),
    onSuccess: open,
  })

  if (download.isPending) {
    return <Message>Getting the PDF{site && ` from ${site.hostname}`}</Message>
  }
  if (upload.isPending) return <Message>Uploading the PDF</Message>
  return (
    <Message
      title={title}
      action={
        <>
          <ChooseFiles
            look="solid"
            onFiles={([file]) => {
              if (file) upload.mutate(file)
            }}
          >
            Add the PDF
          </ChooseFiles>
          {site?.protocol.startsWith('http') && (
            <a
              href={site.href}
              target="_blank"
              rel="noopener noreferrer"
              className={buttonClass()}
            >
              Open {site.hostname}
            </a>
          )}
        </>
      }
    >
      {messageOf(upload.error ?? download.error)}
    </Message>
  )
}

type MessageProps = { title?: string; action?: ReactNode; children: ReactNode }

export function Message({ title, action, children }: MessageProps) {
  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <title>Paperstack</title>
      {title ? (
        <div className="card flex w-full max-w-lg flex-col items-start gap-4 p-8">
          <h1 className="page-title">{title}</h1>
          <p>{children}</p>
          <div className="flex flex-wrap gap-2">
            {action}
            <Link to="/" className={buttonClass('quiet')}>
              Go to your library
            </Link>
          </div>
        </div>
      ) : (
        <p role="status">{children}</p>
      )}
    </main>
  )
}
