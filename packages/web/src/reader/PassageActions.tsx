import { type ReactNode, useState } from 'react'
import { LEVELS, type Task } from '@/reader/passage'

type Props = {
  onAsk: (how: Task | 'ask') => void
  children?: ReactNode
}

/** What the assistant can do with a passage. */
export function PassageActions({ onAsk, children }: Props) {
  // Null until someone has looked at the ways to paraphrase.
  const [isChoosing, setIsChoosing] = useState<boolean | null>(null)
  if (isChoosing) {
    return (
      <div
        key="levels"
        role="group"
        aria-label="Paraphrase"
        className="flex flex-wrap items-center"
      >
        {LEVELS.map(([task, name], index) => (
          <PassageButton key={task} autoFocus={index === 0} onClick={() => onAsk(task)}>
            {name}
          </PassageButton>
        ))}
        <PassageButton onClick={() => setIsChoosing(false)}>Back</PassageButton>
      </div>
    )
  }
  return (
    <div key="actions" className="flex flex-wrap items-center justify-between">
      <PassageButton onClick={() => onAsk('explain')}>Explain</PassageButton>
      <PassageButton autoFocus={isChoosing === false} onClick={() => setIsChoosing(true)}>
        Paraphrase
      </PassageButton>
      <PassageButton onClick={() => onAsk('ask')}>Ask</PassageButton>
      {children}
    </div>
  )
}

type ButtonProps = { onClick: () => void; autoFocus?: boolean; children: string }

export function PassageButton({ children, ...props }: ButtonProps) {
  return (
    <button
      type="button"
      className="h-11 rounded-card px-3 font-semibold hover:bg-stock-raised"
      {...props}
    >
      {children}
    </button>
  )
}
