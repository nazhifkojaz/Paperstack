import type { Box } from 'api-client'
import {
  getDocument,
  GlobalWorkerOptions,
  type PDFDocumentProxy,
} from 'pdfjs-dist/legacy/build/pdf.mjs'
import workerAddress from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?worker&url'
import { boxesOfText, type PageSize } from '@/reader/pdf/boxes'
import { type PageText, readPageText, type TextItem } from '@/reader/pdf/pageText'

GlobalWorkerOptions.workerSrc = workerAddress

class DataFiles {
  async fetch({ filename }: { filename: string }) {
    const { readDataFile } = await import('@/reader/pdf/dataFiles')
    return readDataFile(filename)
  }
}

type OutlineItem = Pick<
  Awaited<ReturnType<PDFDocumentProxy['getOutline']>>[number],
  'title' | 'dest'
> & { items: OutlineItem[] }

/** A heading in the paper, and how far down its page it is (0 is the top). */
export type Heading = { title: string; level: number; page: number; y: number }

/** A PDF that is open, and what is written in it. */
export class Pdf {
  readonly file: PDFDocumentProxy
  readonly #pages = new Map<number, Promise<{ text: PageText; size: PageSize }>>()

  constructor(file: PDFDocumentProxy) {
    this.file = file
  }

  get pageCount(): number {
    return this.file.numPages
  }

  /** The text of a page. The first page is 1. */
  async textOf(page: number): Promise<PageText> {
    return (await this.#read(page)).text
  }

  async boxesOf(page: number, start: number, end: number): Promise<Box[]> {
    const { text, size } = await this.#read(page)
    return boxesOfText(text, start, end, size).flatMap(onPage)
  }

  #read(number: number) {
    let page = this.#pages.get(number)
    if (!page) {
      page = this.#readPage(number)
      this.#pages.set(number, page)
    }
    return page
  }

  async #readPage(number: number) {
    const page = await this.file.getPage(number)
    const content = await page.getTextContent({
      includeMarkedContent: true,
      disableNormalization: true,
    })
    const [left = 0, bottom = 0, right = 0, top = 0] = page.view
    const items = content.items.flatMap((item): TextItem[] => {
      if (!('str' in item) || !item.str) return []
      const [a = 0, b = 0, c = 0, d = 0, x = 0, y = 0] = item.transform as number[]
      // Some pages don't start at zero.
      return [{ ...item, transform: [a, b, c, d, x - left, y - bottom] }]
    })
    return { text: readPageText(items), size: { width: right - left, height: top - bottom } }
  }

  /** The outline that is saved in the file. Many papers have none. */
  async outline(): Promise<Heading[]> {
    const headings: Heading[] = []
    const add = async (items: OutlineItem[] | null, level: number) => {
      for (const { title, dest, items: inner } of items ?? []) {
        const place = await this.#placeOf(dest)
        if (place && title.trim()) headings.push({ title: title.trim(), level, ...place })
        await add(inner, level + 1)
      }
    }
    await add(await this.file.getOutline(), 1)
    return headings
  }

  async #placeOf(dest: string | unknown[] | null) {
    const target = typeof dest === 'string' ? await this.file.getDestination(dest) : dest
    if (!target) return null
    const [ref, kind, ...rest] = target as [
      unknown,
      { name?: string } | undefined,
      ...unknown[],
    ]
    let index: number
    try {
      index =
        typeof ref === 'number'
          ? ref
          : await this.file.getPageIndex(ref as Parameters<typeof this.file.getPageIndex>[0])
    } catch {
      return null // it points at a page that isn't there
    }
    if (index < 0 || index >= this.pageCount) return null
    const [, bottom = 0, , top = 0] = (await this.file.getPage(index + 1)).view
    const height = kind?.name === 'XYZ' ? rest[1] : kind?.name === 'FitH' ? rest[0] : null
    const y = typeof height === 'number' ? (top - height) / (top - bottom) : 0
    return { page: index + 1, y: Math.min(1, Math.max(0, y)) }
  }
}

/** What sticks out of the page is cut off, and specks are left out. */
function onPage({ x, y, w, h }: Box): Box[] {
  const left = Math.max(0, x)
  const top = Math.max(0, y)
  const box = { x: left, y: top, w: Math.min(1, x + w) - left, h: Math.min(1, y + h) - top }
  return box.w > SPECK && box.h > SPECK ? [box] : []
}
const SPECK = 0.001

export type Opening = { pdf: Promise<Pdf>; close: () => void }

export function openPdf(address: string, onProgress: (share: number | null) => void): Opening {
  const task = getDocument({
    url: address,
    BinaryDataFactory: DataFiles,
    cMapPacked: true,
    enableXfa: false,
  })
  task.onProgress = ({ loaded, total }: { loaded: number; total?: number }) => {
    onProgress(total ? Math.min(1, loaded / total) : null)
  }
  return {
    pdf: task.promise.then((file) => new Pdf(file)),
    close: () => void task.destroy(),
  }
}

/** Why a PDF didn't open, for the user. */
export function openingProblem(error: unknown): string {
  const { name, status } = error as { name?: string; status?: number }
  if (name === 'PasswordException') return 'This PDF is locked with a password.'
  if (name === 'InvalidPDFException') return 'This file is damaged, so it can’t be shown.'
  if (status === 401) return 'Your session has ended. Sign in again.'
  if (status === 404 || status === 400) return 'The file of this paper is missing.'
  if (status === undefined) return 'This PDF can’t be shown.'
  return 'The file couldn’t be loaded. Check your connection and try again.'
}
