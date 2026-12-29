import { Contact, LegalPage, Operator, Part, SourceLink } from '@/about/Legal'

export function TermsPage() {
  return (
    <LegalPage
      title="Terms"
      about="The rules for using Paperstack. By signing in, you agree to them."
      changed="2026-12-30T12:00:00Z"
    >
      <Part title="Who this is between">
        <p>
          <Operator /> runs Paperstack, and you use it. You have to be at least 16 years old,
          and your account is only for you.
        </p>
      </Part>

      <Part title="Your papers">
        <p>
          Everything you add or write stays yours. You allow us to store it and to process it,
          as far as Paperstack needs that to work for you.
        </p>
        <p>
          Only add papers that you may copy and process like this. Paperstack is for reading and
          research of your own. It shows your papers to nobody else.
        </p>
      </Part>

      <Part title="The assistant makes mistakes">
        <p>
          Answers, highlights, summaries and briefings are written by language models. They can
          be wrong, even if they sound sure and name a page. Check the page before you rely on
          it, and don’t use them instead of advice from an expert.
        </p>
      </Part>

      <Part title="What isn’t allowed">
        <ul>
          <li>Breaking the law, or the rights of others.</li>
          <li>
            Trying to reach data of other people, to get around limits, or to overload the
            service.
          </li>
          <li>Selling access to Paperstack, or using it as a way to get at the models.</li>
        </ul>
        <p>
          If you do any of this, we can block your account. We tell you why, unless the law
          forbids it, and you still get your data.
        </p>
      </Part>

      <Part title="Limits and changes">
        <p>
          How much you can store and ask depends on your plan. We can change these limits, and
          Paperstack itself. If we change these terms, the date at the top changes too.
        </p>
        <p>
          You can stop at any time by deleting your account. If we ever close Paperstack, we say
          so here at least 30 days before, so that you can download your work.
        </p>
      </Part>

      <Part title="No guarantee">
        <p>
          We take care, but Paperstack can be down, and data can get lost. Keep a copy of what
          matters to you: Settings has a download of everything. As far as the law allows, we
          aren’t liable for damage that comes from using Paperstack. That doesn’t take away
          rights that the law gives you.
        </p>
      </Part>

      <Part title="Copyright complaints">
        <p>
          Is something of yours stored here without your permission? Write to <Contact />. Say
          which work it is, where you found it, and how we can reach you. We look into it, and
          remove what shouldn’t be here.
        </p>
      </Part>

      <Part title="The source code">
        <p>
          Paperstack is free software under the GNU Affero General Public License, version 3.
          You can <SourceLink>read, use and change its source code</SourceLink>.
        </p>
      </Part>
    </LegalPage>
  )
}
