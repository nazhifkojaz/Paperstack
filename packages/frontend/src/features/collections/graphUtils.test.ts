import { describe, it, expect } from 'vitest';
import type { CollectionGraph, GraphEdge } from '@/api/collectionGraph';
import {
    buildGraphologyGraph,
    computeDegrees,
    scaleNodeSize,
    filterEdges,
    GraphColors,
} from './graphUtils';

const TEST_COLORS: GraphColors = {
    palette: ['#111111', '#222222', '#333333', '#444444'],
    grey: '#999999',
    edge: '#cccccc',
};

function makePayload(overrides: Partial<CollectionGraph> = {}): CollectionGraph {
    // p1/p2/p3 = a semantic triangle (a community); p1->p2 also a citation.
    // p4 = isolated (degree 0). p5 = connected but embedding-less.
    return {
        nodes: [
            { id: 'p1', title: 'Paper 1', year: 2020, tldr: 'a', has_embedding: true, has_refs: true },
            { id: 'p2', title: 'Paper 2', year: 2021, tldr: 'b', has_embedding: true, has_refs: true },
            { id: 'p3', title: 'Paper 3', year: 2022, tldr: 'c', has_embedding: true, has_refs: false },
            { id: 'p4', title: 'Paper 4', year: null, tldr: null, has_embedding: true, has_refs: false },
            { id: 'p5', title: 'Paper 5', year: 2019, tldr: null, has_embedding: false, has_refs: false },
        ],
        edges: [
            { source: 'p1', target: 'p2', type: 'semantic', weight: 0.9 },
            { source: 'p2', target: 'p3', type: 'semantic', weight: 0.8 },
            { source: 'p1', target: 'p3', type: 'semantic', weight: 0.85 },
            { source: 'p1', target: 'p5', type: 'semantic', weight: 0.5 },
            { source: 'p1', target: 'p2', type: 'cites', weight: 1 },
        ],
        paper_count: 5,
        total_members: 5,
        truncated: false,
        no_embedding_count: 1,
        no_refs_count: 3,
        ...overrides,
    };
}

describe('computeDegrees', () => {
    it('counts each edge endpoint, skipping self/dangling edges', () => {
        const degrees = computeDegrees(makePayload());
        expect(degrees.get('p1')).toBe(4);
        expect(degrees.get('p2')).toBe(3);
        expect(degrees.get('p3')).toBe(2);
        expect(degrees.get('p4')).toBe(0);
        expect(degrees.get('p5')).toBe(1);
    });

    it('ignores self-loops and edges to unknown nodes', () => {
        const payload = makePayload({
            edges: [
                { source: 'p1', target: 'p1', type: 'semantic', weight: 1 },
                { source: 'p1', target: 'ghost', type: 'semantic', weight: 1 },
                { source: 'p1', target: 'p2', type: 'semantic', weight: 1 },
            ],
        });
        const degrees = computeDegrees(payload);
        expect(degrees.get('p1')).toBe(1);
        expect(degrees.get('p2')).toBe(1);
    });
});

describe('scaleNodeSize', () => {
    it('maps min degree to min size and max degree to max size', () => {
        expect(scaleNodeSize(0, 0, 4)).toBe(4);
        expect(scaleNodeSize(4, 0, 4)).toBe(16);
    });

    it('interpolates linearly for intermediate degrees', () => {
        expect(scaleNodeSize(2, 0, 4)).toBe(10);
    });

    it('clamps degrees outside the range', () => {
        expect(scaleNodeSize(10, 0, 4)).toBe(16);
        expect(scaleNodeSize(-5, 0, 4)).toBe(4);
    });

    it('returns min size when all degrees are equal', () => {
        expect(scaleNodeSize(3, 3, 3)).toBe(4);
    });
});

describe('filterEdges', () => {
    const edges: GraphEdge[] = [
        { source: 'a', target: 'b', type: 'semantic', weight: 1 },
        { source: 'a', target: 'c', type: 'cites', weight: 1 },
        { source: 'b', target: 'c', type: 'shared', weight: 1 },
    ];

    it('keeps only enabled edge types', () => {
        const result = filterEdges(edges, {
            semantic: true,
            cites: false,
            shared: false,
        });
        expect(result).toHaveLength(1);
        expect(result[0].type).toBe('semantic');
    });

    it('returns all edges when everything is enabled', () => {
        expect(
            filterEdges(edges, { semantic: true, cites: true, shared: true }),
        ).toHaveLength(3);
    });

    it('returns nothing when all types disabled', () => {
        expect(
            filterEdges(edges, {
                semantic: false,
                cites: false,
                shared: false,
            }),
        ).toHaveLength(0);
    });
});

describe('buildGraphologyGraph', () => {
    it('adds every node and edge', () => {
        const graph = buildGraphologyGraph(makePayload(), TEST_COLORS);
        expect(graph.order).toBe(5);
        expect(graph.size).toBe(5);
    });

    it('is a mixed multi graph', () => {
        const graph = buildGraphologyGraph(makePayload(), TEST_COLORS);
        expect(graph.type).toBe('mixed');
        expect(graph.multi).toBe(true);
    });

    it('renders cites edges directed with arrow type, others as lines', () => {
        const graph = buildGraphologyGraph(makePayload(), TEST_COLORS);
        expect(graph.hasDirectedEdge('p1', 'p2')).toBe(true);
        let sawCitesArrow = false;
        graph.forEachEdge((_edge, attrs) => {
            if (attrs.edgeKind === 'cites') {
                expect(attrs.type).toBe('arrow');
                sawCitesArrow = true;
            } else {
                expect(attrs.type).toBe('line');
            }
        });
        expect(sawCitesArrow).toBe(true);
    });

    it('seeds distinct circular positions so ForceAtlas2 does not diverge', () => {
        const graph = buildGraphologyGraph(makePayload(), TEST_COLORS);
        const positions = graph.mapNodes((_id, attrs) => `${attrs.x},${attrs.y}`);
        expect(new Set(positions).size).toBe(positions.length);
        graph.forEachNode((_id, attrs) => {
            expect(Number.isFinite(attrs.x)).toBe(true);
            expect(Number.isFinite(attrs.y)).toBe(true);
        });
    });

    it('sizes nodes proportionally to degree', () => {
        const graph = buildGraphologyGraph(makePayload(), TEST_COLORS);
        // p1 (degree 4) is the hub -> largest; p4 (degree 0) -> smallest.
        expect(graph.getNodeAttribute('p1', 'size')).toBeGreaterThan(
            graph.getNodeAttribute('p3', 'size'),
        );
        expect(graph.getNodeAttribute('p4', 'size')).toBe(4);
    });

    it('greys out isolated and embedding-less nodes', () => {
        const graph = buildGraphologyGraph(makePayload(), TEST_COLORS);
        // p4 is isolated, p5 has no embedding.
        expect(graph.getNodeAttribute('p4', 'color')).toBe(TEST_COLORS.grey);
        expect(graph.getNodeAttribute('p5', 'color')).toBe(TEST_COLORS.grey);
    });

    it('gives distinct communities distinct colors on a mixed graph', () => {
        // Two disconnected triangles; cluster A also carries a directed `cites`
        // edge, so the whole graph is MIXED. Louvain rejects true mixed graphs,
        // so this only works because detection runs on an undirected
        // projection. Under the old code louvain threw and every node collapsed
        // to palette[0] — this test would then fail on `cA !== cB`.
        const triangle = (p: string): GraphEdge[] => [
            { source: `${p}1`, target: `${p}2`, type: 'semantic', weight: 0.9 },
            { source: `${p}2`, target: `${p}3`, type: 'semantic', weight: 0.9 },
            { source: `${p}1`, target: `${p}3`, type: 'semantic', weight: 0.9 },
        ];
        const node = (id: string): CollectionGraph['nodes'][number] => ({
            id,
            title: id,
            year: 2020,
            tldr: null,
            has_embedding: true,
            has_refs: true,
        });
        const payload = makePayload({
            nodes: ['a1', 'a2', 'a3', 'b1', 'b2', 'b3'].map(node),
            edges: [
                ...triangle('a'),
                { source: 'a1', target: 'a2', type: 'cites', weight: 1 },
                ...triangle('b'),
            ],
        });
        const graph = buildGraphologyGraph(payload, TEST_COLORS);
        const cA = graph.getNodeAttribute('a1', 'color');
        const cB = graph.getNodeAttribute('b1', 'color');
        // Within each cluster: one shared community color.
        expect(graph.getNodeAttribute('a2', 'color')).toBe(cA);
        expect(graph.getNodeAttribute('a3', 'color')).toBe(cA);
        expect(graph.getNodeAttribute('b2', 'color')).toBe(cB);
        expect(graph.getNodeAttribute('b3', 'color')).toBe(cB);
        // Distinct clusters -> distinct palette colors (the real regression guard).
        expect(cA).not.toBe(cB);
        expect(cA).not.toBe(TEST_COLORS.grey);
        expect(cB).not.toBe(TEST_COLORS.grey);
        expect(TEST_COLORS.palette).toContain(cA);
        expect(TEST_COLORS.palette).toContain(cB);
    });

    it('guards against duplicate and dangling edges without throwing', () => {
        const payload = makePayload({
            edges: [
                { source: 'p1', target: 'p2', type: 'semantic', weight: 1 },
                // duplicate of the above (order-independent for undirected)
                { source: 'p2', target: 'p1', type: 'semantic', weight: 1 },
                // dangling endpoint
                { source: 'p1', target: 'ghost', type: 'semantic', weight: 1 },
                // self loop
                { source: 'p3', target: 'p3', type: 'semantic', weight: 1 },
            ],
        });
        const graph = buildGraphologyGraph(payload, TEST_COLORS);
        expect(graph.size).toBe(1);
    });

    it('colors everything grey when there are no edges', () => {
        const payload = makePayload({ edges: [] });
        const graph = buildGraphologyGraph(payload, TEST_COLORS);
        graph.forEachNode((_id, attrs) => {
            expect(attrs.color).toBe(TEST_COLORS.grey);
        });
    });
});
