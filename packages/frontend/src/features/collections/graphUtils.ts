import Graph from 'graphology';
import louvain from 'graphology-communities-louvain';
import type {
    CollectionGraph,
    GraphEdge,
    GraphEdgeType,
} from '@/api/collectionGraph';

/**
 * Pure, WebGL-free graph logic shared between the canvas and its tests.
 * Nothing here touches `sigma`, the DOM, or `getComputedStyle`, so it runs in
 * jsdom.
 */

export interface GraphColors {
    /** One color per Louvain community (cycled if there are more communities). */
    palette: string[];
    /** Isolated (degree 0) or embedding-less nodes. */
    grey: string;
    /** Every edge. */
    edge: string;
}

export type EdgeTypeToggles = Record<GraphEdgeType, boolean>;

// Distinct, colorblind-friendly-ish default palette used when the caller does
// not derive colors from the theme (e.g. in tests).
export const DEFAULT_PALETTE = [
    '#2563eb',
    '#16a34a',
    '#d97706',
    '#db2777',
    '#7c3aed',
    '#0891b2',
    '#dc2626',
    '#65a30d',
];
export const DEFAULT_GREY = '#9ca3af';
export const DEFAULT_EDGE = '#cbd5e1';

export const DEFAULT_COLORS: GraphColors = {
    palette: DEFAULT_PALETTE,
    grey: DEFAULT_GREY,
    edge: DEFAULT_EDGE,
};

const MIN_NODE_SIZE = 4;
const MAX_NODE_SIZE = 16;

/**
 * Undirected-style degree per node, counted from the payload edges (skipping
 * self-loops and edges whose endpoints are not in the node set).
 */
export function computeDegrees(payload: CollectionGraph): Map<string, number> {
    const degrees = new Map<string, number>();
    for (const node of payload.nodes) degrees.set(node.id, 0);
    for (const edge of payload.edges) {
        if (edge.source === edge.target) continue;
        if (!degrees.has(edge.source) || !degrees.has(edge.target)) continue;
        degrees.set(edge.source, (degrees.get(edge.source) ?? 0) + 1);
        degrees.set(edge.target, (degrees.get(edge.target) ?? 0) + 1);
    }
    return degrees;
}

/** Map a degree onto a clamped node size (∝ degree). */
export function scaleNodeSize(
    degree: number,
    minDeg: number,
    maxDeg: number,
    minSize: number = MIN_NODE_SIZE,
    maxSize: number = MAX_NODE_SIZE,
): number {
    if (maxDeg <= minDeg) return minSize;
    const clampedDeg = Math.min(Math.max(degree, minDeg), maxDeg);
    const t = (clampedDeg - minDeg) / (maxDeg - minDeg);
    const size = minSize + t * (maxSize - minSize);
    return Math.min(Math.max(size, minSize), maxSize);
}

/** Keep only edges whose type is currently enabled. */
export function filterEdges(
    edges: GraphEdge[],
    enabled: EdgeTypeToggles,
): GraphEdge[] {
    return edges.filter((e) => enabled[e.type]);
}

/**
 * Build a fully-styled `graphology.Graph` (positions, sizes, community colors,
 * sigma render types) from the payload. `cites` edges are directed (arrow),
 * `semantic`/`shared` are undirected (line). Guards duplicate/self edges and
 * missing endpoints. Seeds deterministic circular positions by node index —
 * ForceAtlas2 diverges to NaN if every node starts at the same coordinate.
 */
export function buildGraphologyGraph(
    payload: CollectionGraph,
    colors: GraphColors = DEFAULT_COLORS,
): Graph {
    const graph = new Graph({ multi: true, type: 'mixed' });

    const degrees = computeDegrees(payload);
    const degreeValues = [...degrees.values()];
    const minDeg = degreeValues.length ? Math.min(...degreeValues) : 0;
    const maxDeg = degreeValues.length ? Math.max(...degreeValues) : 0;

    const count = Math.max(1, payload.nodes.length);
    payload.nodes.forEach((node, i) => {
        if (graph.hasNode(node.id)) return;
        const angle = (2 * Math.PI * i) / count;
        const degree = degrees.get(node.id) ?? 0;
        graph.addNode(node.id, {
            label: node.title,
            x: Math.cos(angle),
            y: Math.sin(angle),
            size: scaleNodeSize(degree, minDeg, maxDeg),
            // Provisional; the community pass below repaints non-grey nodes.
            color: colors.grey,
            hasEmbedding: node.has_embedding,
            hasRefs: node.has_refs,
            year: node.year,
            tldr: node.tldr,
        });
    });

    const seen = new Set<string>();
    for (const edge of payload.edges) {
        const { source, target, type, weight } = edge;
        if (source === target) continue;
        if (!graph.hasNode(source) || !graph.hasNode(target)) continue;
        const directed = type === 'cites';
        const key = directed
            ? `${type}:${source}|${target}`
            : `${type}:${[source, target].sort().join('|')}`;
        if (seen.has(key)) continue;
        seen.add(key);
        const attrs = {
            edgeKind: type,
            weight,
            color: colors.edge,
            type: directed ? 'arrow' : 'line',
        };
        if (directed) graph.addDirectedEdge(source, target, attrs);
        else graph.addUndirectedEdge(source, target, attrs);
    }

    const communities = detectCommunities(graph, payload);
    applyCommunityColors(graph, degrees, communities, colors);

    return graph;
}

/**
 * Community detection for coloring. graphology-communities-louvain THROWS on a
 * true mixed graph, and the render graph mixes directed `cites` edges with
 * undirected semantic/shared ones — so cluster on a simple undirected
 * projection (citation direction is irrelevant to clustering). Without this the
 * common case (a collection with both citation and semantic edges) makes
 * louvain throw and every node collapses to a single color.
 */
function detectCommunities(
    graph: Graph,
    payload: CollectionGraph,
): Record<string, number> {
    const undirected = new Graph({ type: 'undirected', multi: false });
    graph.forEachNode((id) => undirected.addNode(id));
    for (const edge of payload.edges) {
        if (edge.source === edge.target) continue;
        if (
            !undirected.hasNode(edge.source) ||
            !undirected.hasNode(edge.target)
        ) {
            continue;
        }
        if (!undirected.hasEdge(edge.source, edge.target)) {
            undirected.addUndirectedEdge(edge.source, edge.target);
        }
    }
    if (undirected.size === 0) return {};
    try {
        return louvain(undirected);
    } catch {
        return {};
    }
}

/**
 * Repaint nodes: isolated (degree 0) or embedding-less nodes stay grey; every
 * other node takes its Louvain community's palette color, so nodes in the same
 * community share a color.
 */
function applyCommunityColors(
    graph: Graph,
    degrees: Map<string, number>,
    communities: Record<string, number>,
    colors: GraphColors,
): void {
    graph.forEachNode((id, attrs) => {
        const degree = degrees.get(id) ?? 0;
        const isGrey = degree === 0 || attrs.hasEmbedding === false;
        if (isGrey) {
            graph.setNodeAttribute(id, 'color', colors.grey);
            return;
        }
        const community = communities[id] ?? 0;
        graph.setNodeAttribute(
            id,
            'color',
            colors.palette[community % colors.palette.length],
        );
    });
}
