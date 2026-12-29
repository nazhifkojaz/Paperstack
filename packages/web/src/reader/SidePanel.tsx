import type { ReactNode } from 'react'

/** What is open next to the paper. On a narrow screen, it goes over it. */
export function SidePanel({ label, children }: { label: string; children: ReactNode }) {
  return (
    <aside
      aria-label={label}
      className="flex w-100 shrink-0 flex-col border-l border-rule bg-stock max-lg:absolute max-lg:inset-y-0 max-lg:right-0 max-lg:z-20 max-lg:w-[min(25rem,100%)] max-lg:shadow-lift"
    >
      {children}
    </aside>
  )
}

export function PanelBody({ children }: { children: ReactNode }) {
  return (
    <div className="flex flex-1 flex-col gap-4 overflow-y-auto px-5 pt-4 pb-8">{children}</div>
  )
}
