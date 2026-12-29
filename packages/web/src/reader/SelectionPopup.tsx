import type { HighlightColor } from 'api-client'
import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'
import type { ColorName } from '@/reader/highlights'
import type { PaperView } from '@/reader/pdf/PaperView'
import type { SelectedText } from '@/reader/pdf/selection'
import { ColorButton } from '@/reader/Toolbar'

type Props = {
  view: PaperView
  selected: SelectedText
  colors: HighlightColor[]
  onMark: (color: ColorName) => void
  onClose: () => void
}

const GAP = 8

/** What can be done with the selected text, right below it. */
export function SelectionPopup({ view, selected, colors, onMark, onClose }: Props) {
  const ref = useRef<HTMLDivElement>(null)
  const [place, setPlace] = useState({ left: 0, top: 0 })

  useLayoutEffect(() => {
    const popup = ref.current
    if (!popup) return
    const { container } = view
    const screen = container.getBoundingClientRect()
    const { first, last } = selected
    const below = last.bottom + GAP
    const above = first.top - GAP - popup.offsetHeight
    const hasRoom = below + popup.offsetHeight <= screen.bottom
    const top = hasRoom ? below : Math.max(above, screen.top + GAP)
    const middle = (last.left + last.right) / 2 - popup.offsetWidth / 2
    const left = Math.min(
      Math.max(middle, screen.left + GAP),
      screen.left + container.clientWidth - popup.offsetWidth - GAP,
    )
    setPlace({
      left: left - screen.left + container.scrollLeft,
      top: top - screen.top + container.scrollTop,
    })
  }, [view, selected])

  const close = useEffectEvent(onClose)
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [])

  return (
    <div
      ref={ref}
      role="dialog"
      aria-label="Selected text"
      // Pressing a button here must not undo the selection.
      onPointerDown={(event) => event.stopPropagation()}
      onMouseDown={(event) => event.preventDefault()}
      style={place}
      className="absolute z-10 w-93 max-w-[calc(100%-1rem)] rounded-card bg-stock px-2 py-1.5 shadow-[0_1px_0_rgb(35_32_27/0.3),0_16px_32px_-10px_rgb(10_13_16/0.6)]"
    >
      <div className="flex">
        {colors.map(({ color, label }) => (
          <ColorButton
            key={color}
            color={color}
            label={`Highlight as ${label}`}
            onClick={() => onMark(color)}
          />
        ))}
      </div>
      <div className="flex justify-between border-t border-rule pt-0.5">
        <PopupButton
          onClick={() => {
            void navigator.clipboard.writeText(selected.text)
            onClose()
          }}
        >
          Copy
        </PopupButton>
      </div>
    </div>
  )
}

function PopupButton({ onClick, children }: { onClick: () => void; children: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="h-11 rounded-card px-3 font-semibold hover:bg-stock-raised"
    >
      {children}
    </button>
  )
}
