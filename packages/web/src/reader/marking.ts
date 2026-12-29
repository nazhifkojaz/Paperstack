import type { Box } from 'api-client'
import { useEffect, useEffectEvent, useState } from 'react'
import type { PaperView } from '@/reader/pdf/PaperView'
import { readSelection, type SelectedText } from '@/reader/pdf/selection'

/** With the keyboard, or the handles on a touch screen, a selection grows in
 *  steps. This long without a change, and it is done. */
const SETTLED_MS = 350

/** Tells what is selected in the paper, once the selection is finished. */
export function useSelectedText(
  view: PaperView,
  onSelected: (text: SelectedText | null) => void,
) {
  const read = useEffectEvent(() => onSelected(readSelection(view)))
  useEffect(() => {
    const leaving = new AbortController()
    const { signal } = leaving
    let isPressed = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const readIn = (time: number) => {
      clearTimeout(timer)
      timer = setTimeout(read, time)
    }
    const onRelease = () => {
      if (!isPressed) return
      isPressed = false
      readIn(0)
    }
    view.container.addEventListener('pointerdown', () => (isPressed = true), { signal })
    document.addEventListener('pointerup', onRelease, { signal })
    document.addEventListener('pointercancel', onRelease, { signal })
    document.addEventListener(
      'selectionchange',
      () => {
        if (!isPressed) readIn(SETTLED_MS)
      },
      { signal },
    )
    return () => {
      leaving.abort()
      clearTimeout(timer)
    }
  }, [view])
}

/** On a touch screen, dragging scrolls. With the marker on, one finger or a pen
 *  selects text instead, and two fingers still scroll. */
export function useFingerMarking(view: PaperView, isOn: boolean) {
  useEffect(() => {
    if (!isOn) return
    const leaving = new AbortController()
    const { signal } = leaving
    const { container } = view
    let start: Caret | null = null
    container.addEventListener(
      'pointerdown',
      ({ pointerType, isPrimary, clientX, clientY }) => {
        start = pointerType !== 'mouse' && isPrimary ? caretAt(clientX, clientY) : null
      },
      { signal },
    )
    container.addEventListener(
      'pointermove',
      ({ isPrimary, clientX, clientY }) => {
        const end = start && isPrimary ? caretAt(clientX, clientY) : null
        if (!start || !end) return
        document
          .getSelection()
          ?.setBaseAndExtent(start.node, start.offset, end.node, end.offset)
      },
      { signal },
    )
    for (const end of ['pointerup', 'pointercancel'] as const) {
      container.addEventListener(end, () => (start = null), { signal })
    }
    return () => leaving.abort()
  }, [view, isOn])
}

type Caret = { node: Node; offset: number }

/** Older iPads only know the second way to ask for it. */
const asks: Partial<Pick<Document, 'caretPositionFromPoint' | 'caretRangeFromPoint'>> = document

function caretAt(x: number, y: number): Caret | null {
  const position = asks.caretPositionFromPoint?.(x, y)
  // eslint-disable-next-line @typescript-eslint/no-deprecated -- see above
  const range = position ? null : asks.caretRangeFromPoint?.(x, y)
  const node = position?.offsetNode ?? range?.startContainer
  if (node?.nodeType !== Node.TEXT_NODE) return null
  return { node, offset: position?.offset ?? range?.startOffset ?? 0 }
}

type Frame = { left: number; top: number; width: number; height: number }

const SMALLEST = 0.01

/** Lets someone draw a box around a figure or a table. Returns what to show of it
 *  while they do. */
export function useBoxDrawing(
  view: PaperView,
  isOn: boolean,
  onDrawn: (page: number, box: Box) => void,
): Frame | null {
  const [frame, setFrame] = useState<Frame | null>(null)
  const finish = useEffectEvent(onDrawn)
  useEffect(() => {
    if (!isOn) return
    const leaving = new AbortController()
    const { signal } = leaving
    const { container } = view
    let start: { x: number; y: number; page: number } | null = null

    const rectTo = ({ clientX, clientY }: PointerEvent, from: { x: number; y: number }) => ({
      left: Math.min(from.x, clientX),
      top: Math.min(from.y, clientY),
      right: Math.max(from.x, clientX),
      bottom: Math.max(from.y, clientY),
    })
    container.addEventListener(
      'pointerdown',
      (event) => {
        const spot = view.pointOn(event.clientX, event.clientY)
        if (!spot || !event.isPrimary || event.button !== 0) return
        event.preventDefault()
        container.setPointerCapture(event.pointerId)
        start = { x: event.clientX, y: event.clientY, page: spot.page }
      },
      { signal },
    )
    container.addEventListener(
      'pointermove',
      (event) => {
        if (!start) return
        const { left, top, right, bottom } = rectTo(event, start)
        const screen = container.getBoundingClientRect()
        setFrame({
          left: left - screen.left + container.scrollLeft,
          top: top - screen.top + container.scrollTop,
          width: right - left,
          height: bottom - top,
        })
      },
      { signal },
    )
    container.addEventListener(
      'pointerup',
      (event) => {
        if (start) {
          const box = view.boxAt(start.page, rectTo(event, start))
          if (box.w > SMALLEST && box.h > SMALLEST) finish(start.page, box)
        }
        start = null
        setFrame(null)
      },
      { signal },
    )
    container.addEventListener(
      'pointercancel',
      () => {
        start = null
        setFrame(null)
      },
      { signal },
    )
    return () => leaving.abort()
  }, [view, isOn])
  return frame
}
