import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@/test/test-utils';
import { ApiError } from '@/api/client';
import GraphTab from './GraphTab';
import type { CollectionGraph } from '@/api/collectionGraph';

vi.mock('@/api/collectionGraph', () => ({
    useCollectionGraph: vi.fn(),
    useBuildCollectionGraph: vi.fn(),
}));

vi.mock('./CollectionGraphCanvas', () => ({
    default: () => <div data-testid="graph-canvas" />,
}));

const { useCollectionGraph, useBuildCollectionGraph } = await import(
    '@/api/collectionGraph'
);

const mockUseGraph = vi.mocked(useCollectionGraph);
const mockUseBuild = vi.mocked(useBuildCollectionGraph);

const samplePayload: CollectionGraph = {
    nodes: [
        {
            id: 'p1',
            title: 'Paper 1',
            year: 2020,
            tldr: 'a',
            has_embedding: true,
            has_refs: true,
        },
    ],
    edges: [],
    paper_count: 150,
    total_members: 300,
    truncated: true,
    no_embedding_count: 2,
    no_refs_count: 4,
};

function setGraph(data: unknown, isLoading = false) {
    mockUseGraph.mockReturnValue({
        data,
        isLoading,
    } as unknown as ReturnType<typeof useCollectionGraph>);
}

describe('GraphTab', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mockUseBuild.mockReturnValue({
            mutate: vi.fn(),
            isPending: false,
            isError: false,
            error: null,
        } as unknown as ReturnType<typeof useBuildCollectionGraph>);
    });

    it('shows a skeleton while loading', () => {
        setGraph(undefined, true);
        const { container } = render(<GraphTab collectionId="col-1" />, {
            router: true,
        });
        expect(container.querySelector('.animate-pulse')).not.toBeNull();
    });

    it('shows the empty state with a Build graph button', () => {
        setGraph(null);
        render(<GraphTab collectionId="col-1" />, { router: true });
        expect(screen.getByText('Build graph')).toBeInTheDocument();
    });

    it('renders the generating state with the paper count', () => {
        setGraph({
            collection_id: 'col-1',
            kind: 'graph',
            status: 'generating',
            progress_pct: 40,
            is_stale: false,
            payload: { paper_count: 7 },
            error_message: null,
            model: null,
            generated_at: null,
        });
        render(<GraphTab collectionId="col-1" />, { router: true });
        expect(screen.getByText(/Mapping 7 papers/i)).toBeInTheDocument();
    });

    it('renders the failed state with an error and Retry', () => {
        setGraph({
            collection_id: 'col-1',
            kind: 'graph',
            status: 'failed',
            progress_pct: 100,
            is_stale: false,
            payload: null,
            error_message: 'Something broke',
            model: null,
            generated_at: null,
        });
        render(<GraphTab collectionId="col-1" />, { router: true });
        expect(screen.getByText('Something broke')).toBeInTheDocument();
        expect(screen.getByText('Retry')).toBeInTheDocument();
    });

    it('renders the canvas, caption and header when complete', () => {
        setGraph({
            collection_id: 'col-1',
            kind: 'graph',
            status: 'complete',
            progress_pct: 100,
            is_stale: false,
            payload: samplePayload,
            error_message: null,
            model: null,
            generated_at: '2026-07-21T10:00:00Z',
        });
        render(<GraphTab collectionId="col-1" />, { router: true });
        expect(screen.getByTestId('graph-canvas')).toBeInTheDocument();
        expect(screen.getByText('Rebuild')).toBeInTheDocument();
        expect(
            screen.getByText(/Showing 150 of 300 most-recent papers/i),
        ).toBeInTheDocument();
        expect(
            screen.getByText(/2 papers lack summaries/i),
        ).toBeInTheDocument();
    });

    it('shows the stale badge when the graph is outdated', () => {
        setGraph({
            collection_id: 'col-1',
            kind: 'graph',
            status: 'complete',
            progress_pct: 100,
            is_stale: true,
            payload: samplePayload,
            error_message: null,
            model: null,
            generated_at: '2026-07-21T10:00:00Z',
        });
        render(<GraphTab collectionId="col-1" />, { router: true });
        expect(screen.getByText(/Outdated/i)).toBeInTheDocument();
    });

    it('calls build mutate on Build graph click', async () => {
        const mutateMock = vi.fn();
        mockUseBuild.mockReturnValue({
            mutate: mutateMock,
            isPending: false,
            isError: false,
            error: null,
        } as unknown as ReturnType<typeof useBuildCollectionGraph>);
        setGraph(null);

        render(<GraphTab collectionId="col-1" />, { router: true });
        fireEvent.click(screen.getByText('Build graph'));

        await waitFor(() => {
            expect(mutateMock).toHaveBeenCalledWith('col-1');
        });
    });

    it('shows a friendly message on a fewer-than-two (400) build error', () => {
        mockUseBuild.mockReturnValue({
            mutate: vi.fn(),
            isPending: false,
            isError: true,
            error: new ApiError(400, 'too_few_members', 'Need 2+ members'),
        } as unknown as ReturnType<typeof useBuildCollectionGraph>);
        setGraph(null);

        render(<GraphTab collectionId="col-1" />, { router: true });
        expect(
            screen.getByText(/Add at least 2 papers/i),
        ).toBeInTheDocument();
    });
});
