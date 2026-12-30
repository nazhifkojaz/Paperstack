import '@/reader/pdf/PaperView.css'
import type { Box } from 'api-client'
// The viewer looks for the library in a global variable that this sets, so this has
// to come first.
import 'pdfjs-dist/legacy/build/pdf.mjs'
import {
  EventBus,
  LinkTarget,
  PDFFindController,
  PDFLinkService,
  PDFViewer,
} from 'pdfjs-dist/legacy/web/pdf_viewer.mjs'
import { boxOnPage, turnBox } from '@/reader/pdf/boxes'
import type { Pdf } from '@/reader/pdf/openPdf'

/** A place in the paper. `y` is how far down the page it is, 0 is the top. */
export type Place = { page: number; y: number }

/** A page that was drawn, and an empty layer below its text to draw on. */
export type DrawnPage = { page: number; turned: number; layer: HTMLElement }

export type Zoom = 'auto' | 'page-width' | number

/** What is on the screen now. */
export type ViewState = {
  /** The page that is shown, or most of it. */
  page: number
  /** The place at the top of the screen. */
  top: Place
  scale: number
  drawn: ReadonlyMap<number, DrawnPage>
  matches: { current: number; total: number }
  /** Where someone was before following a link, until they are back on that page.
   *  `seen` is the page that was shown as the current one. */
  leftFrom: (Place & { seen: number }) | null
}

type PageView = {
  id: number
  div: HTMLElement
  viewport: { rotation: number; viewBox: number[] }
}

/** pdf.js's own way to follow a link gives the focus to the page it leads to, once
 *  that is drawn. That moves the paper again, and can be minutes later, while someone
 *  is typing a note. */
class Links extends PDFLinkService {
  follow: (target: string | unknown[]) => Promise<void> = () => Promise.resolve()

  override goToDestination(target: string | unknown[]) {
    return this.follow(target)
  }
}

const SMALLEST = 0.25
const LARGEST = 5
const ZOOM_STEP = 1.15

/** Shows a PDF with pdf.js's own viewer, which draws the pages near the screen,
 *  makes links work and finds text. This is everything the app knows about it. */
export class PaperView {
  readonly container: HTMLElement
  readonly pageCount: number
  readonly #viewer: PDFViewer
  readonly #bus = new EventBus()
  readonly #listening = new AbortController()
  readonly #layers = new Map<number, HTMLElement>()
  readonly #listeners = new Set<() => void>()
  #state: ViewState

  /** `container` has to be positioned, and have one empty element in it. */
  constructor(container: HTMLDivElement, pdf: Pdf, page: number) {
    this.container = container
    this.pageCount = pdf.pageCount
    this.#state = {
      page,
      top: { page, y: 0 },
      scale: 1,
      drawn: new Map(),
      matches: { current: 0, total: 0 },
      leftFrom: null,
    }
    const bus = this.#bus
    const links = new Links({
      eventBus: bus,
      externalLinkTarget: LinkTarget.BLANK,
      externalLinkRel: 'noopener noreferrer nofollow',
      ignoreDestinationZoom: true,
    })
    links.follow = async (target) => {
      const place = await pdf.placeOf(target)
      if (!place || this.#listening.signal.aborted) return
      this.leave()
      this.show(this.placeOf(place.page, { x: place.x, y: place.y, w: 0, h: 0 }))
      container.focus({ preventScroll: true })
    }
    const finder = new PDFFindController({ eventBus: bus, linkService: links })
    this.#viewer = new PDFViewer({
      container,
      eventBus: bus,
      linkService: links,
      findController: finder,
      annotationMode: 1, // show what is in the file, but don't let people fill in forms
      annotationEditorMode: -1, // or add things to it, which pdf.js can do too
      abortSignal: this.#listening.signal,
    } as ConstructorParameters<typeof PDFViewer>[0])
    links.setViewer(this.#viewer)

    bus.on('pagesinit', () => {
      this.#viewer.currentScaleValue = 'auto'
      this.show({ page })
    })
    bus.on('updateviewarea', () => {
      const page = this.#viewer.currentPageNumber
      const { leftFrom } = this.#state
      const isBack = page === leftFrom?.seen
      this.#set({ page, top: this.#readTop(), leftFrom: isBack ? null : leftFrom })
    })
    bus.on('scalechanging', ({ scale }: { scale: number }) => this.#set({ scale }))
    bus.on('pagerendered', ({ source }: { source: PageView }) => {
      const { id, div, viewport } = source
      const layer = this.#layerOf(id)
      // Inside, because pdf.js keeps this while it draws the page again in another
      // size, and takes away what it doesn't know next to it.
      div.querySelector('.canvasWrapper')?.append(layer)
      const turned = viewport.rotation
      if (this.#state.drawn.get(id)?.turned === turned) return
      this.#set({ drawn: new Map(this.#state.drawn).set(id, { page: id, turned, layer }) })
    })
    // A click on the text would give it the focus. Then the arrow keys draw a frame
    // around the page, and stop working when pdf.js takes that page away.
    bus.on('textlayerrendered', ({ source }: { source: PageView }) => {
      source.div.querySelector('.textLayer')?.removeAttribute('tabindex')
    })
    const found = ({ matchesCount: matches }: { matchesCount: ViewState['matches'] }) =>
      this.#set({ matches })
    bus.on('updatefindmatchescount', found)
    bus.on('updatefindcontrolstate', found)

    this.#viewer.setDocument(pdf.file)
    links.setDocument(pdf.file)
  }

  get state(): ViewState {
    return this.#state
  }

  readonly subscribe = (listener: () => void) => {
    this.#listeners.add(listener)
    return () => this.#listeners.delete(listener)
  }

  #set(change: Partial<ViewState>) {
    this.#state = { ...this.#state, ...change }
    this.#listeners.forEach((listener) => listener())
  }

  close() {
    this.#listening.abort()
    this.#viewer.setDocument(null)
    this.#viewer.cleanup()
  }

  #layerOf(page: number): HTMLElement {
    let layer = this.#layers.get(page)
    if (!layer) {
      layer = document.createElement('div')
      layer.className = 'marks'
      this.#layers.set(page, layer)
    }
    return layer
  }

  #page(number: number): PageView | undefined {
    return this.#viewer.getPageView(number - 1) as PageView | undefined
  }

  #readTop(): Place {
    const top = this.container.getBoundingClientRect().top
    for (let number = this.#viewer.currentPageNumber; number > 0; number--) {
      const rect = this.#page(number)?.div.getBoundingClientRect()
      if (!rect || (rect.top > top && number > 1)) continue
      return { page: number, y: Math.max(0, (top - rect.top) / rect.height) }
    }
    return { page: 1, y: 0 }
  }

  /** Remembers this place, before going to another one. */
  leave() {
    this.#set({ leftFrom: { ...this.#state.top, seen: this.#state.page } })
  }

  goBack() {
    const { leftFrom } = this.#state
    this.#set({ leftFrom: null })
    if (leftFrom) this.show(leftFrom)
  }

  /** Brings a page to the top of the screen, or a place on it to the middle. */
  show({ page, y }: { page: number; y?: number }, where: 'top' | 'middle' = 'top') {
    const div = this.#page(Math.min(Math.max(1, page), this.pageCount))?.div
    if (!div) return
    const { container } = this
    const { top, height } = div.getBoundingClientRect()
    const offset = where === 'middle' ? container.clientHeight / 3 : 0
    const distance = top - container.getBoundingClientRect().top + (y ?? 0) * height
    container.scrollTop += distance - offset
  }

  zoom(to: Zoom) {
    this.#viewer.currentScaleValue = String(
      typeof to === 'number' ? Math.min(LARGEST, Math.max(SMALLEST, to)) : to,
    )
  }

  zoomIn() {
    this.zoom(this.#viewer.currentScale * ZOOM_STEP)
  }

  zoomOut() {
    this.zoom(this.#viewer.currentScale / ZOOM_STEP)
  }

  /** The space for the pages changed. If they were made to fit, fit them again. */
  fitAgain() {
    const { currentScaleValue: value } = this.#viewer
    if (value === 'auto' || value === 'page-width') this.#viewer.currentScaleValue = value
    this.#viewer.update()
  }

  turn() {
    const { page } = this.#state
    this.#viewer.pagesRotation = (this.#viewer.pagesRotation + 90) % 360
    const drawn = [...this.#state.drawn].map(([number, page]) => {
      const turned = this.#page(number)?.viewport.rotation ?? page.turned
      return [number, { ...page, turned }] as const
    })
    this.#set({ drawn: new Map(drawn) })
    this.show({ page })
  }

  /** Marks every match and goes to the first one, or to the one after or before
   *  the match that is shown now. */
  find(words: string, step?: 'next' | 'previous') {
    this.#bus.dispatch('find', {
      source: this,
      type: step ? 'again' : '',
      query: words,
      caseSensitive: false,
      entireWord: false,
      highlightAll: true,
      findPrevious: step === 'previous',
      matchDiacritics: false,
    })
  }

  /** The page at a point on the screen, and where on it that is. */
  pointOn(x: number, y: number): { page: number; point: { x: number; y: number } } | null {
    for (const [number, layer] of this.#layers) {
      const rect = layer.getBoundingClientRect()
      if (x < rect.left || x > rect.right || y < rect.top || y > rect.bottom) continue
      const box = this.boxAt(number, { left: x, top: y, right: x, bottom: y })
      return { page: number, point: box }
    }
    return null
  }

  /** A rectangle on the screen, as a box on this page. */
  boxAt(page: number, rect: { left: number; top: number; right: number; bottom: number }): Box {
    const turned = this.#page(page)?.viewport.rotation ?? 0
    return boxOnPage(rect, this.#layerOf(page).getBoundingClientRect(), turned)
  }

  /** How far down its page a box is, as the page is shown now. */
  placeOf(page: number, box: Box): Place {
    return { page, y: turnBox(box, this.#page(page)?.viewport.rotation ?? 0).y }
  }

  /** The text on the pages that are drawn, to select from. */
  textLayers(): { page: number; element: HTMLElement }[] {
    return [...this.#layers].flatMap(([page, layer]) => {
      const element = layer.closest('.page')?.querySelector<HTMLElement>('.textLayer')
      return element ? [{ page, element }] : []
    })
  }
}
