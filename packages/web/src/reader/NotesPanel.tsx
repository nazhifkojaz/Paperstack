import type { UseQueryResult } from '@tanstack/react-query'
import type { Highlight, HighlightChange, HighlightColor, HighlightList } from 'api-client'
import { type ReactNode, useState } from 'react'
import { messageOf } from '@/api'
import type { Citation } from '@/chat/citations'
import { countOf } from '@/library/papers'
import { AutoHighlight } from '@/reader/AutoHighlight'
import type { AutoHighlighting } from '@/reader/autoHighlight'
import { isSaved, useRenameColor } from '@/reader/highlights'
import { HighlightCard } from '@/reader/HighlightCard'
import { HighlightSets } from '@/reader/HighlightSets'
import type { Passage, Task } from '@/reader/passage'
import { PanelBody } from '@/ui/SidePanel'
import { Swatch } from '@/reader/Toolbar'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'

type Props = {
  paperId: string
  query: UseQueryResult<HighlightList>
  /** The highlights in the sets that are shown. */
  shown: Highlight[]
  /** The ids of automatic ones whose words aren't on the page. */
  lost: ReadonlySet<string>
  chosen: string | null
  onChoose: (highlight: Highlight) => void
  onClose: () => void
  onChange: (highlight: Highlight, change: HighlightChange) => void
  onDelete: (highlight: Highlight) => void
  onAsk: (how: Task | 'ask', passage: Passage) => void
  onCite: (citation: Citation) => void
  /** Null if there are no words to look for passages in. */
  auto: AutoHighlighting | null
  pageCount: number
  hiddenSets: ReadonlySet<string>
  onHiddenSets: (sets: ReadonlySet<string>) => void
  target: string | undefined
  onTarget: (set: string) => void
}

export function NotesPanel({ query, ...props }: Props) {
  return (
    <PanelBody>
      {query.data ? (
        <Notes list={query.data} {...props} />
      ) : query.isError ? (
        <>
          <Problem>{messageOf(query.error)}</Problem>
          <Button onClick={() => void query.refetch()}>Try again</Button>
        </>
      ) : (
        <p role="status">Getting your highlights</p>
      )}
    </PanelBody>
  )
}

type NotesProps = Omit<Props, 'query'> & { list: HighlightList }

function Notes({ list, shown, lost, ...props }: NotesProps) {
  const [grouping, setGrouping] = useState<'page' | 'color'>('page')
  const { paperId, chosen, onChoose, onClose, onChange, onDelete, ...others } = props
  const { onAsk, onCite, auto, pageCount, ...sets } = others

  const cards = (highlights: Highlight[]) => (
    <ul>
      {highlights.map((highlight) => (
        <HighlightCard
          key={highlight.id}
          highlight={highlight}
          isLost={lost.has(highlight.id)}
          isChosen={highlight.id === chosen}
          colors={list.colors}
          sets={list.sets}
          onChoose={() => onChoose(highlight)}
          onShow={onClose}
          onChange={(change) => onChange(highlight, change)}
          onDelete={() => onDelete(highlight)}
          onAsk={(how) =>
            onAsk(how, {
              text: highlight.text ?? '',
              page: highlight.page,
              highlight: isSaved(highlight) ? highlight.id : undefined,
            })
          }
          onCite={onCite}
        />
      ))}
    </ul>
  )

  return (
    <>
      {auto && <AutoHighlight auto={auto} colors={list.colors} pageCount={pageCount} />}
      <HighlightSets paperId={paperId} list={list} {...sets} />
      {list.highlights.length === 0 ? (
        <p>
          Select text in the paper to highlight it. To mark several passages in a row, turn on
          the marker above the page.
        </p>
      ) : shown.length === 0 ? (
        <p>All sets are hidden. Tick one to see its highlights here and in the paper.</p>
      ) : (
        <div role="group" aria-label="Group notes" className="flex gap-1">
          <GroupButton isOn={grouping === 'page'} onClick={() => setGrouping('page')}>
            By page
          </GroupButton>
          <GroupButton isOn={grouping === 'color'} onClick={() => setGrouping('color')}>
            By colour
          </GroupButton>
        </div>
      )}
      {grouping === 'page'
        ? [...Map.groupBy(shown, ({ page }) => page)].map(([page, highlights]) => (
            <section key={page} aria-label={`Page ${page}`}>
              <h2 className="font-mono text-[0.9375rem] text-soft">Page {page}</h2>
              {cards(highlights)}
            </section>
          ))
        : list.colors.map((color) => {
            const highlights = shown.filter((highlight) => highlight.color === color.color)
            return (
              highlights.length > 0 && (
                <section key={color.color} aria-label={color.label}>
                  <ColorName {...color} />
                  {cards(highlights)}
                </section>
              )
            )
          })}
      {lost.size > 0 && (
        <p className="text-soft">
          {countOf(lost.size, 'highlight')} couldn’t be placed on the page, because the words
          aren’t written there like that.
        </p>
      )}
    </>
  )
}

type GroupButtonProps = { isOn: boolean; onClick: () => void; children: ReactNode }

function GroupButton({ isOn, ...props }: GroupButtonProps) {
  return (
    <button
      type="button"
      aria-pressed={isOn}
      className="min-h-11 rounded-card px-3 hover:bg-stock-raised aria-pressed:bg-ink aria-pressed:text-stock"
      {...props}
    />
  )
}

/** The name of a colour, to write over. */
function ColorName({ color, label }: HighlightColor) {
  const rename = useRenameColor()
  const [typed, setTyped] = useState<string | null>(null)
  const save = () => {
    const name = typed?.trim()
    if (name && name !== label) rename.mutate({ color, label: name })
    setTyped(null)
  }
  return (
    <>
      <label className="flex items-center gap-2">
        <Swatch color={color} className="size-3.5" />
        <input
          aria-label={`Name of the colour ${label}`}
          value={typed ?? (rename.isPending ? rename.variables.label : label)}
          maxLength={40}
          onChange={(event) => setTyped(event.target.value)}
          onBlur={save}
          onKeyDown={(event) => {
            if (event.key === 'Enter') event.currentTarget.blur()
            if (event.key === 'Escape') setTyped(null)
          }}
          className="h-11 min-w-0 flex-1 border-b border-dashed border-soft bg-transparent font-semibold"
        />
      </label>
      {rename.isError && <Problem>{messageOf(rename.error)}</Problem>}
    </>
  )
}
