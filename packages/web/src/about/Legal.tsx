import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { type ReactNode, useId } from 'react'
import { messageOf } from '@/api'
import { aboutQuery } from '@/about/queries'
import { fullDay } from '@/settings/devices'
import { Problem } from '@/ui/Field'

type LegalPageProps = { title: string; about: string; changed: string; children: ReactNode }

/** A page of text that anyone can read, signed in or not. */
export function LegalPage({ title, about, changed, children }: LegalPageProps) {
  const { error } = useQuery(aboutQuery)
  return (
    <div className="mx-auto flex min-h-dvh max-w-3xl flex-col gap-6 px-4 py-8 sm:px-8">
      <title>{`${title} | Paperstack`}</title>
      <header>
        <Link to="/" className="font-serif text-2xl hover:underline hover:underline-offset-4">
          Paperstack
        </Link>
      </header>
      <main id="main" className="card flex flex-col gap-8 px-5 py-8 sm:px-10">
        <div className="flex max-w-prose flex-col gap-2">
          <h1 className="page-title">{title}</h1>
          <p>{about}</p>
          <p className="text-soft">Last changed on {fullDay(changed)}</p>
        </div>
        {error && <Problem>{messageOf(error)}</Problem>}
        {children}
      </main>
      <footer>
        <LegalLinks />
      </footer>
    </div>
  )
}

export function Part({ title, children }: { title: string; children: ReactNode }) {
  const titleId = useId()
  return (
    <section
      aria-labelledby={titleId}
      className="flex max-w-prose flex-col gap-3 [&_a]:underline [&_a]:underline-offset-3 [&_a:hover]:no-underline [&_ul]:flex [&_ul]:list-disc [&_ul]:flex-col [&_ul]:gap-2 [&_ul]:pl-5"
    >
      <h2 id={titleId} className="font-serif text-2xl leading-tight font-medium">
        {title}
      </h2>
      {children}
    </section>
  )
}

/** The person or company behind this copy. */
export function Operator() {
  const operator = useQuery(aboutQuery).data?.operator
  return operator ?? 'The person who runs this website'
}

/** How to reach them, in the middle of a sentence. */
export function Contact() {
  const about = useQuery(aboutQuery).data
  if (!about?.contact) return 'the person who runs this website'
  return <a href={`mailto:${about.contact}`}>{about.contact}</a>
}

export function SourceLink({ children }: { children: ReactNode }) {
  const about = useQuery(aboutQuery).data
  if (!about) return children
  return (
    <a
      href={about.source_url}
      target="_blank"
      rel="noopener noreferrer"
      className="underline underline-offset-3 hover:no-underline"
    >
      {children}
    </a>
  )
}

export function LegalLinks() {
  const look =
    'inline-flex min-h-11 items-center underline underline-offset-3 hover:no-underline'
  return (
    <ul className="flex flex-wrap gap-x-6">
      <li>
        <Link to="/privacy" className={look}>
          Privacy
        </Link>
      </li>
      <li>
        <Link to="/terms" className={look}>
          Terms
        </Link>
      </li>
      <li className="inline-flex min-h-11 items-center">
        <SourceLink>Source code</SourceLink>
      </li>
    </ul>
  )
}
