import { type ComponentProps, type ReactNode, useId } from 'react'

type Props = ComponentProps<'input'> & {
  label: string
  note?: ReactNode
}

/** React focuses a field while the dialog around it is still closed, which does
 *  nothing. A dialog that opens looks for this attribute, which React leaves out. */
function focusInDialog(input: HTMLInputElement | null) {
  input?.setAttribute('autofocus', '')
}

/** A line to write on, like the ruled lines of a catalogue card. */
export function Field({ label, note, className = '', autoFocus, ...props }: Props) {
  const id = useId()
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      <input
        id={id}
        autoFocus={autoFocus}
        ref={autoFocus ? focusInDialog : undefined}
        aria-describedby={`${id}-note`}
        className={`h-11 w-full border-b border-soft bg-transparent px-1 text-[0.9375rem] placeholder:text-soft ${className}`}
        {...props}
      />
      <p id={`${id}-note`} aria-live="polite" className="min-h-5 text-[0.8125rem] text-soft">
        {note}
      </p>
    </div>
  )
}

export function Problem({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="border-l-2 border-stamp pl-3">
      {children}
    </p>
  )
}
