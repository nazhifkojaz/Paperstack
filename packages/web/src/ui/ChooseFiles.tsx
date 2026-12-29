import { type ReactNode, useRef } from 'react'
import { Button, type ButtonLook } from '@/ui/Button'

type Props = {
  onFiles: (files: File[]) => void
  multiple?: boolean
  look?: ButtonLook
  children: ReactNode
}

/** A button to pick PDFs from the computer. */
export function ChooseFiles({ onFiles, multiple = false, look, children }: Props) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <Button look={look} onClick={() => input.current?.click()}>
        {children}
      </Button>
      <input
        ref={input}
        type="file"
        accept="application/pdf,.pdf"
        multiple={multiple}
        hidden
        data-testid="files"
        onChange={(event) => {
          onFiles([...(event.target.files ?? [])])
          event.target.value = '' // or the same file can't be chosen again
        }}
      />
    </>
  )
}
