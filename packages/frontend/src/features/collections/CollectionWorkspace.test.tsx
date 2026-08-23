import { render, screen } from '@testing-library/react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { CollectionWorkspace } from './CollectionWorkspace';
import { useCollectionOverview, useCollections, useExportCollection } from '@/api/collections';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/api/collections');
vi.mock('@/api/collectionInsights', () => ({
  useCollectionDuplicates: vi.fn(() => ({ data: { pairs: [] } })),
  useCollectionInsight: vi.fn(() => ({ data: null })),
  useGenerateInsight: vi.fn(() => ({ mutate: vi.fn(), isPending: false })),
}));
vi.mock('@/api/collectionGraph', () => ({
  useCollectionGraph: vi.fn(() => ({ data: null })),
  useBuildCollectionGraph: vi.fn(() => ({ mutate: vi.fn(), isPending: false })),
}));
// The browser and the add dialog are the library's concern and carry their own
// suites; here they only need to prove the workspace wires them up.
vi.mock('@/features/library/DocumentBrowser', () => ({
  DocumentBrowser: ({ collectionId }: { collectionId: string | null }) => (
    <div data-testid="document-browser">{collectionId}</div>
  ),
}));
vi.mock('@/features/library/AddPdfModal', () => ({
  AddPdfModal: ({ defaultCollectionIds }: { defaultCollectionIds?: string[] }) => (
    <div data-testid="add-pdf-modal">{(defaultCollectionIds ?? []).join(',')}</div>
  ),
}));

describe('CollectionWorkspace', () => {
  const mockUseCollectionOverview = vi.mocked(useCollectionOverview);
  const mockUseCollections = vi.mocked(useCollections);
  const mockUseExportCollection = vi.mocked(useExportCollection);

  const OVERVIEW = {
    paper_count: 5,
    indexed_count: 3,
    year_distribution: { '2024': 3, '2023': 2 },
    top_authors: [{ name: 'John Doe', count: 4 }],
    recent_papers: [{ id: 'p1', title: 'Recent Paper', filename: 'r.pdf' }],
    papers: [],
  };

  const namedCollection = [
    { id: 'col1', name: 'My Collection', user_id: 'u1', parent_id: null, position: 0, created_at: '' },
  ];

  beforeEach(() => {
    vi.clearAllMocks();
    mockUseCollections.mockReturnValue({ data: [] } as unknown as ReturnType<typeof useCollections>);
    mockUseExportCollection.mockReturnValue({
      mutate: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof useExportCollection>);
  });

  function mockOverview(overrides: Partial<{ data: unknown; isLoading: boolean; isError: boolean }>) {
    mockUseCollectionOverview.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: false,
      ...overrides,
    } as unknown as ReturnType<typeof useCollectionOverview>);
  }

  function renderWithRoute(collectionId: string, search = '') {
    window.history.pushState({}, '', `/library/collection/${collectionId}${search}`);
    return render(
      <BrowserRouter>
        <Routes>
          <Route
            path="/library/collection/:collectionId"
            element={<CollectionWorkspace />}
          />
        </Routes>
      </BrowserRouter>,
    );
  }

  it('shows every lens as a tab', () => {
    mockOverview({ isLoading: true });

    renderWithRoute('col1');

    for (const name of ['Papers', 'Overview', 'Compare', 'Timeline', 'Graph', 'Insights', 'Discover']) {
      expect(screen.getByRole('tab', { name })).toBeInTheDocument();
    }
  });

  it('opens on the Papers tab and scopes the browser to the collection', () => {
    mockOverview({ isLoading: true });

    renderWithRoute('col1');

    expect(screen.getByRole('tab', { name: 'Papers' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('document-browser')).toHaveTextContent('col1');
  });

  it('opens the tab named by the ?tab= search param (deep link)', () => {
    mockOverview({ isLoading: true });

    renderWithRoute('col1', '?tab=insights');

    expect(screen.getByRole('tab', { name: 'Insights' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: 'Papers' })).toHaveAttribute('aria-selected', 'false');
  });

  it('keeps the papers browsable when the overview request fails', () => {
    mockOverview({ isError: true });

    renderWithRoute('col1');

    expect(screen.getByTestId('document-browser')).toBeInTheDocument();
    expect(screen.queryByText(/Failed to load/i)).not.toBeInTheDocument();
  });

  it('reports the failure on the tabs that need the overview', () => {
    mockOverview({ isError: true });

    renderWithRoute('col1', '?tab=overview');

    expect(screen.getByText(/Failed to load/i)).toBeInTheDocument();
  });

  it('displays collection name and header stats', () => {
    mockUseCollections.mockReturnValue({
      data: namedCollection,
    } as unknown as ReturnType<typeof useCollections>);
    mockOverview({ data: OVERVIEW });

    renderWithRoute('col1');

    expect(screen.getByRole('heading', { name: 'My Collection' })).toBeInTheDocument();
    expect(screen.getByText(/5 papers/)).toBeInTheDocument();
    expect(screen.getByText(/3 indexed/)).toBeInTheDocument();
  });

  it('displays overview stats on the Overview tab', () => {
    mockUseCollections.mockReturnValue({
      data: namedCollection,
    } as unknown as ReturnType<typeof useCollections>);
    mockOverview({ data: OVERVIEW });

    renderWithRoute('col1', '?tab=overview');

    expect(screen.getByText('5')).toBeInTheDocument();
    expect(screen.getByText('Indexed')).toBeInTheDocument();
    expect(screen.getByText('John Doe')).toBeInTheDocument();
    expect(screen.getByText('Recent Paper')).toBeInTheDocument();
  });

  it('seeds the add dialog with the collection being viewed', () => {
    mockOverview({ isLoading: true });

    renderWithRoute('col1');

    expect(screen.getByTestId('add-pdf-modal')).toHaveTextContent('col1');
  });

  it('shows a skeleton instead of stats while the overview loads', () => {
    mockOverview({ isLoading: true });

    renderWithRoute('col1', '?tab=overview');

    expect(screen.queryByText('Indexed')).not.toBeInTheDocument();
  });
});
