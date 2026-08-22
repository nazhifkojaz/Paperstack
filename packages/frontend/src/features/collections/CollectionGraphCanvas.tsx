import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import Sigma from 'sigma';
import forceAtlas2 from 'graphology-layout-forceatlas2';
import { ExternalLink } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
    Sheet,
    SheetContent,
    SheetHeader,
    SheetTitle,
} from '@/components/ui/sheet';
import type {
    CollectionGraph,
    GraphEdgeType,
    GraphNode,
} from '@/api/collectionGraph';
import {
    buildGraphologyGraph,
    filterEdges,
    DEFAULT_COLORS,
    EdgeTypeToggles,
    GraphColors,
} from './graphUtils';

interface ThemeColors extends GraphColors {
    foreground: string;
}

/**
 * Read shadcn theme colors at mount so the canvas follows the theme (the vars
 * are HSL triples like "240 10% 3.9%", composed here into `hsl(...)`). The
 * community palette stays a fixed, visually distinct set — the shadcn theme is
 * near-monochrome, so deriving distinguishable cluster colors from it isn't
 * possible.
 */
function readThemeColors(): ThemeColors {
    const styles = getComputedStyle(document.documentElement);
    const hsl = (name: string, fallback: string): string => {
        const raw = styles.getPropertyValue(name).trim();
        return raw ? `hsl(${raw})` : fallback;
    };
    return {
        palette: DEFAULT_COLORS.palette,
        grey: hsl('--muted-foreground', DEFAULT_COLORS.grey),
        edge: hsl('--border', DEFAULT_COLORS.edge),
        foreground: hsl('--foreground', '#0a0a0a'),
    };
}

const EDGE_TYPE_META: { key: GraphEdgeType; label: string }[] = [
    { key: 'semantic', label: 'Semantic' },
    { key: 'cites', label: 'Cites' },
    { key: 'shared', label: 'Shared refs' },
];

export default function CollectionGraphCanvas({
    payload,
}: {
    payload: CollectionGraph;
}) {
    const containerRef = useRef<HTMLDivElement | null>(null);
    const sigmaRef = useRef<Sigma | null>(null);
    const [enabled, setEnabled] = useState<EdgeTypeToggles>({
        semantic: true,
        cites: true,
        shared: true,
    });
    const enabledRef = useRef(enabled);
    const [selected, setSelected] = useState<GraphNode | null>(null);
    const [webglError, setWebglError] = useState(false);

    const nodeMap = useMemo(() => {
        const map = new Map<string, GraphNode>();
        for (const node of payload.nodes) map.set(node.id, node);
        return map;
    }, [payload.nodes]);

    // Keep the reducer's view of the toggles current without re-creating sigma.
    useEffect(() => {
        enabledRef.current = enabled;
    }, [enabled]);

    useEffect(() => {
        const container = containerRef.current;
        if (!container) return;

        const colors = readThemeColors();
        const graph = buildGraphologyGraph(payload, colors);
        forceAtlas2.assign(graph, {
            iterations: 300,
            settings: forceAtlas2.inferSettings(graph),
        });

        let renderer: Sigma;
        try {
            renderer = new Sigma(graph, container, {
                allowInvalidContainer: true,
                labelColor: { color: colors.foreground },
                edgeReducer: (edge, data) => {
                    const kind = graph.getEdgeAttribute(
                        edge,
                        'edgeKind',
                    ) as GraphEdgeType;
                    if (!enabledRef.current[kind]) {
                        return { ...data, hidden: true };
                    }
                    return data;
                },
            });
        } catch {
            // Defer so we don't setState synchronously inside the effect body.
            queueMicrotask(() => setWebglError(true));
            return;
        }

        sigmaRef.current = renderer;
        renderer.on('clickNode', ({ node }) => {
            setSelected(nodeMap.get(node) ?? null);
        });
        renderer.on('enterNode', () => {
            container.style.cursor = 'pointer';
        });
        renderer.on('leaveNode', () => {
            container.style.cursor = 'default';
        });

        return () => {
            renderer.kill();
            sigmaRef.current = null;
        };
    }, [payload, nodeMap]);

    // Re-run the edge reducer when the toggles change.
    useEffect(() => {
        sigmaRef.current?.refresh();
    }, [enabled]);

    const neighbors = useMemo(() => {
        if (!selected) return [];
        const visible = filterEdges(payload.edges, enabled);
        const ids = new Set<string>();
        for (const edge of visible) {
            if (edge.source === selected.id && edge.target !== selected.id) {
                ids.add(edge.target);
            } else if (
                edge.target === selected.id &&
                edge.source !== selected.id
            ) {
                ids.add(edge.source);
            }
        }
        return [...ids]
            .map((id) => nodeMap.get(id))
            .filter((node): node is GraphNode => !!node);
    }, [selected, payload.edges, enabled, nodeMap]);

    return (
        <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-4">
                {EDGE_TYPE_META.map(({ key, label }) => (
                    <label
                        key={key}
                        className="flex items-center gap-1.5 text-sm text-muted-foreground"
                    >
                        <Checkbox
                            checked={enabled[key]}
                            onCheckedChange={(checked) =>
                                setEnabled((prev) => ({
                                    ...prev,
                                    [key]: checked === true,
                                }))
                            }
                        />
                        {label}
                    </label>
                ))}
            </div>

            {webglError ? (
                <div className="flex h-[520px] w-full items-center justify-center rounded-lg border bg-background p-6 text-center text-sm text-muted-foreground">
                    Your browser can&apos;t render the interactive graph (WebGL
                    unavailable).
                </div>
            ) : (
                <div
                    ref={containerRef}
                    className="h-[520px] w-full rounded-lg border bg-background"
                />
            )}

            <Sheet
                open={!!selected}
                onOpenChange={(open) => {
                    if (!open) setSelected(null);
                }}
            >
                <SheetContent side="right" className="w-full sm:max-w-md">
                    {selected && (
                        <div className="flex h-full flex-col gap-4 overflow-y-auto">
                            <SheetHeader>
                                <SheetTitle className="pr-6 text-left">
                                    {selected.title}
                                </SheetTitle>
                                {selected.year != null && (
                                    <p className="text-sm text-muted-foreground">
                                        {selected.year}
                                    </p>
                                )}
                            </SheetHeader>

                            {selected.tldr ? (
                                <p className="text-sm leading-relaxed">
                                    {selected.tldr}
                                </p>
                            ) : (
                                <p className="text-sm italic text-muted-foreground">
                                    No summary yet.
                                </p>
                            )}

                            <div className="space-y-2">
                                <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                                    Connected papers ({neighbors.length})
                                </p>
                                {neighbors.length === 0 ? (
                                    <p className="text-sm text-muted-foreground">
                                        No connections with the current filters.
                                    </p>
                                ) : (
                                    <ul className="space-y-1">
                                        {neighbors.map((neighbor) => (
                                            <li key={neighbor.id}>
                                                <button
                                                    type="button"
                                                    className="w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-secondary"
                                                    onClick={() =>
                                                        setSelected(neighbor)
                                                    }
                                                >
                                                    {neighbor.title}
                                                </button>
                                            </li>
                                        ))}
                                    </ul>
                                )}
                            </div>

                            <div className="mt-auto">
                                <Button variant="outline" size="sm" asChild>
                                    <Link to={`/viewer/${selected.id}`}>
                                        <ExternalLink className="mr-1.5 h-3.5 w-3.5" />
                                        Open PDF
                                    </Link>
                                </Button>
                            </div>
                        </div>
                    )}
                </SheetContent>
            </Sheet>
        </div>
    );
}
