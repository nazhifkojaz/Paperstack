import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@/test/test-utils'
import { AnnotationContextMenu } from './AnnotationContextMenu'
import { useAnnotationStore } from '@/stores/annotationStore'
import * as annotationsApi from '@/api/annotations'
import { createMockAnnotation } from '@/test/test-utils'

vi.mock('@/api/annotations', () => ({
  useUpdateAnnotation: vi.fn(() => ({ mutate: vi.fn() })),
  useDeleteAnnotation: vi.fn(() => ({ mutate: vi.fn() })),
}))

describe('AnnotationContextMenu', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useAnnotationStore.setState({ contextMenu: null, selectedAnnotationId: null })
  })

  it('renders menu items for a highlight annotation', () => {
    const annotation = createMockAnnotation({
      type: 'highlight',
      selected_text: 'test text',
    })

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={vi.fn()}
        onEditNote={vi.fn()}
      />
    )

    expect(screen.getByText(/note/i)).toBeInTheDocument()
    expect(screen.getByText(/color/i)).toBeInTheDocument()
    expect(screen.getByText(/copy/i)).toBeInTheDocument()
    expect(screen.getByText(/delete/i)).toBeInTheDocument()
  })

  it('does not show Copy Text for rect annotations', () => {
    const annotation = createMockAnnotation({ type: 'rect' })

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={vi.fn()}
        onEditNote={vi.fn()}
      />
    )

    expect(screen.queryByText(/copy/i)).not.toBeInTheDocument()
  })

  it('shows credits remaining when aiCreditsRemaining is a non-negative number', () => {
    const annotation = createMockAnnotation({
      type: 'highlight',
      selected_text: 'test text',
    })

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={vi.fn()}
        onEditNote={vi.fn()}
        onExplainThis={vi.fn()}
        aiCreditsRemaining={142.6}
      />
    )

    // Balances arrive fractional; nobody reads a budget to one decimal place.
    expect(screen.getByText(/143 credits remaining/i)).toBeInTheDocument()
  })

  it('keeps a decimal on the last credit rather than rounding to zero', () => {
    const annotation = createMockAnnotation({
      type: 'highlight',
      selected_text: 'test text',
    })

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={vi.fn()}
        onEditNote={vi.fn()}
        onExplainThis={vi.fn()}
        aiCreditsRemaining={0.4}
      />
    )

    // Rounding 0.4 to "0" would read as exhausted while a call is still
    // affordable.
    expect(screen.getByText(/0.4 credits remaining/i)).toBeInTheDocument()
  })

  it('hides quota hint when aiCreditsRemaining is null (before first call)', () => {
    const annotation = createMockAnnotation({
      type: 'highlight',
      selected_text: 'test text',
    })

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={vi.fn()}
        onEditNote={vi.fn()}
        onExplainThis={vi.fn()}
        aiCreditsRemaining={null}
      />
    )

    expect(screen.queryByText(/ai use/i)).not.toBeInTheDocument()
  })

  it('hides quota hint when aiCreditsRemaining is -1 (own-key user)', () => {
    const annotation = createMockAnnotation({
      type: 'highlight',
      selected_text: 'test text',
    })

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={vi.fn()}
        onEditNote={vi.fn()}
        onExplainThis={vi.fn()}
        aiCreditsRemaining={-1}
      />
    )

    expect(screen.queryByText(/ai use/i)).not.toBeInTheDocument()
  })

  it('hides quota hint when aiCreditsRemaining prop is omitted', () => {
    const annotation = createMockAnnotation({
      type: 'highlight',
      selected_text: 'test text',
    })

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={vi.fn()}
        onEditNote={vi.fn()}
        onExplainThis={vi.fn()}
      />
    )

    expect(screen.queryByText(/ai use/i)).not.toBeInTheDocument()
  })

  it('hides quota hint for non-highlight annotations even with aiCreditsRemaining', () => {
    const annotation = createMockAnnotation({ type: 'rect' })

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={vi.fn()}
        onEditNote={vi.fn()}
        onExplainThis={vi.fn()}
        aiCreditsRemaining={5}
      />
    )

    expect(screen.queryByText(/ai use/i)).not.toBeInTheDocument()
  })

  it('calls onParaphraseThis and closes when Paraphrase This is clicked', () => {
    const annotation = createMockAnnotation({
      type: 'highlight',
      selected_text: 'test text',
    })
    const onParaphraseThis = vi.fn()
    const onClose = vi.fn()

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={onClose}
        onEditNote={vi.fn()}
        onParaphraseThis={onParaphraseThis}
      />
    )

    fireEvent.click(screen.getByText(/paraphrase this/i))

    expect(onParaphraseThis).toHaveBeenCalledWith(annotation.id)
    expect(onClose).toHaveBeenCalled()
  })

  it('calls onAskInChat and closes when Ask in Chat is clicked', () => {
    const annotation = createMockAnnotation({
      type: 'highlight',
      selected_text: 'test text',
    })
    const onAskInChat = vi.fn()
    const onClose = vi.fn()

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={onClose}
        onEditNote={vi.fn()}
        onAskInChat={onAskInChat}
      />
    )

    fireEvent.click(screen.getByText(/ask in chat/i))

    expect(onAskInChat).toHaveBeenCalledWith(annotation.id)
    expect(onClose).toHaveBeenCalled()
  })

  it('shows disabled AI actions for highlight annotations without selected text', () => {
    const annotation = createMockAnnotation({
      type: 'highlight',
      selected_text: '',
    })
    const onExplainThis = vi.fn()
    const onParaphraseThis = vi.fn()
    const onAskInChat = vi.fn()

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={vi.fn()}
        onEditNote={vi.fn()}
        onExplainThis={onExplainThis}
        onParaphraseThis={onParaphraseThis}
        onAskInChat={onAskInChat}
      />
    )

    const explainButton = screen.getByRole('button', { name: /explain this/i })
    const paraphraseButton = screen.getByRole('button', { name: /paraphrase this/i })
    const askInChatButton = screen.getByRole('button', { name: /ask in chat/i })

    expect(explainButton).toBeDisabled()
    expect(paraphraseButton).toBeDisabled()
    expect(askInChatButton).toBeDisabled()

    fireEvent.click(askInChatButton)

    expect(onExplainThis).not.toHaveBeenCalled()
    expect(onParaphraseThis).not.toHaveBeenCalled()
    expect(onAskInChat).not.toHaveBeenCalled()
  })

  it('calls deleteAnnotation and onClose on Delete click', () => {
    const deleteMock = vi.fn()
    vi.mocked(annotationsApi.useDeleteAnnotation).mockReturnValue({
      mutate: deleteMock,
    } as any)

    const annotation = createMockAnnotation({ id: 'ann-1', set_id: 'set-1' })
    const onClose = vi.fn()

    render(
      <AnnotationContextMenu
        annotation={annotation}
        position={{ x: 100, y: 200 }}
        onClose={onClose}
        onEditNote={vi.fn()}
      />
    )

    fireEvent.click(screen.getByText(/delete/i))

    expect(deleteMock).toHaveBeenCalledWith({ id: 'ann-1', setId: 'set-1' })
    expect(onClose).toHaveBeenCalled()
  })
})
