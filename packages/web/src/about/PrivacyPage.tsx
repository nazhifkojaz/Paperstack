import { useQuery } from '@tanstack/react-query'
import { Contact, LegalPage, Operator, Part } from '@/about/Legal'
import { aboutQuery } from '@/about/queries'

/** Keep this true: whoever changes what is stored or sent changes this page as well. */
export function PrivacyPage() {
  const hosting = useQuery(aboutQuery).data?.hosting
  return (
    <LegalPage
      title="Privacy"
      about="What Paperstack knows about you, who else gets to see some of it, and how to get rid of it."
      changed="2026-12-30T12:00:00Z"
    >
      <Part title="Who is responsible">
        <p>
          <Operator /> runs Paperstack and is responsible for your data. For questions, requests
          and complaints, write to <Contact />.
        </p>
        {hosting && <p>{hosting}</p>}
      </Part>

      <Part title="What we keep">
        <ul>
          <li>
            <strong>Your account:</strong> your name, your email address and the address of your
            profile picture, as Google or GitHub gave them to us, and what you write on your
            card.
          </li>
          <li>
            <strong>Your work:</strong> your papers, highlights, notes, collections and chats,
            and what the assistant wrote for you.
          </li>
          <li>
            <strong>An index of your papers:</strong> their text in short passages, each with a
            row of numbers that makes it possible to search by meaning.
          </li>
          <li>
            <strong>How much you use the assistant:</strong> when, for what, with which model,
            and how much text went back and forth. Not the text itself.
          </li>
          <li>
            <strong>Where you are signed in:</strong> the kind of browser, and when you last
            used it. You are signed out after 30 days without a visit.
          </li>
          <li>
            <strong>Visits:</strong> our server notes the time, the address of the page, your IP
            address and your browser. That helps us find faults and stop abuse. It is deleted
            after 14 days.
          </li>
          <li>
            <strong>Faults:</strong> if something goes wrong while we work for you, our server
            notes what and where. We keep these notes until we have looked into them, or until
            newer ones take their place.
          </li>
          <li>
            <strong>Your own OpenCode key</strong>, if you connect one. It is encrypted, and
            nobody gets to see it again.
          </li>
          <li>
            <strong>Access to your GitHub or Google Drive</strong>, if you used the first
            version of Paperstack. That is where it kept your papers. The keys for it are
            encrypted, and we only use them for your papers.
          </li>
        </ul>
      </Part>

      <Part title="What we don’t do">
        <p>
          There are no ads and no trackers. Your browser loads nothing from other websites. We
          don’t sell your data, and we don’t train models with it. We look at your papers and
          chats only if you ask us to, or if we have to look into abuse.
        </p>
        <p>
          One cookie keeps you signed in, and another one exists for a few minutes while you
          sign in. Whether you like it light or dark is saved in your browser. That is all, so
          there is no cookie banner.
        </p>
      </Part>

      <Part title="Who else gets something">
        <p>
          Some things need help from others. They get what they need for that, but not your
          name, your email address or your IP address. Of course, there can be names in a paper
          or in your question.
        </p>
        <ul>
          <li>
            <strong>OpenCode</strong> (Anomaly Innovations, Inc., USA) runs the language models.
            It gets the text of your papers to index them, and your questions with the passages
            that fit them. For highlights and summaries, it gets the text of the paper. OpenCode
            passes this on to the companies that serve the models. According to OpenCode, those
            that we use don’t keep it and don’t train with it.
          </li>
          <li>
            <strong>Anthropic</strong> (USA) gets the same if one of our models is a Claude
            model. It doesn’t train with it, and normally deletes it within 30 days.
          </li>
          <li>
            <strong>Your own key:</strong> if you pick a model on your own OpenCode key, what
            you agreed with OpenCode counts for your questions. Indexing and searching still use
            ours.
          </li>
          <li>
            <strong>Catalogues of papers:</strong> to find out who wrote a paper, and what it
            cites, we send its DOI, ISBN or title to doi.org, OpenAlex, Semantic Scholar or Open
            Library. To get a paper for you, we ask arXiv or the website you name.
          </li>
          <li>
            <strong>Google or GitHub</strong>, when you sign in with them. They know then that
            you use Paperstack. They don’t learn what you do here.
          </li>
        </ul>
        <p>We also hand over data if the law forces us to.</p>
      </Part>

      <Part title="How long we keep it">
        <p>
          As long as you have your account. What you delete is gone at once, and its file a few
          minutes later.
        </p>
        <p>
          If you delete your account in Settings, we wait 7 days in case you change your mind.
          Then everything goes. If an admin ever changed your plan, a note of that stays, with
          the number of your account but without your name. Files in your own GitHub or Google
          Drive stay where they are.
        </p>
        <p>
          Backups are copies of the whole database for emergencies. We delete them after 90 days
          at most, so something you deleted can still be in one for that long.
        </p>
      </Part>

      <Part title="Your rights">
        <p>
          In Settings you can download everything, correct your card and delete your account.
          For anything else, write to <Contact />. You can ask what we know about you, have it
          corrected or deleted, or object to how we use it.
        </p>
        <p>
          We use your account and your work because we can’t do what you signed up for without
          them. We keep the notes about visits and use because we have an interest in a service
          that is safe and that we can pay for. If you live in the EU or the UK and think that
          we got something wrong, you can also complain to your data protection authority.
        </p>
      </Part>
    </LegalPage>
  )
}
