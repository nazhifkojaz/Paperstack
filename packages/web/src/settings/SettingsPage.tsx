import { type ReactNode, useId } from 'react'
import { LegalLinks } from '@/about/Legal'
import { DeletionSection } from '@/settings/DeletionSection'
import { ExportSection } from '@/settings/ExportSection'
import { KeySection } from '@/settings/KeySection'
import { ModelSection } from '@/settings/ModelSection'
import { ProfileSection } from '@/settings/ProfileSection'
import { SessionSection } from '@/settings/SessionSection'
import { UsageSection } from '@/settings/UsageSection'

export function SettingsPage() {
  return (
    <main id="main" className="flex min-w-0 flex-col gap-8 px-4 pt-6 pb-16 sm:px-8">
      <title>Settings | Paperstack</title>
      <h1 className="page-title">Settings</h1>
      <Section title="Your card" about="Only you see this.">
        <ProfileSection />
      </Section>
      <Section
        id="models"
        title="Models"
        about="Who answers your questions and reads your papers. Paperstack’s own models use your daily credits."
      >
        <ModelSection />
      </Section>
      <Section
        id="keys"
        title="Your own key"
        about="With a key from OpenCode you can pick any of its models. You pay OpenCode directly, and it costs no credits."
      >
        <KeySection />
      </Section>
      <Section
        title="What you use"
        about="Your credits for today, and the files we keep for you."
      >
        <UsageSection />
      </Section>
      <Section
        title="Signing in"
        about="A browser is signed out after 30 days without a visit."
      >
        <SessionSection />
      </Section>
      <Section title="A copy for yourself" about="It’s your work. Take it anywhere, any time.">
        <ExportSection />
      </Section>
      <Section title="Deleting your account" about="Everything goes, after a week to think.">
        <DeletionSection />
      </Section>
      <footer className="border-t border-soft pt-2">
        <LegalLinks />
      </footer>
    </main>
  )
}

type SectionProps = { id?: string; title: string; about: string; children: ReactNode }

function Section({ id, title, about, children }: SectionProps) {
  const titleId = useId()
  return (
    <section
      id={id}
      aria-labelledby={titleId}
      className="grid max-w-5xl scroll-mt-6 gap-x-8 gap-y-3 border-t border-soft pt-4 xl:grid-cols-[15rem_minmax(0,1fr)]"
    >
      <div className="flex flex-col gap-1">
        <h2 id={titleId} className="font-serif text-2xl leading-tight font-medium">
          {title}
        </h2>
        <p className="max-w-prose">{about}</p>
      </div>
      <div className="card p-5 sm:p-6">{children}</div>
    </section>
  )
}
