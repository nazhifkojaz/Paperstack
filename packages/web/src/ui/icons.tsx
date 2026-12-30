import type { ReactNode } from 'react'

function Icon({ size = 16, children }: { size?: number; children: ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      aria-hidden
    >
      {children}
    </svg>
  )
}

export const PlusIcon = () => (
  <Icon>
    <path d="M8 3v10M3 8h10" />
  </Icon>
)

export const MinusIcon = () => (
  <Icon>
    <path d="M3 8h10" />
  </Icon>
)

export const BackIcon = () => (
  <Icon size={18}>
    <path d="m10 3-5 5 5 5" />
  </Icon>
)

export const ThemeIcon = () => (
  <Icon size={18}>
    <circle cx="8" cy="8" r="5.25" />
    <path d="M8 2.75a5.25 5.25 0 0 1 0 10.5z" fill="currentColor" />
  </Icon>
)

export const TurnIcon = () => (
  <Icon size={18}>
    <path d="M13 8a5 5 0 1 1-1.6-3.7M11.5 1.5v3h-3" />
  </Icon>
)

export const SearchIcon = () => (
  <Icon size={18}>
    <circle cx="7" cy="7" r="4.5" />
    <path d="M10.5 10.5 14 14" />
  </Icon>
)

export const CheckIcon = () => (
  <Icon size={14}>
    <path d="m3 8.5 3.2 3L13 4.5" strokeWidth="2" />
  </Icon>
)

export const CloseIcon = () => (
  <Icon>
    <path d="m4 4 8 8M12 4l-8 8" />
  </Icon>
)

export const OutlineIcon = () => (
  <Icon size={18}>
    <path d="M2 4h12M5 8h9M5 12h9" />
  </Icon>
)

export const MenuIcon = () => (
  <Icon size={18}>
    <path d="M2 4h12M2 8h12M2 12h12" />
  </Icon>
)
