import type { ComponentProps } from 'react'

const looks = {
  /** The one thing to do here. */
  solid: 'bg-stamp font-semibold text-on-stamp hover:brightness-110',
  outline: 'border border-ink font-medium hover:bg-stock-raised',
  quiet: 'font-medium hover:bg-stock-raised',
  link: 'px-0! underline underline-offset-3 hover:no-underline',
}

export type ButtonLook = keyof typeof looks

export function buttonClass(look: ButtonLook = 'outline', more = '') {
  return `inline-flex min-h-11 items-center justify-center gap-2 rounded-card px-4 text-center ${looks[look]} ${more}`
}

type Props = ComponentProps<'button'> & { look?: ButtonLook }

export function Button({ look, className, ...props }: Props) {
  return <button type="button" className={buttonClass(look, className)} {...props} />
}
