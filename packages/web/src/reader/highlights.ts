import {
  type QueryClient,
  queryOptions,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query'
import {
  addHighlight,
  addHighlightSet,
  changeHighlight,
  deleteHighlight,
  deleteHighlightSet,
  type Highlight,
  type HighlightChange,
  type HighlightColor,
  type HighlightList,
  listHighlights,
  type NewHighlight,
  renameHighlightColor,
  renameHighlightSet,
} from 'api-client'
import { ask } from '@/api'

export type ColorName = HighlightColor['color']

export const markColor = (color: ColorName) => `var(--mark-${color})`

export function highlightsQuery(paperId: string) {
  return queryOptions({
    queryKey: ['highlights', paperId],
    queryFn: ({ signal }) => ask(listHighlights({ signal, path: { paper_id: paperId } })),
  })
}

/** Changes what is shown right away, before the server has it. */
function editHighlights(
  queryClient: QueryClient,
  paperId: string,
  edit: (highlights: Highlight[]) => Highlight[],
) {
  queryClient.setQueryData(highlightsQuery(paperId).queryKey, (list) =>
    list ? { ...list, highlights: edit(list.highlights).toSorted(inReadingOrder) } : list,
  )
}

export function inReadingOrder(one: Highlight, two: Highlight): number {
  const [first, second] = [one.boxes[0], two.boxes[0]]
  return (
    one.page - two.page ||
    // What has no place yet comes after the rest of its page.
    (first?.y ?? 2) - (second?.y ?? 2) ||
    (first?.x ?? 0) - (second?.x ?? 0)
  )
}

/** Saves a change to a paper's highlights. It shows at once, and is taken back when
 *  saving didn't work. */
function useEdit<Input, Output>(
  paperId: string,
  save: (input: Input) => Promise<Output>,
  edit: (highlights: Highlight[], input: Input) => Highlight[],
  onSaved?: (output: Output, input: Input) => void,
) {
  const queryClient = useQueryClient()
  const query = highlightsQuery(paperId)
  return useMutation({
    // One after the other, so that the last change is the one that stays.
    scope: { id: `highlights-${paperId}` },
    mutationFn: save,
    onMutate: async (input) => {
      await queryClient.cancelQueries({ queryKey: query.queryKey })
      const before = queryClient.getQueryData(query.queryKey)
      editHighlights(queryClient, paperId, (highlights) => edit(highlights, input))
      return before
    },
    onSuccess: onSaved,
    onError: (_error, _input, before) => {
      queryClient.setQueryData(query.queryKey, before)
      void queryClient.invalidateQueries({ queryKey: query.queryKey })
    },
  })
}

/** Highlights that are being saved have an id that starts with this. */
const UNSAVED = 'new-'
let unsaved = 0

export const isSaved = ({ id }: Highlight) => !id.startsWith(UNSAVED)

/** Adds highlights, and tells which id each one got. */
export function useAddHighlight(paperId: string, onAdded: (id: string) => void) {
  const queryClient = useQueryClient()
  const query = highlightsQuery(paperId)
  const { mutate, ...rest } = useEdit(
    paperId,
    (added: { id: string; highlight: NewHighlight }) =>
      ask(addHighlight({ path: { paper_id: paperId }, body: added.highlight })),
    (highlights, { id, highlight: { page, boxes, text = null, color, set_id } }) => [
      ...highlights,
      {
        id,
        set_id: set_id ?? '',
        page,
        boxes,
        text,
        color,
        kind: text ? 'text' : 'area',
        note: null,
        explanation: null,
        paraphrase: null,
      },
    ],
    ({ id, set_id }, { id: temporary }) => {
      editHighlights(queryClient, paperId, (highlights) =>
        highlights.map((other) => (other.id === temporary ? { ...other, id, set_id } : other)),
      )
      const list = queryClient.getQueryData(query.queryKey)
      // The first highlight makes the set it is in.
      if (!list?.sets.some((set) => set.id === set_id)) {
        void queryClient.invalidateQueries({ queryKey: query.queryKey })
      }
      onAdded(id)
    },
  )
  return {
    ...rest,
    add: (highlight: NewHighlight) => mutate({ id: `${UNSAVED}${unsaved++}`, highlight }),
  }
}

/** Browsers only allow this for requests up to 64 KB. */
const LONGEST_TO_KEEP_ALIVE = 15_000

export function useChangeHighlight(paperId: string) {
  return useEdit(
    paperId,
    ({ id, ...change }: HighlightChange & { id: string }) => {
      // So that a note still arrives when the page is closed right after typing it.
      const keepalive = (change.note ?? '').length < LONGEST_TO_KEEP_ALIVE
      return ask(changeHighlight({ path: { highlight_id: id }, body: change, keepalive }))
    },
    (highlights, { id, color, note, set_id }) =>
      highlights.map((highlight) =>
        highlight.id === id
          ? {
              ...highlight,
              color: color ?? highlight.color,
              note: note === undefined ? highlight.note : note,
              set_id: set_id ?? highlight.set_id,
            }
          : highlight,
      ),
  )
}

export function useDeleteHighlight(paperId: string) {
  return useEdit(
    paperId,
    (id: string) => ask(deleteHighlight({ path: { highlight_id: id } })),
    (highlights, id) => highlights.filter((highlight) => highlight.id !== id),
  )
}

export type SetChange = { id?: string; name?: string }

/** Adds a set (without an id), renames it, or deletes it (without a name). */
export function useChangeSet(paperId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, name }: SetChange) => {
      if (!id) {
        await ask(addHighlightSet({ path: { paper_id: paperId }, body: { name: name ?? '' } }))
      } else if (name) {
        await ask(renameHighlightSet({ path: { set_id: id }, body: { name } }))
      } else {
        await ask(deleteHighlightSet({ path: { set_id: id } }))
      }
    },
    onSettled: () => queryClient.invalidateQueries(highlightsQuery(paperId)),
  })
}

/** Gives a colour another name, in all papers. */
export function useRenameColor() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ color, label }: HighlightColor) =>
      ask(renameHighlightColor({ path: { color }, body: { label } })),
    onSuccess: (colors) => {
      queryClient.setQueriesData<HighlightList>({ queryKey: ['highlights'] }, (list) =>
        list ? { ...list, colors } : list,
      )
    },
  })
}
