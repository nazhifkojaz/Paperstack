import type { PassageQuestion } from 'api-client'
import type { Question } from '@/chat/Chat'
import { type Quote, shortened, withQuote } from '@/chat/quote'

export type Task = PassageQuestion['task']

/** The ways to paraphrase. */
export const LEVELS: [task: Task, name: string][] = [
  ['same', 'Same level'],
  ['simpler', 'Simpler'],
  ['plain', 'Plain words'],
]

/** Said like the server says it, which is what the chat shows from then on. */
const QUESTIONS: Record<Task, string> = {
  explain: 'Explain this',
  same: 'Paraphrase this',
  simpler: 'Paraphrase this in simpler words',
  plain: 'Paraphrase this in plain language',
}

const LONGEST = 4000

/** A passage in the paper. With a highlight, the answer is kept there as well. */
export type Passage = Quote & { highlight?: string | undefined }

export function questionAbout({ highlight, ...quote }: Passage, task: Task): Question {
  const passage = { text: shortened(quote.text.trim(), LONGEST), page: quote.page }
  return {
    content: withQuote(QUESTIONS[task], passage, LONGEST),
    passage: { task, ...passage, ...(highlight && { highlight_id: highlight }) },
  }
}
