/** A passage of the paper that a question is about. */
export type Quote = { text: string; page: number }

/** What a question can be long at most, as the server has it. */
const LONGEST = 4000
const LONGEST_QUOTE = 2500
export const LONGEST_QUESTION = LONGEST - LONGEST_QUOTE - 50

/** A question with its quote, as it is kept in the chat. The question comes first,
 *  because the chat is named after how it starts. */
export function withQuote(
  question: string,
  quote: Quote | null,
  longest = LONGEST_QUOTE,
): string {
  if (!quote) return question
  const text = shortened(quote.text.replace(/\s+/g, ' ').trim(), longest)
  return `${question}\n\n> ${text} (p. ${quote.page})`
}

/** The other way round. */
export function splitQuote(content: string): { question: string; quote: string | null } {
  const [, question, quote] = /^([^]*?)\n+>\s?([^]+)$/.exec(content) ?? []
  if (!question || !quote) return { question: content, quote: null }
  return { question, quote: quote.replace(/\n>\s?/g, '\n') }
}

export function shortened(text: string, length: number): string {
  return text.length > length ? `${text.slice(0, length - 1)}…` : text
}
